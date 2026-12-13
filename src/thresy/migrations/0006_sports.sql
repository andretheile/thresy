-- 0006_sports: a sport family for every activity, ride and swim metrics from Garmin's summary,
-- ride and stroke cadence from FIT files, pool swim lengths, and sport-neutral views.
--
-- Additive: `runs`, `is_run`, `shoes` and `wellness` keep their meaning. The `runs` view is NOT
-- recreated: 0001 created it with `a.*`, which Postgres expanded when the view was created, so
-- the columns added here do not appear in it and its columns stay exactly as they were.
--
-- Privileges follow the roles contract: coach_ro and coach_agent get SELECT on the new table and
-- views through the default privileges of 0001_init and 0002_agent_role; nobody gets new write
-- rights. The functions are executable by everyone (Postgres's default for functions).

-- Sport mapping -------------------------------------------------------------------------------
-- thresy_sport() is the database twin of thresy.sports.sport_of(): the explicit table of Garmin
-- type keys, then the keyword rules in the same order, then the parent type. A test holds the
-- two to the same answer. A mapping change needs a change in thresy/sports.py AND a new
-- migration that replaces this function (CREATE OR REPLACE) and recomputes activities.sport
-- and is_run.

CREATE FUNCTION thresy_sport(type_key text, parent_type_id integer) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
SELECT CASE
  -- 1. explicit table (thresy.sports.TYPE_SPORTS)
  WHEN k IN ('running', 'street_running', 'track_running', 'trail_running', 'treadmill_running',
             'indoor_running', 'virtual_run', 'ultra_run', 'obstacle_run', 'wheelchair_push_run')
    THEN 'run'
  WHEN k IN ('cycling', 'road_biking', 'gravel_cycling', 'mountain_biking', 'indoor_cycling',
             'virtual_ride', 'cyclocross', 'track_cycling', 'recumbent_cycling', 'downhill_biking',
             'bmx', 'hand_cycling', 'indoor_hand_cycling', 'e_bike_fitness', 'e_bike_mountain')
    THEN 'ride'
  WHEN k IN ('swimming', 'lap_swimming', 'open_water_swimming')
    THEN 'swim'
  WHEN k IN ('walking', 'casual_walking', 'speed_walking', 'hiking', 'rucking', 'mountaineering',
             'snow_shoe_ws', 'wheelchair_push_walk')
    THEN 'walk'
  WHEN k IN ('resort_skiing', 'resort_snowboarding', 'resort_skiing_snowboarding_ws',
             'backcountry_skiing', 'backcountry_snowboarding',
             'backcountry_skiing_snowboarding_ws', 'cross_country_skiing_ws', 'skate_skiing_ws')
    THEN 'ski'
  WHEN k IN ('rowing', 'indoor_rowing')
    THEN 'row'
  WHEN k IN ('paddling', 'kayaking', 'stand_up_paddleboarding', 'whitewater_rafting_kayaking')
    THEN 'paddle'
  WHEN k IN ('bouldering', 'indoor_climbing', 'rock_climbing')
    THEN 'climb'
  WHEN k IN ('strength_training')
    THEN 'strength'
  WHEN k IN ('indoor_cardio', 'elliptical', 'stair_climbing', 'floor_climbing', 'hiit')
    THEN 'cardio'
  WHEN k IN ('yoga', 'pilates', 'breathwork', 'meditation')
    THEN 'mobility'
  WHEN k IN ('multi_sport', 'transition_v2', 'swimrun')
    THEN 'multisport'
  WHEN k IN ('other', 'uncategorized', 'fitness_equipment', 'motorcycling', 'motocross')
    THEN 'other'
  -- 2. keyword rules (thresy.sports.KEYWORD_RULES), first match wins
  WHEN strpos(k, 'motor') > 0 OR strpos(k, 'water_ski') > 0 OR strpos(k, 'waterski') > 0
       OR strpos(k, 'jet_ski') > 0
    THEN 'other'
  WHEN strpos(k, 'multi') > 0 OR strpos(k, 'triathlon') > 0 OR strpos(k, 'duathlon') > 0
       OR strpos(k, 'transition') > 0 OR strpos(k, 'swimrun') > 0
    THEN 'multisport'
  WHEN strpos(k, 'running') > 0 OR right(k, 4) = '_run'
    THEN 'run'
  WHEN strpos(k, 'swim') > 0
    THEN 'swim'
  WHEN strpos(k, 'cycl') > 0 OR strpos(k, 'bik') > 0 OR strpos(k, 'ride') > 0
    THEN 'ride'
  WHEN strpos(k, 'ski') > 0 OR strpos(k, 'snowboard') > 0
    THEN 'ski'
  WHEN strpos(k, 'row') > 0
    THEN 'row'
  WHEN strpos(k, 'paddl') > 0 OR strpos(k, 'kayak') > 0 OR strpos(k, 'canoe') > 0
    THEN 'paddle'
  WHEN strpos(k, 'stair') > 0 OR strpos(k, 'floor_climb') > 0 OR strpos(k, 'elliptical') > 0
       OR strpos(k, 'cardio') > 0 OR strpos(k, 'hiit') > 0
    THEN 'cardio'
  WHEN strpos(k, 'climb') > 0 OR strpos(k, 'boulder') > 0
    THEN 'climb'
  WHEN strpos(k, 'hik') > 0 OR strpos(k, 'walk') > 0 OR strpos(k, 'mountaineer') > 0
       OR strpos(k, 'snowshoe') > 0 OR strpos(k, 'snow_shoe') > 0
    THEN 'walk'
  WHEN strpos(k, 'strength') > 0
    THEN 'strength'
  WHEN strpos(k, 'yoga') > 0 OR strpos(k, 'pilates') > 0 OR strpos(k, 'breath') > 0
       OR strpos(k, 'medit') > 0 OR strpos(k, 'stretch') > 0
    THEN 'mobility'
  -- 3. Garmin parent type (thresy.sports.PARENT_SPORTS)
  WHEN parent_type_id = 1 THEN 'run'
  WHEN parent_type_id = 2 THEN 'ride'
  WHEN parent_type_id = 26 THEN 'swim'
  -- 4.
  ELSE 'other'
END
FROM (SELECT lower(type_key) AS k) AS t
$$;

-- activityType.parentTypeId of a stored Garmin summary (activities.raw), the twin of
-- thresy.store.activity_parent_type_id(): NULL when missing or not a whole number.
CREATE FUNCTION thresy_parent_type_id(raw jsonb) RETURNS integer
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
SELECT CASE WHEN v ~ '^-?[0-9]{1,9}(\.0*)?$' THEN trunc(v::numeric)::integer END
FROM (
  SELECT (CASE WHEN jsonb_typeof(raw -> 'activityType') = 'object'
                    AND raw -> 'activityType' <> '{}'::jsonb
               THEN raw -> 'activityType'
               ELSE raw -> 'activityTypeDTO' END) ->> 'parentTypeId' AS v
) AS p
$$;

-- Activities ---------------------------------------------------------------------------------
-- New columns, filled by thresy.store.activity_row from Garmin's activity summary. Only JSON
-- numbers count; a missing key gives NULL. The swim columns are filled for sport swim only,
-- strokes for swim, row and paddle only (Garmin also counts "strokes" on many rides).

ALTER TABLE activities
  ADD COLUMN sport                  text,      -- family, see thresy.sports
  ADD COLUMN avg_speed_mps          real,      -- averageSpeed
  ADD COLUMN max_speed_mps          real,      -- maxSpeed
  ADD COLUMN avg_gap_speed_mps      real,      -- avgGradeAdjustedSpeed
  ADD COLUMN avg_cadence_rpm        real,      -- averageBikingCadenceInRevPerMinute
  ADD COLUMN max_power_w            real,      -- maxPower
  ADD COLUMN norm_power_w           real,      -- normPower
  ADD COLUMN max20_power_w          real,      -- max20MinPower
  ADD COLUMN intensity_factor       real,      -- intensityFactor
  ADD COLUMN tss                    real,      -- trainingStressScore
  ADD COLUMN moderate_minutes       integer,   -- moderateIntensityMinutes
  ADD COLUMN vigorous_minutes       integer,   -- vigorousIntensityMinutes
  ADD COLUMN pool_length_m          real,      -- poolLength / 100 (Garmin sends centimetres)
  ADD COLUMN pool_length_unit       text,      -- unitOfPoolLength.unitKey (meter, yard)
  ADD COLUMN active_lengths         integer,   -- activeLengths
  ADD COLUMN strokes                integer,   -- strokes
  ADD COLUMN avg_strokes_per_length real,      -- avgStrokes
  ADD COLUMN avg_stroke_distance_m  real,      -- avgStrokeDistance
  ADD COLUMN avg_stroke_rate        real,      -- averageSwimCadenceInStrokesPerMinute
  ADD COLUMN avg_swolf              real,      -- averageSwolf
  ADD COLUMN total_sets             integer,   -- totalSets
  ADD COLUMN total_reps             integer;   -- totalReps

-- Backfill from the stored summaries, the same mapping as thresy.store.activity_row. is_run
-- follows the sport; for the type keys that counted as runs before, nothing changes.
UPDATE activities AS a
SET sport = s.sport,
    is_run = (s.sport = 'run'),
    avg_speed_mps = n.avg_speed,
    max_speed_mps = n.max_speed,
    avg_gap_speed_mps = n.avg_gap_speed,
    avg_cadence_rpm = n.avg_bike_cadence,
    max_power_w = n.max_power,
    norm_power_w = n.norm_power,
    max20_power_w = n.max20_power,
    intensity_factor = n.intensity_factor,
    tss = n.tss,
    moderate_minutes = n.moderate_minutes::integer,
    vigorous_minutes = n.vigorous_minutes::integer,
    pool_length_m = CASE WHEN s.sport = 'swim' THEN n.pool_length_cm / 100 END,
    pool_length_unit = CASE WHEN s.sport = 'swim' THEN n.pool_length_unit END,
    active_lengths = CASE WHEN s.sport = 'swim' THEN n.active_lengths::integer END,
    strokes = CASE WHEN s.sport IN ('swim', 'row', 'paddle') THEN n.strokes::integer END,
    avg_strokes_per_length = CASE WHEN s.sport = 'swim' THEN n.avg_strokes END,
    avg_stroke_distance_m = CASE WHEN s.sport = 'swim' THEN n.avg_stroke_distance END,
    avg_stroke_rate = CASE WHEN s.sport = 'swim' THEN n.avg_swim_cadence END,
    avg_swolf = CASE WHEN s.sport = 'swim' THEN n.avg_swolf END,
    total_sets = n.total_sets::integer,
    total_reps = n.total_reps::integer
FROM activities AS b
CROSS JOIN LATERAL (
  SELECT thresy_sport(b.type, thresy_parent_type_id(b.raw)) AS sport
) AS s
CROSS JOIN LATERAL (
  SELECT
    CASE WHEN jsonb_typeof(r -> 'averageSpeed') = 'number'
         THEN (r ->> 'averageSpeed')::double precision END AS avg_speed,
    CASE WHEN jsonb_typeof(r -> 'maxSpeed') = 'number'
         THEN (r ->> 'maxSpeed')::double precision END AS max_speed,
    CASE WHEN jsonb_typeof(r -> 'avgGradeAdjustedSpeed') = 'number'
         THEN (r ->> 'avgGradeAdjustedSpeed')::double precision END AS avg_gap_speed,
    CASE WHEN jsonb_typeof(r -> 'averageBikingCadenceInRevPerMinute') = 'number'
         THEN (r ->> 'averageBikingCadenceInRevPerMinute')::double precision
    END AS avg_bike_cadence,
    CASE WHEN jsonb_typeof(r -> 'maxPower') = 'number'
         THEN (r ->> 'maxPower')::double precision END AS max_power,
    CASE WHEN jsonb_typeof(r -> 'normPower') = 'number'
         THEN (r ->> 'normPower')::double precision END AS norm_power,
    CASE WHEN jsonb_typeof(r -> 'max20MinPower') = 'number'
         THEN (r ->> 'max20MinPower')::double precision END AS max20_power,
    CASE WHEN jsonb_typeof(r -> 'intensityFactor') = 'number'
         THEN (r ->> 'intensityFactor')::double precision END AS intensity_factor,
    CASE WHEN jsonb_typeof(r -> 'trainingStressScore') = 'number'
         THEN (r ->> 'trainingStressScore')::double precision END AS tss,
    CASE WHEN jsonb_typeof(r -> 'moderateIntensityMinutes') = 'number'
         THEN (r ->> 'moderateIntensityMinutes')::double precision END AS moderate_minutes,
    CASE WHEN jsonb_typeof(r -> 'vigorousIntensityMinutes') = 'number'
         THEN (r ->> 'vigorousIntensityMinutes')::double precision END AS vigorous_minutes,
    CASE WHEN jsonb_typeof(r -> 'poolLength') = 'number'
         THEN (r ->> 'poolLength')::double precision END AS pool_length_cm,
    CASE WHEN jsonb_typeof(r -> 'unitOfPoolLength' -> 'unitKey') = 'string'
         THEN r -> 'unitOfPoolLength' ->> 'unitKey' END AS pool_length_unit,
    CASE WHEN jsonb_typeof(r -> 'activeLengths') = 'number'
         THEN (r ->> 'activeLengths')::double precision END AS active_lengths,
    CASE WHEN jsonb_typeof(r -> 'strokes') = 'number'
         THEN (r ->> 'strokes')::double precision END AS strokes,
    CASE WHEN jsonb_typeof(r -> 'avgStrokes') = 'number'
         THEN (r ->> 'avgStrokes')::double precision END AS avg_strokes,
    CASE WHEN jsonb_typeof(r -> 'avgStrokeDistance') = 'number'
         THEN (r ->> 'avgStrokeDistance')::double precision END AS avg_stroke_distance,
    CASE WHEN jsonb_typeof(r -> 'averageSwimCadenceInStrokesPerMinute') = 'number'
         THEN (r ->> 'averageSwimCadenceInStrokesPerMinute')::double precision
    END AS avg_swim_cadence,
    CASE WHEN jsonb_typeof(r -> 'averageSwolf') = 'number'
         THEN (r ->> 'averageSwolf')::double precision END AS avg_swolf,
    CASE WHEN jsonb_typeof(r -> 'totalSets') = 'number'
         THEN (r ->> 'totalSets')::double precision END AS total_sets,
    CASE WHEN jsonb_typeof(r -> 'totalReps') = 'number'
         THEN (r ->> 'totalReps')::double precision END AS total_reps
  FROM (SELECT CASE WHEN jsonb_typeof(b.raw) = 'object' THEN b.raw END AS r) AS raw_object
) AS n
WHERE b.id = a.id;

ALTER TABLE activities ALTER COLUMN sport SET NOT NULL;
CREATE INDEX activities_sport_local_date_idx ON activities (sport, local_date);

-- A writer that does not know the column yet (an INSERT without sport) still gets the right
-- family; thresy.store always sets it itself.
CREATE FUNCTION activities_default_sport() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
  IF NEW.sport IS NULL THEN
    NEW.sport := thresy_sport(NEW.type, thresy_parent_type_id(NEW.raw));
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER activities_default_sport BEFORE INSERT ON activities
  FOR EACH ROW EXECUTE FUNCTION activities_default_sport();

-- FIT records and laps -------------------------------------------------------------------------
-- Cadence of sports whose cadence is not steps (cycling, swimming, rowing, paddling), as the
-- file has it: revolutions or strokes per minute. cadence_spm stays empty for those sports.

ALTER TABLE activity_records ADD COLUMN cadence_rpm real;
ALTER TABLE activity_laps ADD COLUMN avg_cadence_rpm real;

-- Pool swim lengths from the FIT file's `length` messages.
CREATE TABLE activity_lengths (
  activity_id     bigint NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
  length_no       smallint NOT NULL,           -- 1-based, in file order
  start_utc       timestamptz,
  duration_s      real,                        -- timer time
  elapsed_s       real,
  length_type     text,                        -- active | idle (a rest)
  stroke          text,                        -- FIT swim_stroke: freestyle, backstroke, ...
  strokes         smallint,
  avg_speed_mps   real,
  avg_stroke_rate real,                        -- strokes per minute
  PRIMARY KEY (activity_id, length_no)
);

-- Views ----------------------------------------------------------------------------------------

-- Stable dashboard view for bikes, with distances in kilometres (same columns as shoes).
CREATE VIEW bikes AS
SELECT g.uuid,
       g.name,
       g.brand,
       g.model,
       g.status,
       g.first_use_date,
       g.max_distance_m / 1000.0 AS max_distance_km,
       g.total_distance_m / 1000.0 AS total_distance_km,
       g.total_activities,
       g.notes,
       g.updated_at
FROM gear g
WHERE upper(coalesce(g.type, '')) IN ('BIKE', 'BICYCLE', 'BIKES');

-- One row per training session of every sport, without personal columns (no name, location,
-- coordinates, file path or raw payload). A later package (manual sessions) will add its rows
-- to this view with a UNION; it keeps these columns, their order and their types.
CREATE VIEW training_log AS
SELECT a.id,
       a.start_utc,
       a.start_local,
       a.local_date,
       a.sport,
       a.type,
       a.distance_m / 1000.0 AS distance_km,
       a.duration_s,
       a.moving_s,
       a.avg_hr,
       a.max_hr,
       a.elev_gain_m,
       a.training_load,
       a.aerobic_te,
       a.anaerobic_te,
       a.avg_speed_mps,
       a.avg_power_w,
       a.norm_power_w,
       a.tss,
       a.calories,
       a.has_records,
       a.source
FROM activities a;

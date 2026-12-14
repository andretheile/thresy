-- 0011_manual_sessions: sessions the watch did not record, as the athlete tells the coach in
-- chat (bouldering, gym strength, yoga, a ride without the watch), and the sport of a planned
-- workout.
--
-- manual_sessions holds what `coach manual add` stores. The load group (load, weeks, months,
-- consistency, adherence, quality) counts their time, and their distance when given; their
-- session RPE load (RPE x minutes, Foster et al. 2001) is reported in its own column and never
-- added to Garmin's training load. A session rated RPE 7 or more is hard (docs/analysis.md,
-- "Hard sessions"), so the recovery evaluations count it as a strain day.
--
-- The sport is one of the families of thresy.sports, checked here by a constraint and by the
-- commands; a test holds the list below to thresy.sports.SPORTS. A new family needs a migration
-- that replaces both constraints (manual_sessions and planned_workouts).
--
-- planned_workouts.sport: the family a planned workout is for, so that a planned ride is not
-- matched by a run (thresy.analysis.adherence, coach plan done). Existing rows: kind strength
-- becomes strength, kind cross becomes other (adherence matched both that way already), every
-- other row run, which is what the plan meant before it had sports. A writer that does not set
-- the column gets the same rule from a trigger; `coach plan add` always sets it.
-- planned_workouts.manual_id links a workout to the manual session that fulfilled it
-- (`coach plan done --manual ID`), as activity_id links a Garmin activity; a workout has at
-- most one of the two. Deleting a manual session unlinks it.
--
-- training_log gets the manual sessions as rows. Its existing columns keep their names, order
-- and types, and the rows of activities keep their values; three columns are appended
-- (manual_id, rpe, srpe_load: NULL for activities). For a manual session id and start_utc are
-- NULL (it has no Garmin id, and its local start is not tied to a time zone in the database),
-- start_local is date + start_time, type is the kind the athlete named (else the sport),
-- moving_s and every Garmin measure are NULL, has_records is false and source is 'manual'
-- (activities keep their own source: garmin, legacy, ...).
--
-- Privileges (roles table in docs/ARCHITECTURE.md): coach_agent writes manual_sessions the way
-- it writes lifestyle_log (INSERT, UPDATE, DELETE and the id sequence), through
-- `coach manual add|change|delete`. coach_ro and coach_agent read it through the default
-- privileges of 0001_init and 0002_agent_role. The view keeps its grants.

CREATE TABLE manual_sessions (
  id          bigserial PRIMARY KEY,
  date        date NOT NULL,                   -- the athlete's local date
  start_time  time,                            -- local time of day, when known
  sport       text NOT NULL
              CHECK (sport IN ('run', 'ride', 'swim', 'walk', 'ski', 'row', 'paddle', 'climb',
                               'strength', 'cardio', 'mobility', 'multisport', 'other')),
  kind        text,                            -- free text: bouldering, gym, yoga, ...
  duration_s  integer NOT NULL CHECK (duration_s > 0),
  distance_m  double precision CHECK (distance_m IS NULL OR distance_m > 0),
  rpe         smallint CHECK (rpe BETWEEN 1 AND 10),
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX manual_sessions_date_idx ON manual_sessions (date);

COMMENT ON TABLE manual_sessions IS
  'Sessions the watch did not record, as the athlete reported them; write with coach manual.';
COMMENT ON COLUMN manual_sessions.date IS 'The athlete''s local date of the session.';
COMMENT ON COLUMN manual_sessions.start_time IS 'Local time of day the session started, when known.';
COMMENT ON COLUMN manual_sessions.sport IS 'Sport family (thresy.sports), as activities.sport.';
COMMENT ON COLUMN manual_sessions.kind IS 'What it was in the athlete''s words: bouldering, gym, yoga, ...';
COMMENT ON COLUMN manual_sessions.rpe IS
  'Session RPE on the CR-10 scale (1-10, Foster et al. 2001), as the athlete rated the whole session.';

-- Planned workouts ------------------------------------------------------------------------------

ALTER TABLE planned_workouts
  ADD COLUMN sport text
      CHECK (sport IN ('run', 'ride', 'swim', 'walk', 'ski', 'row', 'paddle', 'climb',
                       'strength', 'cardio', 'mobility', 'multisport', 'other')),
  ADD COLUMN manual_id bigint REFERENCES manual_sessions (id) ON DELETE SET NULL;

UPDATE planned_workouts
SET sport = CASE kind WHEN 'strength' THEN 'strength' WHEN 'cross' THEN 'other' ELSE 'run' END;

ALTER TABLE planned_workouts ALTER COLUMN sport SET NOT NULL;
ALTER TABLE planned_workouts
  ADD CONSTRAINT planned_workouts_one_link CHECK (activity_id IS NULL OR manual_id IS NULL);
CREATE INDEX planned_workouts_manual_id_idx ON planned_workouts (manual_id)
  WHERE manual_id IS NOT NULL;

COMMENT ON COLUMN planned_workouts.sport IS
  'Sport family the workout is for; default run (kind strength: strength, kind cross: other).';
COMMENT ON COLUMN planned_workouts.manual_id IS
  'The manual session that fulfilled the workout (instead of an activity).';

-- The default of the backfill, for writers that do not set the sport.
CREATE FUNCTION planned_workouts_default_sport() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
  IF NEW.sport IS NULL THEN
    NEW.sport := CASE NEW.kind WHEN 'strength' THEN 'strength' WHEN 'cross' THEN 'other'
                 ELSE 'run' END;
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER planned_workouts_default_sport BEFORE INSERT ON planned_workouts
  FOR EACH ROW EXECUTE FUNCTION planned_workouts_default_sport();

-- The training log --------------------------------------------------------------------------------
-- The same select as 0006 for activities, three columns appended, and the manual sessions.

CREATE OR REPLACE VIEW training_log AS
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
       a.source,
       NULL::bigint AS manual_id,
       NULL::smallint AS rpe,
       NULL::double precision AS srpe_load
FROM activities a
UNION ALL
SELECT NULL::bigint,
       NULL::timestamptz,
       m.date + m.start_time,
       m.date,
       m.sport,
       coalesce(m.kind, m.sport),
       m.distance_m / 1000.0,
       m.duration_s::double precision,
       NULL::double precision,
       NULL::real,
       NULL::real,
       NULL::real,
       NULL::real,
       NULL::real,
       NULL::real,
       NULL::real,
       NULL::real,
       NULL::real,
       NULL::real,
       NULL::real,
       false,
       'manual',
       m.id,
       m.rpe,
       (m.rpe * m.duration_s / 60.0)::double precision
FROM manual_sessions m;

COMMENT ON COLUMN training_log.manual_id IS 'manual_sessions.id of a manual row; NULL for activities.';
COMMENT ON COLUMN training_log.rpe IS 'Session RPE (1-10) of a manual row; NULL for activities.';
COMMENT ON COLUMN training_log.srpe_load IS
  'Session RPE load of a manual row: RPE x minutes (Foster et al. 2001); never Garmin''s load.';

DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'coach_agent') THEN
    GRANT INSERT, UPDATE, DELETE ON manual_sessions TO coach_agent;
    GRANT USAGE ON SEQUENCE manual_sessions_id_seq TO coach_agent;
  ELSE
    RAISE NOTICE 'role coach_agent does not exist; agent grants skipped';
  END IF;
END
$$;

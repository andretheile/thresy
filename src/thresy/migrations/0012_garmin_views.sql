-- 0012_garmin_views: typed views over the stored Garmin feeds (garmin_payloads, 0007): Garmin's
-- own numbers per calendar day or per activity. docs/garmin-views.md describes every column.
--
-- Rules shared by the day views:
--   * Records are found by content, not by position: every JSON object in a payload that has a
--     `calendarDate` (thresy_dated_records) and the keys of its kind. The keys of maps keyed by
--     device id are never read, so the views work on payloads stored by 0.2.0 (numeric device
--     ids as keys) and on payloads scrubbed since 0.3.0 (`device`, `device_2`) alike; nothing
--     has to be scrubbed first.
--   * The daily feed and its `_history` chunks are merged; each calendar day appears once: the
--     record of the primary training device first (`primaryTrainingDevice`), then the newest
--     payload (`fetched_at`), the daily feed before a history chunk fetched at the same time.
--   * Values that are not of the expected JSON type become NULL (thresy_jnum and friends), so a
--     changed payload shape empties a column instead of breaking the view.
--   * No identity columns: no account or device ids, no names, no coordinates.
--
-- Privileges follow the roles contract: coach_ro and coach_agent read the views through the
-- default privileges of 0001_init and 0002_agent_role; functions are executable by PUBLIC.

-- JSON helpers --------------------------------------------------------------------------------

CREATE FUNCTION thresy_jnum(j jsonb) RETURNS double precision
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE WHEN jsonb_typeof(j) = 'number' THEN j::double precision END
$$;

CREATE FUNCTION thresy_jtext(j jsonb) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE WHEN jsonb_typeof(j) IN ('string', 'number', 'boolean') THEN j #>> '{}' END
$$;

CREATE FUNCTION thresy_jbool(j jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE WHEN jsonb_typeof(j) = 'boolean' THEN j::boolean END
$$;

-- A date from 'YYYY-MM-DD...' (NULL for anything else, an impossible date included).
CREATE FUNCTION thresy_jdate(j jsonb) RETURNS date
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
  IF jsonb_typeof(j) = 'string' AND (j #>> '{}') ~ '^\d{4}-\d{2}-\d{2}' THEN
    RETURN substr(j #>> '{}', 1, 10)::date;
  END IF;
  RETURN NULL;
EXCEPTION WHEN others THEN
  RETURN NULL;
END
$$;

-- A local time from 'YYYY-MM-DDTHH:MM:SS...' (fractions and zones are ignored).
CREATE FUNCTION thresy_jlocal(j jsonb) RETURNS timestamp
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
  IF jsonb_typeof(j) = 'string' AND (j #>> '{}') ~ '^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}' THEN
    RETURN replace(substr(j #>> '{}', 1, 19), 'T', ' ')::timestamp;
  END IF;
  RETURN NULL;
EXCEPTION WHEN others THEN
  RETURN NULL;
END
$$;

-- A point in time from an ISO string with a zone ('...+0000', 'Z'); NULL without a zone.
CREATE FUNCTION thresy_jtime(j jsonb) RETURNS timestamptz
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF jsonb_typeof(j) = 'string'
     AND (j #>> '{}') ~ '^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})$' THEN
    RETURN (j #>> '{}')::timestamptz;
  END IF;
  RETURN NULL;
EXCEPTION WHEN others THEN
  RETURN NULL;
END
$$;

-- Every JSON object anywhere in a payload (the payload itself included) that has a
-- `calendarDate`: the records of Garmin's day feeds, whatever lists or maps hold them.
CREATE FUNCTION thresy_dated_records(doc jsonb) RETURNS SETOF jsonb
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT jsonb_path_query(doc, 'strict $.** ? (@.type() == "object" && exists(@.calendarDate))')
$$;

-- The unit of Garmin's activity weather temperatures: 'F' or 'C' when the relative humidity
-- tells (it is computed again from temperature and dew point read both ways, Magnus formula
-- after Alduchov and Eskridge 1996, and one reading fits clearly better), else NULL.
CREATE FUNCTION thresy_weather_unit(t double precision, td double precision, rh double precision)
RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE
    WHEN t IS NULL THEN NULL
    WHEN t > 60 THEN 'F'
    WHEN td IS NULL OR rh IS NULL OR rh <= 0 OR t < -60 OR td < -60 THEN NULL
    ELSE (
      SELECT CASE WHEN abs(rh_f - rh) + 3 < abs(rh_c - rh) THEN 'F'
                  WHEN abs(rh_c - rh) + 3 < abs(rh_f - rh) THEN 'C' END
        FROM (SELECT 100 * exp(17.62 * td / (243.12 + td) - 17.62 * t / (243.12 + t)) AS rh_c,
                     100 * exp(17.62 * ((td - 32) / 1.8) / (243.12 + (td - 32) / 1.8)
                           - 17.62 * ((t - 32) / 1.8) / (243.12 + (t - 32) / 1.8)) AS rh_f) x
    )
  END
$$;

-- Training readiness --------------------------------------------------------------------------

CREATE VIEW garmin_training_readiness AS
WITH recs AS (
  SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, p.feed, p.fetched_at, r
    FROM garmin_payloads p
   CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
   WHERE p.feed IN ('training_readiness', 'training_readiness_history')
     AND r ? 'score'
)
SELECT DISTINCT ON (calendar_date)
       calendar_date,
       round(thresy_jnum(r -> 'score'))::integer AS score,
       thresy_jtext(r -> 'level') AS level,
       thresy_jtext(r -> 'feedbackShort') AS feedback_short,
       thresy_jtext(r -> 'feedbackLong') AS feedback_long,
       thresy_jtext(r -> 'inputContext') AS input_context,
       thresy_jlocal(r -> 'timestampLocal') AS timestamp_local,
       round(thresy_jnum(r -> 'sleepScore'))::integer AS sleep_score,
       thresy_jnum(r -> 'sleepScoreFactorPercent')::real AS sleep_factor_pct,
       thresy_jtext(r -> 'sleepScoreFactorFeedback') AS sleep_factor,
       thresy_jnum(r -> 'sleepHistoryFactorPercent')::real AS sleep_history_factor_pct,
       thresy_jtext(r -> 'sleepHistoryFactorFeedback') AS sleep_history_factor,
       thresy_jnum(r -> 'recoveryTime')::real AS recovery_time_min,
       thresy_jnum(r -> 'recoveryTimeFactorPercent')::real AS recovery_factor_pct,
       thresy_jtext(r -> 'recoveryTimeFactorFeedback') AS recovery_factor,
       thresy_jtext(r -> 'recoveryTimeChangePhrase') AS recovery_time_change,
       thresy_jnum(r -> 'hrvWeeklyAverage')::real AS hrv_weekly_avg,
       thresy_jnum(r -> 'hrvFactorPercent')::real AS hrv_factor_pct,
       thresy_jtext(r -> 'hrvFactorFeedback') AS hrv_factor,
       thresy_jnum(r -> 'acuteLoad')::real AS acute_load,
       thresy_jnum(r -> 'acwrFactorPercent')::real AS acwr_factor_pct,
       thresy_jtext(r -> 'acwrFactorFeedback') AS acwr_factor,
       thresy_jnum(r -> 'stressHistoryFactorPercent')::real AS stress_history_factor_pct,
       thresy_jtext(r -> 'stressHistoryFactorFeedback') AS stress_history_factor,
       thresy_jbool(r -> 'validSleep') AS valid_sleep,
       fetched_at
  FROM recs
 WHERE calendar_date IS NOT NULL AND thresy_jnum(r -> 'score') IS NOT NULL
 ORDER BY calendar_date,
          thresy_jbool(r -> 'primaryActivityTracker') IS NOT FALSE DESC,
          thresy_jtext(r -> 'inputContext') IS NOT DISTINCT FROM 'AFTER_WAKEUP_RESET' DESC,
          fetched_at DESC,
          feed = 'training_readiness' DESC,
          thresy_jlocal(r -> 'timestampLocal') NULLS LAST;

COMMENT ON VIEW garmin_training_readiness IS
  'Garmin''s training readiness per calendar day: the wake-up calculation of the primary device'
  ' (docs/garmin-views.md).';

-- Training status and load balance ------------------------------------------------------------

CREATE VIEW garmin_training_status AS
WITH status AS (
  SELECT DISTINCT ON (calendar_date) calendar_date, r, r -> 'acuteTrainingLoadDTO' AS l
    FROM (SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, p.feed, p.fetched_at, r
            FROM garmin_payloads p
           CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
           WHERE p.feed IN ('training_status', 'training_status_history')
             AND r ? 'trainingStatus') s
   WHERE calendar_date IS NOT NULL
   ORDER BY calendar_date, thresy_jbool(r -> 'primaryTrainingDevice') IS TRUE DESC,
            fetched_at DESC, feed = 'training_status' DESC
), balance AS (
  SELECT DISTINCT ON (calendar_date) calendar_date, r AS b
    FROM (SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, p.feed, p.fetched_at, r
            FROM garmin_payloads p
           CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
           WHERE p.feed IN ('training_status', 'training_load_balance')
             AND r ? 'monthlyLoadAerobicLow') s
   WHERE calendar_date IS NOT NULL
   ORDER BY calendar_date, thresy_jbool(r -> 'primaryTrainingDevice') IS TRUE DESC,
            fetched_at DESC, feed = 'training_load_balance' DESC
)
SELECT calendar_date,
       round(thresy_jnum(r -> 'trainingStatus'))::integer AS status_code,
       nullif(regexp_replace(thresy_jtext(r -> 'trainingStatusFeedbackPhrase'), '_\d+$', ''), '')
         AS status,
       thresy_jtext(r -> 'trainingStatusFeedbackPhrase') AS status_feedback,
       thresy_jtext(r -> 'sport') AS sport,
       thresy_jdate(r -> 'sinceDate') AS since_date,
       thresy_jbool(r -> 'trainingPaused') AS training_paused,
       thresy_jnum(l -> 'dailyAcuteChronicWorkloadRatio')::real AS acwr,
       thresy_jnum(l -> 'acwrPercent')::real AS acwr_pct,
       thresy_jtext(l -> 'acwrStatus') AS acwr_status,
       thresy_jnum(l -> 'dailyTrainingLoadAcute')::real AS acute_load,
       thresy_jnum(l -> 'dailyTrainingLoadChronic')::real AS chronic_load,
       thresy_jnum(l -> 'minTrainingLoadChronic')::real AS chronic_load_min,
       thresy_jnum(l -> 'maxTrainingLoadChronic')::real AS chronic_load_max,
       thresy_jnum(r -> 'fitnessTrend')::real AS fitness_trend,
       thresy_jtext(r -> 'fitnessTrendSport') AS fitness_trend_sport,
       thresy_jnum(b -> 'monthlyLoadAerobicLow')::real AS load_aerobic_low,
       thresy_jnum(b -> 'monthlyLoadAerobicLowTargetMin')::real AS load_aerobic_low_min,
       thresy_jnum(b -> 'monthlyLoadAerobicLowTargetMax')::real AS load_aerobic_low_max,
       thresy_jnum(b -> 'monthlyLoadAerobicHigh')::real AS load_aerobic_high,
       thresy_jnum(b -> 'monthlyLoadAerobicHighTargetMin')::real AS load_aerobic_high_min,
       thresy_jnum(b -> 'monthlyLoadAerobicHighTargetMax')::real AS load_aerobic_high_max,
       thresy_jnum(b -> 'monthlyLoadAnaerobic')::real AS load_anaerobic,
       thresy_jnum(b -> 'monthlyLoadAnaerobicTargetMin')::real AS load_anaerobic_min,
       thresy_jnum(b -> 'monthlyLoadAnaerobicTargetMax')::real AS load_anaerobic_max,
       thresy_jtext(b -> 'trainingBalanceFeedbackPhrase') AS load_balance_feedback
  FROM status FULL JOIN balance USING (calendar_date);

COMMENT ON VIEW garmin_training_status IS
  'Garmin''s training status, acute and chronic load and load balance per calendar day'
  ' (docs/garmin-views.md).';

-- Race predictions ----------------------------------------------------------------------------

CREATE VIEW garmin_race_predictions AS
SELECT DISTINCT ON (calendar_date)
       calendar_date,
       thresy_jnum(r -> 'time5K')::real AS time_5k_s,
       thresy_jnum(r -> 'time10K')::real AS time_10k_s,
       thresy_jnum(r -> 'timeHalfMarathon')::real AS time_half_s,
       thresy_jnum(r -> 'timeMarathon')::real AS time_marathon_s,
       fetched_at
  FROM (SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, p.feed, p.fetched_at, r
          FROM garmin_payloads p
         CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
         WHERE p.feed IN ('race_predictions', 'race_predictions_history')
           AND (r ? 'time5K' OR r ? 'time10K' OR r ? 'timeHalfMarathon' OR r ? 'timeMarathon')) s
 WHERE calendar_date IS NOT NULL
 ORDER BY calendar_date, fetched_at DESC, feed = 'race_predictions' DESC;

COMMENT ON VIEW garmin_race_predictions IS
  'Garmin''s race predictions (5 km, 10 km, half, marathon) per calendar day, in seconds.';

-- VO2max --------------------------------------------------------------------------------------

CREATE VIEW garmin_vo2max AS
WITH holders AS (            -- max metrics entries and the training status's mostRecentVO2Max
  SELECT p.feed, p.fetched_at, h
    FROM garmin_payloads p
   CROSS JOIN LATERAL jsonb_path_query(
           p.raw, 'strict $.** ? (@.type() == "object" && (exists(@.generic) || exists(@.cycling)))'
         ) AS h
   WHERE p.feed IN ('max_metrics', 'max_metrics_history', 'training_status')
), values_ AS (
  SELECT 'run' AS kind, feed, fetched_at, h -> 'generic' AS v FROM holders
   WHERE jsonb_typeof(h -> 'generic') = 'object'
  UNION ALL
  SELECT 'ride', feed, fetched_at, h -> 'cycling' FROM holders
   WHERE jsonb_typeof(h -> 'cycling') = 'object'
), per_day AS (
  SELECT DISTINCT ON (kind, calendar_date) kind, calendar_date, value, precise, fitness_age
    FROM (SELECT kind, feed, fetched_at, thresy_jdate(v -> 'calendarDate') AS calendar_date,
                 thresy_jnum(v -> 'vo2MaxValue') AS value,
                 thresy_jnum(v -> 'vo2MaxPreciseValue') AS precise,
                 thresy_jnum(v -> 'fitnessAge') AS fitness_age
            FROM values_) s
   WHERE calendar_date IS NOT NULL AND coalesce(precise, value) > 0
   ORDER BY kind, calendar_date, fetched_at DESC, feed <> 'training_status' DESC
)
SELECT calendar_date,
       max(value) FILTER (WHERE kind = 'run')::real AS run_vo2max,
       max(precise) FILTER (WHERE kind = 'run')::real AS run_vo2max_precise,
       max(value) FILTER (WHERE kind = 'ride')::real AS ride_vo2max,
       max(precise) FILTER (WHERE kind = 'ride')::real AS ride_vo2max_precise,
       max(fitness_age) FILTER (WHERE kind = 'run')::real AS fitness_age
  FROM per_day
 GROUP BY calendar_date;

COMMENT ON VIEW garmin_vo2max IS
  'Garmin''s VO2max per calendar day: running (max metrics "generic") and cycling.';

-- Endurance and hill score --------------------------------------------------------------------

CREATE VIEW garmin_scores AS
WITH endurance AS (
  SELECT DISTINCT ON (calendar_date) calendar_date, r AS e
    FROM (SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, p.feed, p.fetched_at, r
            FROM garmin_payloads p
           CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
           WHERE p.feed IN ('endurance_score', 'endurance_score_history')
             AND thresy_jnum(r -> 'overallScore') IS NOT NULL) s
   WHERE calendar_date IS NOT NULL
   ORDER BY calendar_date, thresy_jbool(r -> 'primaryTrainingDevice') IS NOT FALSE DESC,
            fetched_at DESC, feed = 'endurance_score' DESC
), hill AS (
  SELECT DISTINCT ON (calendar_date) calendar_date, r AS h
    FROM (SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, p.feed, p.fetched_at, r
            FROM garmin_payloads p
           CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
           WHERE p.feed IN ('hill_score', 'hill_score_history')
             AND thresy_jnum(r -> 'overallScore') IS NOT NULL) s
   WHERE calendar_date IS NOT NULL
   ORDER BY calendar_date, thresy_jbool(r -> 'primaryTrainingDevice') IS NOT FALSE DESC,
            fetched_at DESC, feed = 'hill_score' DESC
)
SELECT calendar_date,
       round(thresy_jnum(e -> 'overallScore'))::integer AS endurance_score,
       round(thresy_jnum(e -> 'classification'))::integer AS endurance_classification,
       round(thresy_jnum(h -> 'overallScore'))::integer AS hill_score,
       round(thresy_jnum(h -> 'strengthScore'))::integer AS hill_strength,
       round(thresy_jnum(h -> 'enduranceScore'))::integer AS hill_endurance,
       round(thresy_jnum(h -> 'hillScoreClassificationId'))::integer AS hill_classification
  FROM endurance FULL JOIN hill USING (calendar_date);

COMMENT ON VIEW garmin_scores IS 'Garmin''s endurance score and hill score per calendar day.';

-- Thresholds ----------------------------------------------------------------------------------

-- The profile feeds hold only the current values (key 'current'), so this view has a row per
-- date Garmin gives for them, not a history.
CREATE VIEW garmin_thresholds AS
WITH lt AS (
  SELECT DISTINCT ON (calendar_date) calendar_date, r
    FROM (SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, p.fetched_at, r
            FROM garmin_payloads p CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
           WHERE p.feed = 'lactate_threshold' AND r ? 'heartRate') s
   WHERE calendar_date IS NOT NULL ORDER BY calendar_date, fetched_at DESC
), run_ftp AS (
  SELECT DISTINCT ON (calendar_date) calendar_date, r
    FROM (SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, p.fetched_at, r
            FROM garmin_payloads p CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
           WHERE p.feed = 'lactate_threshold' AND r ? 'functionalThresholdPower') s
   WHERE calendar_date IS NOT NULL ORDER BY calendar_date, fetched_at DESC
), ride_ftp AS (
  SELECT DISTINCT ON (calendar_date) calendar_date, r
    FROM (SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, p.fetched_at, r
            FROM garmin_payloads p CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
           WHERE p.feed = 'cycling_ftp' AND r ? 'functionalThresholdPower') s
   WHERE calendar_date IS NOT NULL ORDER BY calendar_date, fetched_at DESC
)
SELECT calendar_date,
       thresy_jnum(lt.r -> 'heartRate')::real AS lt_hr_bpm,
       -- Garmin sends the speed in units of 10 m/s (0.34 for 3.4 m/s); a value of 1 or more
       -- is taken as m/s already.
       (CASE WHEN thresy_jnum(lt.r -> 'speed') < 1 THEN thresy_jnum(lt.r -> 'speed') * 10
             ELSE thresy_jnum(lt.r -> 'speed') END)::real AS lt_speed_mps,
       thresy_jnum(lt.r -> 'speed')::real AS lt_speed_raw,
       thresy_jnum(lt.r -> 'heartRateCycling')::real AS lt_hr_ride_bpm,
       thresy_jnum(run_ftp.r -> 'functionalThresholdPower')::real AS run_ftp_w,
       thresy_jnum(ride_ftp.r -> 'functionalThresholdPower')::real AS ride_ftp_w,
       thresy_jbool(ride_ftp.r -> 'isStale') AS ride_ftp_stale
  FROM lt FULL JOIN run_ftp USING (calendar_date) FULL JOIN ride_ftp USING (calendar_date);

COMMENT ON VIEW garmin_thresholds IS
  'Garmin''s lactate threshold (heart rate, speed) and FTP (running, cycling) with their dates.';

-- Activity weather ----------------------------------------------------------------------------

CREATE VIEW garmin_weather AS
WITH w AS (
  SELECT p.activity_id, p.fetched_at, p.raw,
         thresy_jnum(p.raw -> 'temp') AS t,
         thresy_jnum(p.raw -> 'apparentTemp') AS ta,
         thresy_jnum(p.raw -> 'dewPoint') AS td,
         thresy_jnum(p.raw -> 'relativeHumidity') AS rh
    FROM garmin_payloads p
   WHERE p.feed = 'weather' AND p.activity_id IS NOT NULL AND jsonb_typeof(p.raw) = 'object'
), u AS (
  SELECT w.*, thresy_weather_unit(t, td, rh) AS row_unit FROM w
), majority AS (             -- the unit most readings show, for those that do not tell
  SELECT mode() WITHIN GROUP (ORDER BY row_unit) AS unit FROM u WHERE row_unit IS NOT NULL
), k AS (
  SELECT u.*, coalesce(u.row_unit, m.unit, 'F') AS unit FROM u CROSS JOIN majority m
)
SELECT activity_id,
       thresy_jtime(raw -> 'issueDate') AS issued_at,
       unit AS temp_unit,
       t::real AS temp,
       ta::real AS apparent_temp,
       td::real AS dew_point,
       round((CASE WHEN unit = 'F' THEN (t - 32) / 1.8 ELSE t END)::numeric, 1)::real AS temp_c,
       round((CASE WHEN unit = 'F' THEN (ta - 32) / 1.8 ELSE ta END)::numeric, 1)::real
         AS apparent_temp_c,
       round((CASE WHEN unit = 'F' THEN (td - 32) / 1.8 ELSE td END)::numeric, 1)::real
         AS dew_point_c,
       rh::real AS humidity_pct,
       thresy_jnum(raw -> 'windSpeed')::real AS wind_speed,
       thresy_jnum(raw -> 'windGust')::real AS wind_gust,
       thresy_jnum(raw -> 'windDirection')::real AS wind_direction_deg,
       thresy_jtext(raw -> 'windDirectionCompassPoint') AS wind_compass,
       thresy_jtext(raw #> '{weatherTypeDTO,desc}') AS weather,
       fetched_at
  FROM k;

COMMENT ON VIEW garmin_weather IS
  'Garmin''s activity weather per activity: air temperature (temp_c), dew point, humidity,'
  ' wind; no station or coordinates (docs/garmin-views.md).';

-- Body weight ---------------------------------------------------------------------------------

CREATE VIEW body_weight AS
SELECT DISTINCT ON (calendar_date)
       calendar_date,
       round((CASE WHEN w > 1000 THEN w / 1000 ELSE w END)::numeric, 2)::real AS weight_kg,
       thresy_jtext(r -> 'sourceType') AS source_type,
       fetched_at
  FROM (SELECT thresy_jdate(r -> 'calendarDate') AS calendar_date, thresy_jnum(r -> 'weight') AS w,
               p.feed, p.fetched_at, r
          FROM garmin_payloads p
         CROSS JOIN LATERAL thresy_dated_records(p.raw) AS r
         WHERE p.feed IN ('weigh_ins', 'weigh_ins_history')) s
 WHERE calendar_date IS NOT NULL AND w > 0
 ORDER BY calendar_date, fetched_at DESC, feed = 'weigh_ins' DESC,
          coalesce(thresy_jnum(r -> 'date'), thresy_jnum(r -> 'timestampGMT')) DESC NULLS LAST;

COMMENT ON VIEW body_weight IS
  'Body weight per calendar day from Garmin''s weigh-ins (the last of the day), in kg.';

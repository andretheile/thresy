-- 0016_apple_health: Apple Health's daily numbers, as `coach import apple-health` stores them
-- (docs/apple-health.md).
--
-- What has a place in the Garmin tables goes there too: steps, resting heart rate, active
-- calories and floors into wellness_daily (raw_stats in Garmin's shape, so the views wellness
-- and daily_activity show them), nights into wellness_daily and sleep_levels, workouts into
-- activities (source 'apple_health'). This table keeps every daily number Apple Health sent,
-- one row per day, also when Garmin already has that day, and is the only place for the ones
-- Garmin's columns do not mean: hrv_sdnn_ms above all. Apple's heart rate variability is SDNN
-- from short readings around the clock; hrv_night_avg is rMSSD over the night. The two are not
-- comparable, so Apple's never goes into hrv_night_avg.
--
-- Privileges follow the roles contract: coach_ro and coach_agent read the table through the
-- default privileges of 0001_init and 0002_agent_role.

CREATE TABLE apple_health_daily (
  day              date PRIMARY KEY,           -- the phone's local calendar day
  steps            integer,
  distance_m       real,
  active_kcal      real,
  exercise_min     real,
  stand_hours      real,
  floors_up        real,
  resting_hr       real,
  hrv_sdnn_ms      real,
  spo2_pct         real,
  respiratory_rate real,
  vo2max           real,
  weight_kg        real,
  body_fat_pct     real,
  updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER apple_health_daily_updated_at BEFORE UPDATE ON apple_health_daily
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

COMMENT ON TABLE apple_health_daily IS
  'Apple Health''s numbers per calendar day (coach import apple-health); today''s row is partial.';
COMMENT ON COLUMN apple_health_daily.day IS 'The phone''s local calendar day.';
COMMENT ON COLUMN apple_health_daily.distance_m IS 'Walking and running distance of the day.';
COMMENT ON COLUMN apple_health_daily.exercise_min IS
  'Apple''s exercise minutes; not Garmin''s intensity minutes.';
COMMENT ON COLUMN apple_health_daily.hrv_sdnn_ms IS
  'Heart rate variability as SDNN, the day''s mean of Apple''s short readings; not comparable'
  ' with wellness_daily.hrv_night_avg (rMSSD over the night).';
COMMENT ON COLUMN apple_health_daily.vo2max IS 'Apple''s estimate (cardio fitness), ml/kg/min.';

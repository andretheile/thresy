-- 0008_athlete_thresholds: the athlete's dated reference values (maximum and resting heart rate,
-- lactate threshold heart rate, threshold pace, FTP, CSS, ...), for training zones and for
-- reading an effort against the athlete's own markers.
--
-- One row per value and the day it applies from. The value for a day is the newest row with
-- valid_from <= day; a row for the sport asked about comes before a row for every sport (sport
-- NULL); among rows with the same valid_from the newest id wins (thresy.analysis.thresholds).
-- A correction is a new row, so the history keeps what was in force when. Metric names and
-- sport families are checked in code (thresy.analysis.thresholds.METRICS, thresy.sports.SPORTS),
-- so a new metric needs no migration.
--
-- Privileges (roles table in docs/ARCHITECTURE.md): coach_agent writes it the way it writes
-- planned_workouts (INSERT, UPDATE, DELETE and the id sequence), through
-- `coach athlete thresholds set|delete`. coach_ro and coach_agent read it through the default
-- privileges of 0001_init and 0002_agent_role.

CREATE TABLE athlete_thresholds (
  id          bigserial PRIMARY KEY,
  sport       text,                            -- family (thresy.sports); NULL = every sport
  metric      text NOT NULL,                   -- max_hr, resting_hr, lthr, ftp_w, ...
  value       double precision NOT NULL CHECK (value > 0),
  valid_from  date NOT NULL,                   -- the athlete's local date it applies from
  source      text NOT NULL DEFAULT 'manual'   -- manual | garmin | estimate
              CHECK (source IN ('manual', 'garmin', 'estimate')),
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX athlete_thresholds_metric_idx ON athlete_thresholds (metric, valid_from);

COMMENT ON TABLE athlete_thresholds IS
  'The athlete''s dated reference values; read and write with coach athlete thresholds.';
COMMENT ON COLUMN athlete_thresholds.sport IS 'Sport family; NULL = every sport.';
COMMENT ON COLUMN athlete_thresholds.metric IS
  'max_hr, resting_hr, lthr (bpm); threshold_pace_s_per_km; ftp_w; css_s_per_100m; vo2max;'
  ' weight_kg.';
COMMENT ON COLUMN athlete_thresholds.value IS 'In the unit the metric names (bpm for heart rates).';
COMMENT ON COLUMN athlete_thresholds.valid_from IS 'Local date from which the value applies.';
COMMENT ON COLUMN athlete_thresholds.source IS
  'manual (athlete or test), garmin (copied from Garmin), estimate (derived by the coach).';

DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'coach_agent') THEN
    GRANT INSERT, UPDATE, DELETE ON athlete_thresholds TO coach_agent;
    GRANT USAGE ON SEQUENCE athlete_thresholds_id_seq TO coach_agent;
  ELSE
    RAISE NOTICE 'role coach_agent does not exist; agent grants skipped';
  END IF;
END
$$;

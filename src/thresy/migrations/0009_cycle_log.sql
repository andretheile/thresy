-- 0009_cycle_log: what the athlete tells the coach about her menstrual cycle, next to what
-- Garmin knows (the opt-in `menstrual` feed): period starts and ends, and cycles without a
-- bleed (for instance on hormonal contraception). thresy.analysis.cycle merges it with Garmin's
-- starts: an entry here wins over a Garmin start within 3 days.
--
-- Special-category health data: written and read only while COACH_CYCLE_TRACKING is on (the
-- commands check it; docs/deploy.md, "Privacy"). Switching tracking off leaves the rows; delete
-- them with `coach athlete cycle delete ID` or `DELETE FROM cycle_log`.
--
-- Privileges (roles table in docs/ARCHITECTURE.md): coach_agent writes it the way it writes
-- athlete_thresholds (INSERT, UPDATE, DELETE and the id sequence), through
-- `coach athlete cycle log|delete`. coach_ro and coach_agent read it through the default
-- privileges of 0001_init and 0002_agent_role.

CREATE TABLE cycle_log (
  id          bigserial PRIMARY KEY,
  date        date NOT NULL,                   -- the athlete's local date
  kind        text NOT NULL
              CHECK (kind IN ('period_start', 'period_end', 'none')),
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX cycle_log_date_idx ON cycle_log (date);

COMMENT ON TABLE cycle_log IS
  'Period starts and ends the athlete reports; read and write with coach athlete cycle.';
COMMENT ON COLUMN cycle_log.kind IS
  'period_start, period_end, or none (no bleed in this cycle, e.g. on hormonal contraception).';

DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'coach_agent') THEN
    GRANT INSERT, UPDATE, DELETE ON cycle_log TO coach_agent;
    GRANT USAGE ON SEQUENCE cycle_log_id_seq TO coach_agent;
  ELSE
    RAISE NOTICE 'role coach_agent does not exist; agent grants skipped';
  END IF;
END
$$;

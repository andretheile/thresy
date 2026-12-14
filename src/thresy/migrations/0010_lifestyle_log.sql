-- 0010_lifestyle_log: what the athlete tells the coach about an evening (alcohol, a late or
-- heavy meal, late caffeine, stress, travel, a short night by choice, anything else), next to
-- what Garmin knows (the opt-in `lifestyle_logging` feed). thresy.analysis.lifestyle merges the
-- two: an entry here replaces Garmin's entry of the same kind on the same date. The night
-- context of `coach analysis night` and `readiness` lists the entries of the evening before a
-- night, and `coach analysis lifestyle` compares the nights after each kind with the others.
--
-- `date` is the local date of the evening an entry describes: an entry dated 2030-03-03 belongs
-- to the night that ended on the morning of 2030-03-04 (wake date = date + 1). Athletes rarely
-- log alcohol or meals in Garmin, so what they tell the coach in chat is often the only source.
--
-- Health data the athlete opted in to: written and read only while COACH_LIFESTYLE_TRACKING is
-- on (the commands check it; docs/deploy.md, "Privacy"). Switching tracking off leaves the
-- rows; delete them with `coach athlete log delete ID` or `DELETE FROM lifestyle_log`.
--
-- Privileges (roles table in docs/ARCHITECTURE.md): coach_agent writes it the way it writes
-- cycle_log (INSERT, UPDATE, DELETE and the id sequence), through
-- `coach athlete log add|delete`. coach_ro and coach_agent read it through the default
-- privileges of 0001_init and 0002_agent_role.

CREATE TABLE lifestyle_log (
  id          bigserial PRIMARY KEY,
  date        date NOT NULL,                   -- the local date of the evening
  kind        text NOT NULL
              CHECK (kind IN ('alcohol', 'late_meal', 'heavy_meal', 'caffeine_late', 'stress',
                              'travel', 'short_night_planned', 'other')),
  amount      numeric CHECK (amount IS NULL OR amount > 0 AND kind IN ('alcohol', 'caffeine_late')),
  time        time,                            -- local time, when known
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  CHECK (kind <> 'other' OR coalesce(btrim(note), '') <> '')
);
CREATE INDEX lifestyle_log_date_idx ON lifestyle_log (date);

COMMENT ON TABLE lifestyle_log IS
  'What the athlete reports about an evening; read and write with coach athlete log.';
COMMENT ON COLUMN lifestyle_log.date IS
  'Local date of the evening: the entry belongs to the night with wake date = date + 1.';
COMMENT ON COLUMN lifestyle_log.kind IS
  'alcohol, late_meal, heavy_meal, caffeine_late, stress, travel, short_night_planned, or'
  ' other (note required).';
COMMENT ON COLUMN lifestyle_log.amount IS
  'alcohol: standard drinks; caffeine_late: servings; NULL for the other kinds.';
COMMENT ON COLUMN lifestyle_log.time IS 'Local time of day, when the athlete said it.';

DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'coach_agent') THEN
    GRANT INSERT, UPDATE, DELETE ON lifestyle_log TO coach_agent;
    GRANT USAGE ON SEQUENCE lifestyle_log_id_seq TO coach_agent;
  ELSE
    RAISE NOTICE 'role coach_agent does not exist; agent grants skipped';
  END IF;
END
$$;

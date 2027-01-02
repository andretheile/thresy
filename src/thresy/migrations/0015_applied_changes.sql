-- 0015_applied_changes: what `coach apply` has run, one row per change id (docs/hosted.md), so
-- that a list handed over twice is applied once.
--
-- A row is written and committed with status 'running' before the command runs, and completed
-- afterwards. A row still 'running' when no `coach apply` is at work belongs to a call that died
-- in between: whether the command took effect is unknown, and it is never run again.
--
-- Personal data: `command` and `output` hold the athlete's own words (titles, notes, results).
-- Nothing else refers to these rows. Deleting one makes its id usable again.
--
-- Privileges follow the roles contract: coach_ro and coach_agent read the table through the
-- default privileges of 0001_init and 0002_agent_role; the agent may also write it, because its
-- role may run every command `coach apply` runs. Where the schema belongs to one plain role (a
-- host), nothing is granted.

CREATE TABLE applied_changes (
  id          text PRIMARY KEY CHECK (id ~ '^[A-Za-z0-9._-]{1,64}$'),
  command     jsonb NOT NULL CHECK (jsonb_typeof(command) = 'array'),
  status      text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'done', 'failed')),
  exit_code   integer,
  output      text,
  started_at  timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  CHECK ((status = 'running') = (finished_at IS NULL)),
  CHECK ((status = 'running') = (exit_code IS NULL))
);

COMMENT ON TABLE applied_changes IS
  'Changes run by coach apply, one row per id: each id is applied at most once (docs/hosted.md).';
COMMENT ON COLUMN applied_changes.id IS 'The id the list gave the change.';
COMMENT ON COLUMN applied_changes.command IS
  'The words of the coach command, without a leading "coach" (a JSON array of strings).';
COMMENT ON COLUMN applied_changes.status IS
  'running (not finished, or the call died: outcome unknown), done (exit code 0) or failed.';
COMMENT ON COLUMN applied_changes.output IS
  'What the command printed, credentials masked, shortened in the middle when long.';

DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'coach_agent') THEN
    GRANT INSERT, UPDATE, DELETE ON applied_changes TO coach_agent;
  ELSE
    RAISE NOTICE 'role coach_agent does not exist; agent grants skipped';
  END IF;
END
$$;

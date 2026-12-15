-- 0013_hangboard: the athlete's side of hangboard training (docs/hangboard.md, "The athlete's
-- side"): the boards they own, and every group of identical hangs they did, tests included.
--
-- hangboard_boards holds what `coach hangboard my-board` stores: the boards the athlete owns or
-- uses, each a key of the board catalogue (thresy.hangboard.catalogue, package data). The
-- commands check the key against the catalogue, not this table, because the catalogue is
-- shipped with the code and grows without migrations; the CHECK only holds the shape of a key.
-- A label tells two boards apart (home, gym). At most one active board is the default, the one
-- `coach hangboard plan` and `log` use when no board is named (a partial unique index). A
-- removed board keeps its row (removed_at) so that history can name it; it is never the
-- default.
--
-- hangboard_sets holds what `coach hangboard test` and `log` store: one row per group of
-- identical hangs (sets x reps on one grip at one load). A finger-strength test is one row with
-- protocol and effort `test` and one hang (sets = reps = 1: the best hold of the test). Every
-- row belongs to exactly one session: a session logged without a watch (manual_id, kind
-- hangboard) or a Garmin activity (activity_id), when the watch recorded the session, so that
-- its time is counted once. Deleting the session deletes its sets. planned_id links the
-- planned workout the sets fulfilled (`coach hangboard log --planned`); deleting the workout
-- keeps the sets.
--
-- Nothing derived is stored. The reference strength S20, the grade estimates and the
-- per-athlete calibration of the grips are computed when read, from these raw rows and the
-- model (thresy.hangboard.model, strength, grades, history), so that a model change applies to
-- the whole history. body_weight_kg is the one snapshot: the athlete's weight on the day, so
-- that a later weight change never rewrites what a hang meant.
--
-- planned_workouts: kind `hangboard` (a session of the hangboard plan) defaults to sport climb,
-- in thresy.analysis.adherence.default_sport and in the trigger of 0011, which is replaced
-- below with that one line added.
--
-- Privileges (roles table in docs/ARCHITECTURE.md): coach_agent writes both tables (INSERT,
-- UPDATE, DELETE and the id sequences) through `coach hangboard`, as it writes manual_sessions.
-- coach_ro and coach_agent read them through the default privileges of 0001_init and
-- 0002_agent_role.

CREATE TABLE hangboard_boards (
  id          bigserial PRIMARY KEY,
  board       text NOT NULL CHECK (board ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
  label       text CHECK (label IS NULL OR length(label) BETWEEN 1 AND 40),
  is_default  boolean NOT NULL DEFAULT false,
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  removed_at  timestamptz,
  CONSTRAINT hangboard_boards_removed_not_default CHECK (removed_at IS NULL OR NOT is_default)
);
CREATE UNIQUE INDEX hangboard_boards_one_default ON hangboard_boards ((true))
  WHERE is_default AND removed_at IS NULL;
CREATE UNIQUE INDEX hangboard_boards_active_unique ON hangboard_boards (board, coalesce(label, ''))
  WHERE removed_at IS NULL;

COMMENT ON TABLE hangboard_boards IS
  'The hangboards the athlete uses (catalogue keys); write with coach hangboard my-board.';
COMMENT ON COLUMN hangboard_boards.board IS
  'Key of the board catalogue (coach hangboard boards), e.g. beastmaker-2000.';
COMMENT ON COLUMN hangboard_boards.label IS 'Tells two boards apart: home, gym, ...';
COMMENT ON COLUMN hangboard_boards.is_default IS
  'The board plan and log use when none is named; at most one active board.';
COMMENT ON COLUMN hangboard_boards.removed_at IS
  'When the athlete stopped using it; NULL while in use. History keeps naming it.';

CREATE TABLE hangboard_sets (
  id              bigserial PRIMARY KEY,
  date            date NOT NULL,
  manual_id       bigint REFERENCES manual_sessions (id) ON DELETE CASCADE,
  activity_id     bigint REFERENCES activities (id) ON DELETE CASCADE,
  planned_id      bigint REFERENCES planned_workouts (id) ON DELETE SET NULL,
  board           text NOT NULL CHECK (board ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
  grip            text NOT NULL CHECK (grip ~ '^[a-z0-9-]+:[A-Za-z0-9-]+:[a-z-]+$'),
  hands           smallint NOT NULL CHECK (hands IN (1, 2)),
  protocol        text NOT NULL CHECK (protocol IN ('test', 'max-hang', 'repeater', 'other')),
  sets            smallint NOT NULL CHECK (sets BETWEEN 1 AND 30),
  reps            smallint NOT NULL CHECK (reps BETWEEN 1 AND 30),
  hang_s          real NOT NULL CHECK (hang_s > 0 AND hang_s <= 300),
  rest_s          real CHECK (rest_s IS NULL OR rest_s BETWEEN 0 AND 600),
  set_rest_s      real CHECK (set_rest_s IS NULL OR set_rest_s BETWEEN 0 AND 1800),
  added_kg        real NOT NULL DEFAULT 0 CHECK (added_kg BETWEEN -150 AND 150),
  body_weight_kg  real NOT NULL CHECK (body_weight_kg BETWEEN 25 AND 200),
  effort          text NOT NULL CHECK (effort IN ('test', 'max', 'reserve', 'easy')),
  failed_rep      smallint,
  note            text,
  created_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT hangboard_sets_one_session CHECK (num_nonnulls(manual_id, activity_id) = 1),
  CONSTRAINT hangboard_sets_positive_load CHECK (body_weight_kg + added_kg > 0),
  CONSTRAINT hangboard_sets_test_is_test CHECK ((protocol = 'test') = (effort = 'test')),
  CONSTRAINT hangboard_sets_test_one_hang CHECK (protocol <> 'test' OR (sets = 1 AND reps = 1)),
  CONSTRAINT hangboard_sets_failed_rep
    CHECK (failed_rep IS NULL OR (effort = 'max' AND failed_rep BETWEEN 1 AND sets * reps)),
  CONSTRAINT hangboard_sets_rest_between_reps CHECK (reps > 1 OR rest_s IS NULL)
);
CREATE INDEX hangboard_sets_date_idx ON hangboard_sets (date);
CREATE INDEX hangboard_sets_manual_id_idx ON hangboard_sets (manual_id) WHERE manual_id IS NOT NULL;
CREATE INDEX hangboard_sets_activity_id_idx ON hangboard_sets (activity_id)
  WHERE activity_id IS NOT NULL;
CREATE INDEX hangboard_sets_planned_id_idx ON hangboard_sets (planned_id)
  WHERE planned_id IS NOT NULL;

COMMENT ON TABLE hangboard_sets IS
  'Hangboard hangs, one row per group of identical hangs (a test: one row); write with'
  ' coach hangboard test and log. S20, grades and calibration are computed when read.';
COMMENT ON COLUMN hangboard_sets.date IS 'The athlete''s local date (that of the session).';
COMMENT ON COLUMN hangboard_sets.manual_id IS
  'The logged session (coach manual, kind hangboard) the hangs belong to; or activity_id.';
COMMENT ON COLUMN hangboard_sets.activity_id IS
  'The Garmin activity of the session, when the watch recorded it; or manual_id.';
COMMENT ON COLUMN hangboard_sets.planned_id IS 'The planned workout these hangs fulfilled.';
COMMENT ON COLUMN hangboard_sets.board IS 'Board catalogue key the hangs were done on.';
COMMENT ON COLUMN hangboard_sets.grip IS
  'Grip key of that board: hold:fingers:grip type, e.g. little-edge:4F:half-crimp.';
COMMENT ON COLUMN hangboard_sets.hands IS '2 (both hands) or 1 (a one-arm hang).';
COMMENT ON COLUMN hangboard_sets.protocol IS 'test | max-hang | repeater | other.';
COMMENT ON COLUMN hangboard_sets.sets IS 'Sets in the group.';
COMMENT ON COLUMN hangboard_sets.reps IS 'Hangs per set.';
COMMENT ON COLUMN hangboard_sets.hang_s IS 'Seconds per hang.';
COMMENT ON COLUMN hangboard_sets.rest_s IS 'Seconds of rest between the hangs of a set.';
COMMENT ON COLUMN hangboard_sets.set_rest_s IS 'Seconds of rest between sets.';
COMMENT ON COLUMN hangboard_sets.added_kg IS
  'Weight added to body weight, kg; negative = assistance (pulley, feet).';
COMMENT ON COLUMN hangboard_sets.body_weight_kg IS
  'The athlete''s body weight on the day, kg (a snapshot; later changes do not rewrite it).';
COMMENT ON COLUMN hangboard_sets.effort IS
  'test | max (failed or nothing left) | reserve (done with reserve, as planned) | easy.';
COMMENT ON COLUMN hangboard_sets.failed_rep IS
  'Which hang of the group failed (1 = the first, counted over all sets), effort max only.';

-- Planned workouts: kind hangboard defaults to sport climb ---------------------------------------
-- 0011's function with one line added; it fills the sport of writers that do not set it.

CREATE OR REPLACE FUNCTION planned_workouts_default_sport() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
  IF NEW.sport IS NULL THEN
    NEW.sport := CASE NEW.kind WHEN 'strength' THEN 'strength' WHEN 'cross' THEN 'other'
                 WHEN 'hangboard' THEN 'climb' ELSE 'run' END;
  END IF;
  RETURN NEW;
END
$$;

DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'coach_agent') THEN
    GRANT INSERT, UPDATE, DELETE ON hangboard_boards, hangboard_sets TO coach_agent;
    GRANT USAGE ON SEQUENCE hangboard_boards_id_seq, hangboard_sets_id_seq TO coach_agent;
  ELSE
    RAISE NOTICE 'role coach_agent does not exist; agent grants skipped';
  END IF;
END
$$;

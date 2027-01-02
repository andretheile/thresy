# Thresy architecture

This document is the contract that every work package implements against. If you need to deviate from it, say so in your final report and explain why. Do not silently change a contract another package depends on.

## What we are building

A self-hosted endurance coach, one athlete per deployment. It syncs Garmin data into Postgres, and an AI coding agent answers chat messages and sends proactive messages (morning briefing, debrief after a session) by working in a project directory with CLI tools.

The code will be published as open source, so the repository must work for any athlete and contain nothing specific to one. The first deployment replaces a bot that ran on a Grok VM; that bot's export is in `legacy/` and is used only for import and for parity checks.

Code, comments and docs are in English. The language the coach speaks is a deployment setting (`COACH_LANGUAGE`; the first deployment uses German).

## Principles

1. **Harness-agnostic.** The agent is whichever coding CLI is configured: Claude Code (the default), Codex, or Cursor. Nothing outside `src/thresy/runner/` may depend on a specific harness. That means:
   - Capabilities are plain CLI commands (`coach …`), not MCP servers or harness-specific tools.
   - Agent instructions live in `AGENTS.md`. `CLAUDE.md` contains only `@AGENTS.md`.
   - Memory is files in the coach workspace plus Postgres, never a harness's own memory feature.
   - Conversation continuity belongs to the bridge (message log in Postgres). Resuming a harness-native session is an optimisation, not a requirement: after a harness switch or a lost session, the bridge starts a new session and supplies recent context from the log.
2. **Transport-agnostic.** Telegram is the first transport. A private web page comes later. The agent never calls Telegram; it writes to the `outbox` table and a transport delivers.
3. **Deterministic sync, LLM on demand.** Syncing Garmin data never involves the LLM. The sync poller writes rows and raises `events`; the bridge decides which events start an agent run.
4. **Postgres is the single store.** No SQLite, Parquet or DuckDB. Raw Garmin payloads are kept as `jsonb` so derived columns can be recomputed.
5. **Open-source ready: nothing athlete-specific in git.** `legacy/` and `private/` are ignored. Everything that belongs to one athlete comes from configuration, the database, or `private/`: names, places, coordinates, segment definitions, race lists, paces, heart-rate values, memory files, Garmin activity ids. None of it may appear in code, tests, docs, fixtures or commit messages. Fixtures in the repo are synthetic. Tests that need real data read it from `COACH_LEGACY_DIR`, pick their inputs dynamically (for example "the first three FIT files"), compare against the legacy store rather than against hard-coded numbers, and skip when the directory is unset or missing.
6. **Subscription auth.** With Claude Code the model is reached through the subscription token (`CLAUDE_CODE_OAUTH_TOKEN`). Never pass `--bare` (bare mode ignores that token).
7. **Least privilege for the agent.** The agent has a shell and reads the web, so treat it as the least trusted part of the system. It gets its own database role (`coach_agent`), an environment built from an allow-list rather than inherited from the service, and no access to Telegram, Garmin or Google credentials or to the volumes that hold them. Anything with an external side effect (Garmin writes, calendar changes) is carried out by a service on the agent's request, never by the agent directly. Secrets are never stored in database tables. One kind of key may be handed to the agent: the key of a public, read-only data service that one of its own tools queries (the routing service behind `coach route`). Such a key grants nothing but queries, comes from a free account that is used for nothing else, and is still kept out of logs.

## Components

| Component | Package | Role |
|---|---|---|
| Core | `thresy.config`, `thresy.db`, `thresy.migrate`, `thresy.sports`, `thresy.fit`, `thresy.store`, `thresy.reparse` | Settings, connections, migrations, sport families, FIT parsing, upserts, re-reading stored FIT files |
| Import | `thresy.importer` | One-off import of `legacy/` into Postgres; Apple Health exports as they come (`coach import apple-health`, docs/apple-health.md) |
| Garmin sync | `thresy.garmin`, `thresy.sync` | Auth, polling, wellness and activity ingest, events |
| Analysis | `thresy.analysis`, `thresy.catalog` | Evaluations in one command module per catalog group (`thresy.analysis.commands`), the catalog of evaluations, thresholds and zones, segments, intervals, plots |
| Runner | `thresy.runner` | One interface over Claude Code, Codex and Cursor CLIs |
| Transport | `thresy.transport` | Telegram now, web later |
| Bridge | `thresy.bridge` | Chat loop, sessions, event dispatcher, outbox delivery |
| Tools | `thresy.tools` | Weather, calendar, routes, `coach send`, the plan, sessions logged by hand (`coach manual`), lists of changes from a host (`coach apply`; docs/hosted.md) |
| Hangboard | `thresy.hangboard` | Hangboards as package data, a load factor and an approximate climbing grade per grip, finger-strength test conversion (`coach hangboard boards`, `board`, `grips`: read-only, no database); the athlete's side: their boards and logged hangs (`hangboard_boards`, `hangboard_sets`), S20 history and per-grip calibration computed from them, the plan generator writing planned workouts of kind `hangboard` (`coach hangboard my-board`, `test`, `log`, `plan`, `list`, `delete`, `coach analysis finger-strength`; docs/hangboard.md) |
| Web | `thresy.web` | Read-only dashboard for the athlete in a browser, behind a login (optional service) |
| Coach workspace | `thresy.workspace` (template in `src/thresy/workspace/template/`) | Template of the directory the agent runs in (`AGENTS.md`, playbooks, memory skeleton), shipped as package data; `coach workspace init` |

## Repository layout

```
AGENTS.md  CLAUDE.md  README.md  pyproject.toml  uv.lock
docs/            architecture and per-package notes
src/thresy/      the Python package (see Components; includes migrations/, contract.toml and the
                 coach workspace template in workspace/template/)
tests/           pytest; tests/<package>/ mirrors src
docker/          Dockerfile(s)
compose.yml      production stack (db + app), no published ports
compose.dev.yml  local dev database only
legacy/          old export, ignored by git
```

## Tech stack

- Python 3.13, managed with `uv`. Lint and format with `ruff`. Tests with `pytest`.
- Postgres 16. Driver: `psycopg` 3. No ORM; write SQL.
- Migrations: plain SQL files in `src/thresy/migrations/` plus a small runner that records applied files in `schema_migrations`. No Alembic.
- Settings: `pydantic-settings`, environment variables prefixed `COACH_`, optional `.env`.
- CLI: one entry point `coach` built with `typer`. Each package registers its sub-commands.
- FIT parsing: `fitdecode` (MIT, pure-Python wheel, parity with the old parser). Garmin API: `garminconnect`, pinned.
- Analysis: `pandas`, `numpy`, `matplotlib` (optional extras; core covers `coach db` and `coach sync`). A command whose extra is not installed says so and exits 1.
- The `runner` package uses the standard library only.

## Database contract

All timestamps are `timestamptz` in UTC unless the column name ends in `_local`. Three roles, all created outside migrations (by the Postgres init script and by the test harness) because creating roles needs privileges the application must not have:

| Role | Used by | Rights |
|---|---|---|
| `coach_app` | sync and bridge services, migrations | owns the schema, read/write |
| `coach_agent` | `coach` commands run by the agent | SELECT on everything; INSERT on `outbox` and `agent_requests`; INSERT, UPDATE, DELETE on `planned_workouts`, `races`, `segments`, `segment_efforts`, `athlete_thresholds`, `cycle_log`, `lifestyle_log`, `manual_sessions`, `hangboard_boards`, `hangboard_sets`, `applied_changes`; nothing else |
| `coach_ro` | `coach sql` | SELECT only, read-only sessions, statement timeout |

`coach_agent` may set only `kind` and `payload` when inserting into `agent_requests`, so it cannot forge a finished request. Only the owner can create objects, temporary tables included. `coach_agent` also has USAGE on the id sequences of the tables it may insert into.

```sql
CREATE TABLE activities (
  id              bigint PRIMARY KEY,          -- Garmin activityId
  start_utc       timestamptz,
  start_local     timestamp,
  local_date      date NOT NULL,
  type            text NOT NULL,               -- Garmin typeKey
  is_run          boolean NOT NULL,            -- sport = 'run'
  name            text,
  distance_m      double precision,
  duration_s      double precision,
  moving_s        double precision,
  elapsed_s       double precision,
  avg_hr          real,
  max_hr          real,
  elev_gain_m     real,
  elev_loss_m     real,
  avg_cadence_spm real,
  avg_power_w     real,
  vo2max          real,
  aerobic_te      real,
  anaerobic_te    real,
  training_load   real,
  calories        real,
  location        text,
  has_records     boolean NOT NULL DEFAULT false,
  fit_path        text,                        -- relative to COACH_DATA_DIR
  raw             jsonb,                       -- Garmin summary payload
  source          text NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  -- added by 0006_sports; Garmin summary key in brackets, NULL when Garmin sends none
  sport           text NOT NULL,               -- family, see "Sports" below
  avg_speed_mps   real,                        -- (averageSpeed)
  max_speed_mps   real,                        -- (maxSpeed)
  avg_gap_speed_mps real,                      -- grade-adjusted (avgGradeAdjustedSpeed)
  avg_cadence_rpm real,                        -- (averageBikingCadenceInRevPerMinute)
  max_power_w     real,                        -- (maxPower)
  norm_power_w    real,                        -- (normPower)
  max20_power_w   real,                        -- best 20 minutes (max20MinPower)
  intensity_factor real,                       -- (intensityFactor)
  tss             real,                        -- (trainingStressScore)
  moderate_minutes integer,                    -- (moderateIntensityMinutes)
  vigorous_minutes integer,                    -- (vigorousIntensityMinutes)
  pool_length_m   real,                        -- swim only (poolLength, sent in cm, / 100)
  pool_length_unit text,                       -- swim only (unitOfPoolLength.unitKey)
  active_lengths  integer,                     -- swim only (activeLengths)
  strokes         integer,                     -- swim, row, paddle only (strokes)
  avg_strokes_per_length real,                 -- swim only (avgStrokes)
  avg_stroke_distance_m real,                  -- swim only (avgStrokeDistance)
  avg_stroke_rate real,                        -- swim only (averageSwimCadenceInStrokesPerMinute)
  avg_swolf       real,                        -- swim only (averageSwolf)
  total_sets      integer,                     -- (totalSets)
  total_reps      integer                      -- (totalReps)
);
-- Index (sport, local_date). avg_cadence_spm stays the running cadence.
-- VIEW runs: activities WHERE is_run, plus distance_km, pace_s_per_km
-- (coalesce(moving_s, duration_s) / km) and pace as 'M:SS/km'. Its columns are those of
-- activities before 0006 (it was created with a.*) and stay so.
-- VIEW training_log: one row per activity of every sport and per manual session, without
-- personal columns: id, start_utc, start_local, local_date, sport, type, distance_km,
-- duration_s, moving_s, avg_hr, max_hr, elev_gain_m, training_load, aerobic_te, anaerobic_te,
-- avg_speed_mps, avg_power_w, norm_power_w, tss, calories, has_records, source, and since
-- 0011 manual_id, rpe, srpe_load. A manual session (UNION ALL over manual_sessions) has
-- source 'manual', id and start_utc NULL, type = its kind (else its sport), NULL Garmin
-- measures and srpe_load = rpe x minutes; activities keep their source and have NULL in the
-- three new columns. Never add srpe_load to training_load.
-- VIEW bikes: gear whose type is BIKE, BICYCLE or BIKES, with the columns of VIEW shoes.

CREATE TABLE activity_records (                -- per-second samples from the FIT file
  activity_id  bigint NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
  ts           timestamptz NOT NULL,
  elapsed_s    real NOT NULL,
  lat          double precision,
  lon          double precision,
  alt_m        real,
  dist_m       real,
  speed_mps    real,
  hr           smallint,
  cadence_spm  real,                           -- steps per minute, both feet
  power_w      real,
  resp_rate    real,
  temp_c       real,
  cadence_rpm  real,                           -- revolutions or strokes per minute (rides,
                                               -- swims, rowing, paddling); cadence_spm empty
  PRIMARY KEY (activity_id, ts)
);

CREATE TABLE activity_laps (
  activity_id  bigint NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
  lap_no       smallint NOT NULL,
  start_utc    timestamptz,
  duration_s   real,                           -- timer time
  elapsed_s    real,
  dist_m       real,
  avg_speed_mps real,
  max_speed_mps real,
  avg_hr       real,
  max_hr       real,
  avg_cadence_spm real,
  avg_power_w  real,
  ascent_m     real,
  descent_m    real,
  avg_temp_c   real,
  intensity    text,
  trigger      text,
  wkt_step     smallint,
  avg_cadence_rpm real,                        -- as cadence_rpm
  PRIMARY KEY (activity_id, lap_no)
);

CREATE TABLE activity_lengths (                -- pool swim lengths from the FIT file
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

CREATE TABLE wellness_daily (
  wake_date        date PRIMARY KEY,           -- see "Wake date" below
  sleep_score      smallint,
  sleep_s          integer,
  deep_s           integer,
  light_s          integer,
  rem_s            integer,
  awake_s          integer,
  sleep_start_utc  timestamptz,
  sleep_end_utc    timestamptz,
  hrv_night_avg    real,
  hrv_weekly_avg   real,
  hrv_status       text,
  hrv_balanced_low real,
  hrv_balanced_high real,
  resting_hr       real,
  steps            integer,
  stress_avg       real,
  body_battery_charged smallint,
  sleep_synced_at  timestamptz,                -- when this night's sleep first appeared
  raw_sleep        jsonb,
  raw_hrv          jsonb,
  raw_stats        jsonb,
  updated_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE hrv_readings (                    -- 5-minute readings during sleep
  ts         timestamptz PRIMARY KEY,
  wake_date  date NOT NULL,
  value_ms   real NOT NULL
);

CREATE TABLE sleep_levels (
  start_utc  timestamptz PRIMARY KEY,
  end_utc    timestamptz NOT NULL,
  wake_date  date NOT NULL,
  level_raw  smallint NOT NULL,                -- Garmin activityLevel as delivered
  stage      text NOT NULL                     -- deep | light | rem | awake
);

CREATE TABLE personal_records (
  key text PRIMARY KEY, label text NOT NULL, value double precision,
  activity_id bigint, activity_name text, date date, source text NOT NULL
);

CREATE TABLE segments (
  key text PRIMARY KEY, name text NOT NULL,
  start_lat double precision NOT NULL, start_lon double precision NOT NULL,
  end_lat double precision NOT NULL, end_lon double precision NOT NULL,
  tol_m real NOT NULL DEFAULT 30, dist_min_m real, dist_max_m real,
  max_s real NOT NULL DEFAULT 1800, uphill boolean NOT NULL DEFAULT true, notes text
);
CREATE TABLE segment_efforts (
  segment_key text NOT NULL REFERENCES segments(key) ON DELETE CASCADE,
  activity_id bigint NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
  start_utc timestamptz NOT NULL,
  duration_s real, dist_m real, gain_m real, avg_hr real, max_hr real,
  hr_last60 real, pace_s_per_km real,
  PRIMARY KEY (segment_key, activity_id, start_utc)
);

CREATE TABLE races (
  id bigserial PRIMARY KEY, date date NOT NULL, name text NOT NULL,
  distance_km real, elev_m real, location text, start_time_local time,
  priority text, goal text, status text NOT NULL DEFAULT 'planned',
  activity_id bigint, result jsonb, url text, notes text
);
CREATE TABLE planned_workouts (
  id bigserial PRIMARY KEY, date date NOT NULL, title text NOT NULL,
  kind text, description text, target jsonb,
  status text NOT NULL DEFAULT 'planned',      -- planned | done | skipped | moved
  activity_id bigint, calendar_event_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  sport text NOT NULL,                         -- family (0011); a trigger defaults it from
                                               -- kind: strength -> strength, cross -> other,
                                               -- hangboard -> climb (0013), else run
  manual_id bigint REFERENCES manual_sessions(id) ON DELETE SET NULL
                                               -- or activity_id, never both
);
CREATE TABLE manual_sessions (                  -- coach manual; sessions the watch did not record
  id bigserial PRIMARY KEY,
  date date NOT NULL,                          -- the athlete's local date
  start_time time,                             -- local, when known
  sport text NOT NULL,                         -- family of thresy.sports (CHECK)
  kind text,                                   -- free text: bouldering, gym, yoga, ...
  duration_s integer NOT NULL,                 -- > 0
  distance_m double precision,                 -- when given
  rpe smallint,                                -- session RPE 1-10 (Foster et al. 2001)
  note text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE hangboard_boards (                 -- coach hangboard my-board; docs/hangboard.md
  id bigserial PRIMARY KEY,
  board text NOT NULL,                         -- board catalogue key (checked by the commands)
  label text,                                  -- home, gym, ...
  is_default boolean NOT NULL DEFAULT false,   -- at most one active default
  note text, created_at timestamptz NOT NULL DEFAULT now(),
  removed_at timestamptz                       -- no longer used; never the default
);
CREATE TABLE hangboard_sets (                   -- coach hangboard test|log; one group of hangs
  id bigserial PRIMARY KEY,
  date date NOT NULL,                          -- the athlete's local date
  manual_id bigint REFERENCES manual_sessions(id) ON DELETE CASCADE,  -- exactly one of
  activity_id bigint REFERENCES activities(id) ON DELETE CASCADE,     -- these two
  planned_id bigint REFERENCES planned_workouts(id) ON DELETE SET NULL,
  board text NOT NULL, grip text NOT NULL,     -- catalogue key, grip key (little-edge:4F:half-crimp)
  hands smallint NOT NULL,                     -- 1 or 2
  protocol text NOT NULL,                      -- test | max-hang | repeater | other
  sets smallint NOT NULL, reps smallint NOT NULL,   -- a test: one hang
  hang_s real NOT NULL, rest_s real, set_rest_s real,
  added_kg real NOT NULL DEFAULT 0,            -- negative = assistance
  body_weight_kg real NOT NULL,                -- snapshot on the day
  effort text NOT NULL,                        -- test | max | reserve | easy
  failed_rep smallint,                         -- the hang that failed (effort max)
  note text, created_at timestamptz NOT NULL DEFAULT now()
);                                             -- S20, grades, calibration: computed when read
CREATE TABLE athlete_thresholds (               -- coach athlete thresholds; docs/analysis.md
  id bigserial PRIMARY KEY,
  sport text,                                  -- family; NULL = every sport
  metric text NOT NULL,                        -- max_hr | resting_hr | lthr | ftp_w | ...
  value double precision NOT NULL, valid_from date NOT NULL,
  source text NOT NULL DEFAULT 'manual',       -- manual | garmin | estimate
  note text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE cycle_log (                        -- coach athlete cycle; opt-in (COACH_CYCLE_TRACKING)
  id bigserial PRIMARY KEY, date date NOT NULL,
  kind text NOT NULL,                          -- period_start | period_end | none
  note text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE lifestyle_log (                    -- coach athlete log; opt-in (COACH_LIFESTYLE_TRACKING)
  id bigserial PRIMARY KEY,
  date date NOT NULL,                          -- the evening's local date (wake date - 1)
  kind text NOT NULL,                          -- alcohol | late_meal | heavy_meal | caffeine_late |
                                               -- stress | travel | short_night_planned | other
  amount numeric,                              -- alcohol: standard drinks; caffeine_late: servings
  time time,                                   -- local time, when known
  note text,                                   -- required for other
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE applied_changes (                  -- coach apply; docs/hosted.md
  id text PRIMARY KEY,                         -- the change's id in the list: applied at most once
  command jsonb NOT NULL,                      -- the words of the coach command
  status text NOT NULL DEFAULT 'running',      -- running (never run again) | done | failed
  exit_code integer, output text,              -- what it printed: redacted, shortened
  started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz
);

CREATE TABLE agent_sessions (
  id uuid PRIMARY KEY, chat_id text NOT NULL, runner text NOT NULL,
  native_session_id text, day date NOT NULL, status text NOT NULL DEFAULT 'active',
  started_at timestamptz NOT NULL DEFAULT now(), last_used_at timestamptz
);
CREATE TABLE agent_runs (
  id bigserial PRIMARY KEY, session_id uuid REFERENCES agent_sessions(id),
  trigger text NOT NULL,                       -- user_message | morning_briefing | post_run | post_session | ...
  runner text NOT NULL, model text, status text NOT NULL,
  started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
  cost_usd real, usage jsonb, error_kind text, error_detail text
);
CREATE TABLE messages (
  id bigserial PRIMARY KEY, ts timestamptz NOT NULL DEFAULT now(),
  chat_id text NOT NULL, direction text NOT NULL,   -- in | out
  kind text NOT NULL DEFAULT 'text',                -- text | photo | choice | choice_answer | voice
  text text, attachments jsonb, transport text NOT NULL, transport_msg_id text,
  run_id bigint REFERENCES agent_runs(id)
);
CREATE TABLE outbox (
  id bigserial PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now(),
  chat_id text,                                -- NULL = the default chat
  kind text NOT NULL,                          -- text | photo | document | choice
  text text, file_path text, options jsonb, run_id bigint,
  sent_at timestamptz, transport_msg_id text, error text
);
CREATE TABLE events (
  id bigserial PRIMARY KEY, ts timestamptz NOT NULL DEFAULT now(),
  kind text NOT NULL, payload jsonb NOT NULL DEFAULT '{}',
  dedupe_key text UNIQUE, processed_at timestamptz, processed_by text
);
CREATE TABLE sync_state (
  key text PRIMARY KEY, value jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE garmin_payloads (                 -- see "Garmin feeds" below
  feed        text NOT NULL,                   -- registry name, e.g. 'training_status', or '<feed>_history'
  key         text NOT NULL,                   -- ISO date | activity id | 'current' | '<start>/<end>'
  day         date,                            -- day feeds (history chunks: first day)
  activity_id bigint REFERENCES activities(id) ON DELETE CASCADE,  -- activity feeds
  raw         jsonb NOT NULL,                  -- as Garmin sent it, identity fields removed
  fetched_at  timestamptz NOT NULL DEFAULT now(),   -- last successful fetch
  changed_at  timestamptz NOT NULL DEFAULT now(),   -- last time raw differed
  PRIMARY KEY (feed, key)
);
CREATE TABLE apple_health_daily (              -- coach import apple-health; see "Apple Health" below
  day date PRIMARY KEY,                        -- the phone's local calendar day
  steps integer, distance_m real, active_kcal real, exercise_min real, stand_hours real,
  floors_up real, resting_hr real,
  hrv_sdnn_ms real,                            -- SDNN: not comparable with hrv_night_avg (rMSSD)
  spo2_pct real, respiratory_rate real, vo2max real, weight_kg real, body_fat_pct real,
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE agent_requests (                  -- see "Agent requests" below
  id bigserial PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now(),
  kind text NOT NULL, payload jsonb NOT NULL DEFAULT '{}',
  status text NOT NULL DEFAULT 'pending',      -- pending | running | done | failed
  result jsonb, error text, run_id bigint,
  started_at timestamptz, finished_at timestamptz, handled_by text
);
```

Add indexes where queries need them (at least `activities(local_date)`, `hrv_readings(wake_date)`, `messages(chat_id, ts)`, unprocessed `events`, unsent `outbox`).

### Wake date

Garmin keys sleep and HRV by the calendar date on which the athlete woke up. "Last night" is the row whose `wake_date` is today. The old bot repeatedly reported the night before because it read yesterday's key. Every reader and writer uses `wake_date` with this meaning, and `sleep_synced_at` records when a night first arrived so the coach can say "not synced yet" instead of showing stale data.

The daily summary in the same row (`raw_stats`, `steps`, `stress_avg`, `body_battery_charged`) is Garmin's summary of **calendar day** `wake_date`, midnight to midnight: the sync fetches it for that date and `thresy.store` refuses one whose `calendarDate` differs. So the row of D holds the night that ended on the morning of D and the day D that followed; the evening before that night is the day D − 1, in the previous row. The view `daily_activity` (migration 0014) has that summary as typed columns, one row per day (`day` = `wake_date`): steps, active time, intensity minutes, floors, stress level and minutes per stress band, Body Battery; negative "no data" values are NULL. `coach_ro` and `coach_agent` read it. Columns: `docs/analysis/recovery.md` ("What the wellness data hold").

### Sports

Every activity has a sport family in `activities.sport`: `run`, `ride`, `swim`, `walk` (walking, hiking, mountaineering, snowshoeing), `ski` (resort, backcountry, cross-country, snowboard), `row`, `paddle` (kayak, canoe, SUP), `climb`, `strength`, `cardio` (indoor cardio, elliptical, stair stepper, HIIT), `mobility` (yoga, pilates, breathwork, meditation), `multisport` (multi-sport, triathlon, duathlon, transitions) or `other`. `is_run` is `sport = 'run'`; it keeps its meaning for every type that counted as a run before.

There is one mapping from Garmin's `activityType.typeKey` and `parentTypeId` to a family: `thresy.sports.sport_of` (an explicit table of type keys, then keyword rules for keys it does not know, then the parent type: 1 running, 2 cycling, 26 swimming), and its twin in the database, the SQL function `thresy_sport(type_key, parent_type_id)`, which a test holds to the same answers. Nothing else decides what sport an activity is. A mapping change changes both and comes with a migration that replaces the function and recomputes `sport` and `is_run`.

Each family has a display metric (`thresy.sports.display_metric`): pace per km for `run` and `walk`, km/h for `ride`, `ski` and `paddle`, pace per 100 m for `swim`, pace per 500 m for `row`, and time only for the rest.

FIT cadence: for sports whose cadence is revolutions or strokes (cycling, swimming, rowing, paddling) records and laps carry it in `cadence_rpm` / `avg_cadence_rpm` as the file has it, and `cadence_spm` stays empty; foot sports keep `cadence_spm` in steps per minute. In a multi-sport file each leg follows its own session's sport.

### Store rules

All writes go through `thresy.store`. Its rules:

- A missing or error payload never overwrites a stored value.
- `steps` never decreases (the current day's count is partial).
- `sleep_synced_at` is set once, the first time real sleep data arrives (`sleepTimeSeconds > 0`; Garmin's pre-sync placeholder does not count).
- Store functions do not insert events. Callers decide from the return values, so importing history raises none.
- `activities.sport` and `is_run` come from `thresy.sports`. Swim columns are filled for swims only, `strokes` for swims, rowing and paddling only (Garmin also counts strokes on rides).
- `replace_activity_records` replaces records and laps, and the lengths when it is given them (`lengths=None` keeps the stored ones, for callers that do not parse them).
- Garmin `sleepLevels.activityLevel` maps to 0 = deep, 1 = light, 2 = rem, 3 = awake. This was established from the data; the old bot treated 2 as awake, which is wrong.

### Events

The sync poller inserts; the bridge consumes and sets `processed_at`. `dedupe_key` makes inserts idempotent. Dates and hours inside dedupe keys are UTC, except `wake_date`, which is Garmin's calendar date.

| kind | dedupe_key | payload |
|---|---|---|
| `sleep_arrived` | `sleep:<wake_date>` | `{wake_date}` |
| `new_activity` | `activity:<id>` | `{activity_id, type, is_run}` |
| `garmin_auth_required` | `garmin_auth:<date>` | `{reason}` |
| `sync_failed` | `sync_failed:<date>:<hour>` | `{error}` |
| `backup_failed` | `backup_failed:<date>` | `{error, last_success_at}` |

### Agent requests

The agent's own tools only read public data services (weather, routing). The agent cannot reach Garmin or any other service that holds the athlete's account or changes something outside. When it needs a service to act, a `coach` command inserts a row into `agent_requests` and can wait for the result; the owning service picks it up, sets `status`, and writes `result` or `error`. The bridge uses the same table for chat commands such as `/sync`.

| kind | handled by | payload | result |
|---|---|---|---|
| `sync_now` | sync | `{}` | `{new_activities: [ids], sleep_synced: bool, wake_date}` |

More kinds (Garmin courses, calendar events) follow with their packages. Requests that change or delete external data will need the athlete's confirmation in chat before a service executes them.

### Garmin feeds

Beyond activities, sleep, HRV, daily stats, personal records and gear, the sync fetches the Garmin feeds registered in `thresy.garmin.feeds` (training readiness and status, max metrics, body battery, stress, scheduled workouts, zones, thresholds, splits, weather, ...) and stores each payload in `garmin_payloads`: raw first, typed later. Nothing in the sync depends on a payload's inner structure; readers that need typed values add views or columns once real payloads have been inspected, and must handle shapes changing. Before storing, the sync removes identity fields (names, email addresses, profile images, locations, phone numbers, birth dates, serial numbers, account and device ids, anything credential-like) and replaces device-id map keys with `device`, `device_2`, …; `coach sync scrub` applies the same rules to payloads stored earlier. Empty answers are never stored and never overwrite a payload. Feeds with special-category data are opt-in (`Feed.opt_in` names the setting, off by default): left out of `all` until the athlete switches them on. Day feeds are keyed by date, activity feeds by activity id, profile feeds by `current`; the backfill's range payloads live under `<feed>_history` keyed `<start>/<end>`. Writes go through `thresy.store`; the agent reads them with `coach sync feed NAME` or SQL. Feeds, due logic and settings: `docs/sync.md`.

Typed views over the feeds that hold Garmin's own estimates (migration 0012, optional, empty while a feed is not synced): `garmin_training_readiness`, `garmin_training_status`, `garmin_race_predictions`, `garmin_vo2max`, `garmin_scores`, `garmin_thresholds` (one row per calendar day or date), `garmin_weather` (per activity) and `body_weight` (per day). They find records by content, merge each feed with its history (each day once: primary device, then newest payload), turn unexpected JSON types into NULL, and hold no account or device ids or coordinates. `coach_ro` and `coach_agent` read them. Evaluations read them through `thresy.analysis.garmin_views` and show Garmin's numbers beside thresy's, marked as Garmin's estimates, never as inputs of thresy's own fits. Columns and caveats: `docs/garmin-views.md`.

### Apple Health

Apple Health data have no server to poll: an app on the phone sends them, and `coach import apple-health` stores what it sent. `thresy.importer.apple_health` translates an export into the payload shapes `thresy.store` takes (marked `"source": "apple_health"` in `raw`, `raw_stats` and `raw_sleep`), so nights, daily summaries and workouts share the tables, views and evaluations of Garmin's. `apple_health_daily` keeps every daily number, the ones without a Garmin column included. Unlike the legacy import it is used again and again, so it raises the sync's events for the current night and new workouts. It never overwrites a night, summary or activity of another source, and Apple's HRV (SDNN) never goes into `hrv_night_avg` (rMSSD). Only a fixed list of metrics is read; nothing special-category, no device names and no routes are stored. Thresy opens no port for it: whoever receives the phone's requests hands them to the command. Rules and limits: `docs/apple-health.md`.

### Files

Original FIT files are stored as `fit/<YYYY>/<activity_id>.fit` under `COACH_DATA_DIR`, where `YYYY` is the year of the activity's local start; `activities.fit_path` holds that relative path. Because the originals are kept, a parser that learns something new can fill in history without a new download (`thresy.reparse`).

## Runner contract

`thresy.runner` hides the coding CLI. Standard library only.

```python
@dataclass(frozen=True)
class RunRequest:
    prompt: str
    cwd: Path
    session_id: str | None = None            # harness-native id to resume; None starts a new session
    model_tier: Literal["fast", "smart"] = "smart"
    timeout_s: float = 900
    env: Mapping[str, str] = field(default_factory=dict)   # added to the child environment
    system_append: str | None = None         # extra system instructions; prepended to the prompt if the harness has no such option
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None   # reasoning effort; None = the harness default

@dataclass(frozen=True)
class Started:  session_id: str | None
@dataclass(frozen=True)
class Progress: kind: Literal["text", "tool"]; text: str
@dataclass(frozen=True)
class Final:    result: RunResult
RunEvent = Started | Progress | Final

@dataclass(frozen=True)
class RunResult:
    ok: bool
    text: str                                 # the agent's final answer
    session_id: str | None
    error_kind: Literal["rate_limit", "auth", "timeout", "crash", "cancelled", "other"] | None
    error_detail: str | None
    cost_usd: float | None
    usage: dict | None
    duration_s: float
    runner: str
    model: str | None
    credential_expires_at: datetime | None = None   # set only when the harness reports when its credential ends

class AgentRunner(Protocol):
    name: str
    capabilities: RunnerCapabilities          # supports_resume, supports_streaming, supports_system_append
    def run(self, req: RunRequest) -> RunHandle: ...   # an AsyncIterator[RunEvent] with cancel(), result(), aclose()
    async def healthcheck(self) -> Health      # binary found, version, auth looks usable
```

Rules:

- **Events.** `Started` comes at most once and may be absent when the run fails early. The stream ends with exactly one `Final`, including on timeout, crash and `handle.cancel()`. `run` never raises for agent-side failures. If the consuming task itself is cancelled, the run is stopped and `CancelledError` propagates without a `Final`.
- **Stopping.** On timeout or cancellation the whole child process group is stopped (SIGINT, then SIGTERM, then SIGKILL). Once the harness has reported its final result, the runner waits only a short, configurable time for the process to exit before stopping it, so a lingering child cannot hold back an answer that is already there.
- **Environment.** The child does not inherit the service's environment. It gets an allow-list (basic process variables, the harness's own auth and configuration variables, explicitly configured pass-through names) plus the adapter's configured additions and `req.env`. The bridge uses `req.env` to hand the agent its own database URLs and settings.
- **No personal text on the command line.** Prompts and appended system instructions reach the harness through stdin or a private temporary file, not through arguments, because arguments are visible to every user on the host. Where a harness offers no alternative, the adapter's docs say so.
- **Cost** is per run, not cumulative over a resumed session.
- **Effort** is a hint. An adapter maps it to its CLI's own mechanism or ignores it (`RunnerCapabilities.supports_effort`). A level the harness or model does not accept never costs the answer: a run that fails before producing any output is retried once without the level, so the session id in `Final` can differ from the one in `Started`. The bridge sets the level separately for chat runs and for proactive runs.
- **Selection.** `get_runner(name, config)` returns the adapter for `claude`, `codex`, `cursor` or `fake`. Model tiers map to concrete model names per runner through config. Unattended-permission flags are adapter config because the container is the sandbox.

## Transport contract

```python
class Transport(Protocol):
    name: str
    async def start(self, on_message: Callable[[InboundMessage], Awaitable[None]]) -> None
    async def send(self, item: OutboundItem) -> str      # returns transport message id
    async def set_busy(self, chat_id: str, busy: bool) -> None   # e.g. typing indicator
```

Only allow-listed chat ids are accepted; everything else is dropped.

## CLI contract

`coach db migrate|status|reparse-fit [--sport ride,swim] [--since YYYY-MM-DD] [--limit N]` · `coach import legacy [--limit N]` · `coach import apple-health FILE...|-` (docs/apple-health.md) · `coach sync once|poll|backfill|login|request|status` (backfill also `--feeds/--no-feeds`, `--activity-feeds`) · `coach sync feeds [--json]` · `coach sync feed NAME [--day DATE | --activity ID] [--json]` (stored Garmin feeds, read-only) · `coach sync forget FEED...` (deletes a feed's stored payloads; read/write role) · `coach sync scrub [--dry-run]` (today's identity rules on stored payloads; read/write role) · `coach analysis …` (see `docs/analysis.md`) · `coach analysis catalog [--group G] [--sport S] [--search WORDS]` (which evaluation answers a question; no database) · `coach athlete thresholds show|set|history|delete` (writes `athlete_thresholds`) · `coach athlete cycle log|show|delete` (writes `cycle_log`; only with `COACH_CYCLE_TRACKING`) · `coach athlete log add|show|delete` (writes `lifestyle_log`; only with `COACH_LIFESTYLE_TRACKING`) · `coach weather` · `coach route plan|show|export` (see `docs/routes.md`) · `coach web run|password|demo` (see `docs/web.md`) · `coach plan …` (`--sport` on add and change, `done --manual ID`) · `coach manual add|list|change|delete` (writes `manual_sessions`: sessions the watch did not record) · `coach hangboard boards|board KEY|grips KEY --grade G` (grips, load factors and approximate grades of a hangboard; no database, see `docs/hangboard.md`) · `coach hangboard my-board add|list|default|remove` (writes `hangboard_boards`) · `coach hangboard test|log|list|delete` (writes `hangboard_sets`, and `manual_sessions` for a new session; `--planned ID` marks a planned workout done) · `coach hangboard plan --age N --years-climbing N [--save]` (`--save` writes `planned_workouts` of kind `hangboard`; safety refusals exit 1 with `{error, refused}`) · `coach races …` · `coach apply [FILE] [--budget-s N]` (a list of changes to the athlete's own records, each id at most once; writes `applied_changes`; exit 0 worked through, 1 database error, 2 not the documented form, 5 busy; for a host, docs/hosted.md) · `coach backup run|restore-check|status|schedule` · `coach workspace init|scripts|check` · `coach chat search "<words>"` (read-only) · `coach runner check [--isolation]` · `coach sql "<select>"` (read-only role) · `coach schema [TABLE]` (readable tables and columns, read-only role) · `coach send text|photo|choice …` (writes `outbox`) · `coach bridge run`. Commands print human-readable text by default and JSON with `--json`.

## Configuration

`COACH_DATABASE_URL`, `COACH_DATABASE_URL_RO`, `COACH_DATA_DIR` (FIT files, plots), `COACH_WORKSPACE_DIR`, `COACH_TZ` (default `UTC`), `COACH_LANGUAGE` (default `en`), `COACH_NAME` (default `Thresy`, the name the coach uses for itself), `COACH_ATHLETE_SEX` (`m` or `f`, optional: the default of `coach analysis effort --sex`; the bridge hands it to the agent), `COACH_SPORTS` (default `run`: the sport families the coach coaches, a comma list of `thresy.sports` families; the bridge hands it to the agent, always set), `COACH_DEBRIEF_SPORTS` (default `COACH_SPORTS`: the families whose uploads get a debrief; handed to the agent too), `COACH_CYCLE_TRACKING` (default off: opt in to menstrual-cycle and pregnancy data; the sync fetches the opt-in feeds only with it on, and the bridge hands it to the agent, always as `true` or `false`; docs/deploy.md, "Privacy"), `COACH_LIFESTYLE_TRACKING` (default off, the same for logged alcohol, caffeine, food, water and glucose), `COACH_RUNNER` (default `claude`), `COACH_TELEGRAM_TOKEN`, `COACH_TELEGRAM_CHAT_IDS`. `COACH_AGENT_DATABASE_URL` is the `coach_agent` URL the bridge hands to the agent as its `COACH_DATABASE_URL`. `COACH_LEGACY_DIR` points tests and the importer at the old export. Without `COACH_DATABASE_URL` the commands connect with libpq's own variables when `PGHOST` or `PGSERVICE` is set (the read-only connection only while `COACH_DATABASE_URL` is unset too; not the bridge, the dashboard or the backup), and where `COACH_TZ` or `COACH_LANGUAGE` is unset, `BOARD_TIME_ZONE` and `BOARD_LANGUAGE` count: what a host gives every program (docs/hosted.md).

Per runner (`<NAME>` is `CLAUDE`, `CODEX` or `CURSOR`): `COACH_<NAME>_BIN`, `COACH_<NAME>_ARGS`, `COACH_<NAME>_PERMISSION_ARGS`, `COACH_<NAME>_MODEL_FAST`, `COACH_<NAME>_MODEL_SMART`, `COACH_<NAME>_ENV`, `COACH_<NAME>_PASS_ENV` (parent variables the agent may inherit), `COACH_<NAME>_EXIT_WAIT_S`. A package that needs more settings defines its own settings class from `thresy.config.SETTINGS_CONFIG`.

Further settings, each documented with its package: `COACH_HOME_LOCATION` (default place for `coach weather`), `COACH_ROUTE_*` (routing service, its key and the map tiles for `coach route`, docs/routes.md; the bridge hands them to the agent), `COACH_WEB_*` (the dashboard, its password hash and session secret, docs/web.md; only the `web` service gets them), `COACH_SYNC_*` (docs/sync.md), `COACH_BRIDGE_*` (docs/bridge.md), `COACH_BACKUP_*` (docs/backup.md), `COACH_AGENT_USER` and `COACH_AGENT_USER_HELPER` (the user switch, docs/runners.md).

Garmin (sync only): `COACH_GARMIN_EMAIL`, `COACH_GARMIN_PASSWORD`, `COACH_GARMIN_TOKEN_DIR`. Model credential (bridge only), by harness: `CLAUDE_CODE_OAUTH_TOKEN`, `CODEX_API_KEY`, `CURSOR_API_KEY`. In `Settings` an empty value counts as unset.

Compose-level variables, never passed into app containers: `DB_SUPERUSER_PASSWORD`, `DB_APP_PASSWORD`, `DB_AGENT_PASSWORD`, `DB_RO_PASSWORD`, `AGENT_CLI`, `AGENT_CLI_VERSION` (mandatory; `latest` opts out of pinning), `DB_MEM_LIMIT`, `SYNC_MEM_LIMIT`, `BRIDGE_MEM_LIMIT`.

## Deployment

One Compose stack on the server, no published ports:

- `db`: postgres:16-alpine, named volume, internal network only.
- `migrate`: one-shot, applies migrations; the other app services start after it succeeds.
- `sync` and `bridge`: the same app image, on the internal network plus an egress network. Non-root user, `init: true` so the agent's stray child processes are reaped, a memory limit on every service because the host is shared and has no swap.

Each service gets only the environment and volumes it needs; there is no blanket `env_file`. Garmin credentials and tokens exist only in `sync` (own volume). The Telegram token and the model credential exist only in `bridge`. The agent's workspace and home directory are volumes of `bridge`.

Volumes: `db-data`; `app-data` (`COACH_DATA_DIR`, original FIT files: read/write in `sync`, read-only in `bridge`, so the agent cannot alter source data); `garmin-auth` (`sync` only); `workspace` and `agent-home` (`bridge` only). Files the agent produces, such as plots, go under `out/` in the workspace, and `coach send` accepts paths only from there. `bridge` holds all three database URLs and hands the agent only the `coach_agent` and `coach_ro` ones. `ANTHROPIC_API_KEY` must stay unset where subscription auth is used, because it takes precedence over the subscription token. The agent CLI version is pinned in the image and upgraded deliberately.

A fifth service, `backup`, runs `coach backup schedule` with read-only mounts of the data and workspace volumes and its own `backups` volume (see "Backups").

An optional sixth service, `web` (Compose profile `web`), runs `coach web run` from the same image with only the read-only database URL and its own secrets, and is published by the deployment's reverse proxy (see "Web dashboard").

The model credential is not in any service's environment: it sits in a file in the agent's home volume that only the agent user can read, and the user-switch helper loads it after switching. The `bridge` container keeps only the SETUID and SETGID capabilities, which that helper needs; every other service drops all capabilities and sets no-new-privileges. Services run from a working directory the agent cannot write, because settings may be read from a `.env` file there.

### The agent runs as its own Unix user

An environment allow-list alone does not isolate the agent: a process can read the environment of every other process of the same user through `/proc`, and the bridge's environment holds the Telegram token, the read/write database URL and the model credential. So inside the `bridge` container the bridge runs as user `coach` and starts the agent CLI as a second user, `agent`, that owns the workspace and the agent's home directory. Requirements:

- The agent's processes cannot read the bridge's (or PID 1's) environment or files, and cannot signal the bridge.
- Nothing secret appears on a command line while switching users; the agent's environment is still exactly the runner's allow-list plus `req.env`.
- The bridge can read `out/` in the workspace and write `inbox/`; the agent can read `inbox/` and write `out/`.
- The runner stays harness-neutral: switching users is a setting of the shared subprocess layer, off by default so local development needs no second user.

## Coach workspace contract

`src/thresy/workspace/template/` is a generic template, shipped in the package (wheel and image alike; `COACH_WORKSPACE_TEMPLATE` points `coach workspace init` at another one); a deployment's workspace volume is seeded from it once and then belongs to the agent. Athlete-specific content never comes from the template.

- `AGENTS.md` (with `CLAUDE.md` containing only `@AGENTS.md`): who the coach is, how to behave, which commands exist, where memory lives. It names no athlete.
- `playbooks/chat.md`, `playbooks/morning-briefing.md`, `playbooks/post-session.md`, plus further playbooks the coach reads on demand (week planning, race preparation, one per sport under `playbooks/sports/`). The bridge names the first three in its prompts.
- `memory/`: Markdown files the coach reads at the start of a session and edits as it learns: `athlete.md`, `places.md`, `fitness.md`, `preferences.md`, `goals.md`, `journal.md`, together about 10 KB at most so they can be read in full every session. The template holds empty skeletons with instructions; a deployment's real files are seeded from `private/` and live only in the workspace volume and its backups.
- `scripts/`: analysis scripts the agent wrote and decided to keep, because the question will come up again. It belongs to the agent; the template never writes into it, and `playbooks/scripts.md` holds the convention (a header saying what the script answers, how to call it and what its numbers mean; `coach workspace scripts` lists them from those headers). A script useful beyond one athlete is marked as a candidate for the project, and a person carries it into the repository as a tested `coach analysis` command. The agent has no repository credentials and never publishes code: it is the least trusted part, its scripts are written against private data, publication cannot be undone, and code it pushed would later run on the trusted side.
- `out/` for files the agent produces, `inbox/` for files the athlete sent.

Rules the agent follows, stated in `AGENTS.md`: its final reply is the chat message and it sends nothing in between unless it carries content; the exact reply `NO_REPLY` sends nothing; "last night" means `wake_date` equal to today; numbers come from `coach` commands or SQL, never from memory of earlier conversations; anything it should remember goes into `memory/` or the plan tables, because sessions end daily.

## Web dashboard

`thresy.web` serves a dashboard for the athlete in a browser: an overview of what the database knows (last night, this week's plan against what was run, recent runs and the sessions of every other sport, hours per sport, shoes and bikes, trends, races, the state of the sync). It is optional and off unless configured (docs/web.md). Its contract:

- **Read-only.** The service connects with the `coach_ro` role and nothing else. It cannot change data, send messages or start agent runs. Chatting with the coach in the browser would be a transport (`thresy.transport`) and is not part of the dashboard. Numbers come from the same functions as the `coach analysis` commands, so the page and the coach never disagree.
- **Behind a login, always.** Every page and every data request needs a session; only the login page and its assets are public. One athlete, one password: only a salted hash of it is configured (`coach web password` generates a password and its hash), sessions are signed cookies (`HttpOnly`, `Secure`, `SameSite=Lax`) that expire, and failed logins are rate-limited per client and overall. There is no default password: without a configured hash and session secret the service refuses to start.
- **Private by construction.** Pages are sent with `noindex`, `no-store`, a strict content security policy without inline script, and no framing. The browser talks only to the service: no fonts, scripts, map tiles or analytics from third parties.
- **Least privilege.** The service gets the read-only database URL and its own two secrets. It never gets Garmin, Telegram, model, routing or backup credentials or the workspace, and it drops all capabilities like the other services. Its secrets are kept out of logs.
- **Behind a reverse proxy.** The service listens on a Compose network and is published by the deployment's reverse proxy, which terminates TLS; Thresy still publishes no host port. The proxy-specific part (labels, network, certificate resolver, host name) is deployment configuration: the base `compose.yml` holds none of it, and host names live in the deployment's `.env`. Client addresses are taken from a forwarded header only when the deployment says which proxy to trust.
- **A demo without data.** `coach web demo` renders the dashboard from synthetic data, for screenshots, review and the documentation. Nothing athlete-specific is in git, as everywhere.

## Routes

`coach route` plans running routes and reads route files (`thresy.tools`, docs/routes.md). Its contract:

- **One routing interface.** Routes are computed on OpenStreetMap data by a routing service behind one small interface. openrouteservice is the first provider, either the hosted service with a free key or a self-hosted instance by URL. Nothing outside that interface knows the provider. Without a configured service, planning fails with a message that says what to set; reading and exporting route files still work.
- **Files out, nothing stored.** A route is a GPX file in the workspace's `out/`, optionally with a picture (map and elevation profile). Nothing is written to the database, and the tool never writes to Garmin, komoot or any other account: the athlete imports the file themselves. Sending a course to Garmin will be an `agent_requests` kind with confirmation, not part of this tool.
- **History stays local.** How much of a route lies on ground the athlete has run before (ridden, for a bike route: `coach route plan --sport ride|gravel|mtb`), and which stored segments it passes, is computed from the database. Recorded tracks are reduced to grid cells in SQL; a command never loads the samples of many activities into Python, because the agent shares the bridge's memory limit.
- **What leaves the machine.** A routing request carries the coordinates of the start and of the points to pass. With map tiles switched on, the tile server sees which tiles are fetched. Nothing else is sent: no history, no name, no activity ids. docs/routes.md and the README say so.
- **Honest numbers.** The command reports the distance and ascent the route actually has, including when a requested distance could not be met, and reports a value it does not have (surface, elevation) as missing.
- **Attribution and policies.** Pictures carry the attribution the map data and the services require. Tiles are fetched within the tile server's usage policy (identifying user agent, on-disk cache, a few tiles per picture) and can be switched off.
- **Tests never reach the network.** The routing service and the tile server are replaced in tests; fixtures use invented coordinates.

## Backups

`coach backup run` writes to the target in `COACH_BACKUP_URL` (`file:///path` or `gs://bucket/prefix`): a compressed Postgres dump, original FIT files not yet uploaded, and the workspace's `memory/` and `scripts/`. With `COACH_BACKUP_AGE_RECIPIENT` set, everything is encrypted with `age` before it leaves the host. The storage credential can create objects but not read, overwrite or delete them; retention is the bucket's lifecycle policy, not the application's. The last successful backup is recorded in `sync_state`, a failure raises a `backup_failed` event that the bridge reports like `sync_failed`, and `coach backup restore-check` proves a dump can be restored into a scratch database. Secrets are never part of a backup.

## Rules for work packages

- Stay inside the paths your package owns. If you need a change elsewhere, report it instead of making it.
- Shared files have one owner, the foundation package: `pyproject.toml`, `uv.lock`, `.env.example`, `compose.yml`, `compose.dev.yml`, `docker/`, `migrations/`, `tests/conftest.py`, `src/thresy/config.py`, `src/thresy/cli.py`. Other packages list what they need from these in their report (a dependency, a variable, a volume, a table change).
- Do not push to any remote, and do not touch the server.
- Logs never contain secrets. Log with the standard `logging` module and never configure it yourself: `coach` does that once (`thresy.logs`: no request logging of HTTP clients, every record redacted). Register a secret that does not come from the environment with `thresy.logs.register_secret`, and pass error texts that leave the process another way (stored in the database, sent to the chat) through `thresy.logs.redact` (docs/deploy.md, "Logs and secrets").
- The development Mac has about 6 GB of free disk. Do not build the app image locally, do not pull large images, and do not run the full legacy import locally (use `--limit`).
- Every package ships tests, and `uv run ruff check` and `uv run pytest` pass before you report.
- CI (`.github/workflows/ci.yml`, owned by the foundation package) runs lint, the whole suite, the Linux-only isolation and backup tests and an image build on every push and pull request. It uses no secrets and must never reach Garmin, Telegram or a model provider.
- Report honestly: what you verified by running it, what you could not verify, and every deviation from this document.

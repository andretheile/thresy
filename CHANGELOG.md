# Changelog

All notable changes to Thresy are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html) (before 1.0, a minor version may
change behaviour).

## [Unreleased]

### Added

- `coach import apple-health FILE...|-`: Apple Health data for an athlete with an Apple Watch, from the JSON that the iPhone app Health Auto Export sends or saves. Steps, resting heart rate, active energy and floors, nights with their stages, and workouts go into the tables and views of Garmin's data (activities with `source` `apple_health`); the new table `apple_health_daily` (migration 0016) has all daily numbers, among them distance, exercise minutes, HRV as SDNN, blood oxygen, VO2max and weight. Exports may repeat and overlap; Garmin's nights, summaries and activities are never touched; the current night and new workouts raise the sync's events. Cycle, medication, nutrition and similar data, device names and workout routes in an export are not read. Not yet run with a real iPhone. docs/apple-health.md.
- `contract.toml`: the command `import_apple_health` and the table `apple_health_daily`, both additive.
- Workspace: AGENTS.md names `apple_health_daily` and warns that Apple's SDNN is not Garmin's rMSSD.

### Fixed

- `coach analysis segments history` with a connection that may only read, as in a host, no longer prints a `WARNING psycopg: error ignored terminating …` line on stderr now and then. Its result was right.

### Upgrade notes

- Run `coach db migrate` (migration 0016: the table `apple_health_daily`) and `coach workspace init` (the updated AGENTS.md).

## [0.6.0] - 2027-01-02

The coach's commands inside a host that has a database and an assistant of its own
(docs/hosted.md): they find the database without a URL, the contract names the commands such an
assistant may run, and `coach apply` carries out the changes it asks for. A deployment of your own
keeps working as before.

### Added

- `coach apply [FILE] [--budget-s N] [--json]`: applies a list of changes to the athlete's own records, `{"changes": [{"id": "c-1", "do": ["plan", "skip", "12"]}]}`, for a host's script that may write while its assistant may only read. `do` is the words of one `coach` command, run in the same process with its own checks, never through a shell; only commands that change the plan, races, sessions logged by hand, thresholds, the cycle and lifestyle log and hangboard data run, everything else is refused. Each id is applied at most once over any number of calls (table `applied_changes`, migration 0015): a repeated id returns the stored outcome, and one whose call died is reported as unknown and never run again. At most 50 changes a call; what was not started is `waiting`. The table keeps the words and the output of each change until you delete them (docs/hosted.md). Exit codes: 0 worked through, 1 database error, 2 not the documented form, 5 another `coach apply` is at work.
- `contract.toml`: `[[assistant.commands]]`, 17 commands that only read (`coach analysis` with all its evaluations, the plan, races, sessions logged by hand, thresholds, cycle and lifestyle log, hangboards, the state of the sync, `coach schema`). They need a role with SELECT and a read-only session, no network, no settings and no files.
- `contract.toml`: `[package].extra = "analysis"` (a host installs `thresy[analysis]`), `[commands].apply` with its input, output and exit codes, and the tables `planned_workouts`, `races`, `hangboard_boards`, `hangboard_sets`, `segments`, `segment_efforts` and `applied_changes` in `[database].tables`.
- docs/hosted.md: what the commands need inside a host, what its assistant can read, how a script uses `coach apply`, how `coach sync once --json` can start a briefing or a debrief, and how a script plans routes.

### Changed

- Without `COACH_DATABASE_URL` the commands connect with libpq's own variables when `PGHOST` or `PGSERVICE` is set. The read-only connection (`coach sql`, `coach schema`, `coach chat`) does so only while `COACH_DATABASE_URL` is unset too: beside a `COACH_DATABASE_URL`, a missing `COACH_DATABASE_URL_RO` is still an error. The bridge, the dashboard and the backup still need their URLs. An explicit URL always wins, and the error when nothing is set names both ways.
- Where `COACH_TZ` or `COACH_LANGUAGE` is unset or empty, the host's `BOARD_TIME_ZONE` and `BOARD_LANGUAGE` count before UTC and `en`; an invalid value is a settings error.
- A command whose extra is not installed exits 1 with one line that names the extra: `coach analysis`, `bridge`, `backup` and `web` whatever follows, `--help` included (until now "No such command"), and `coach weather` and `route` when they are run (until now a traceback). `coach --help` lists the first four as not installed.
- `COACH_NO_DOTENV=1` holds for the settings of `coach route` and `coach weather` too, which read a `.env` file regardless.
- Help texts and the question `coach analysis catalog` shows for `cycle` no longer assume the athlete's gender.

### Upgrade notes

- Run `coach db migrate` (migration 0015: the table `applied_changes`; the agent's role may write it). In Docker `docker compose up -d` does it before the other services start (docs/deploy.md, "Upgrading").
- The workspace template is unchanged, so `coach workspace init` has nothing new to bring.
- No setting has to change in a deployment made from `compose.yml` or `.env.example`. Only where `COACH_DATABASE_URL`, `COACH_TZ` or `COACH_LANGUAGE` was missing and the environment has `PGHOST`, `PGSERVICE`, `BOARD_TIME_ZONE` or `BOARD_LANGUAGE` does a command now use it.
- If you set `COACH_NO_DOTENV=1` yourself and kept `COACH_ROUTE_*` or `COACH_HOME_LOCATION` in a `.env` file, put them into the environment.
- `contract.toml` changes are additive: `schema_version` stays 1. A host that installed `thresy` without an extra has to lock `thresy[analysis]` for `coach analysis`.

### Known limits

- A host passes no settings to its assistant's commands, so the cycle and lifestyle commands say there that tracking is off although the athlete opted in, and `coach analysis effort` uses the default of `--sex` (docs/hosted.md).
- Weather and routes need the network and are not among the assistant's commands; a script can run them (docs/hosted.md, "Routes").
- The commands were tested in the environment of a host (clean variables, a role with SELECT only, 1 GB of data memory, 64 processes), also without network over a Unix socket with peer authentication and `PGREQUIREPEER`; not yet inside a real host's workspace or with a live assistant.
- No evaluation changed: the limits of the evaluations listed under 0.5.0 and earlier still apply.

## [0.5.0] - 2026-12-16

How active and how stressful a day was, each value against the athlete's usual day of the same
kind (training or rest): Garmin's daily summary as a view, `coach analysis day`, and the
evening's day in the night context, so the coach can tell a rest day spent on the feet from a
quiet one.

### Added

- View `daily_activity` (migration 0014): Garmin's daily summary per calendar day as typed columns, one row per day: steps and step goal, minutes active, highly active and sedentary, intensity minutes (moderate, vigorous, and moderate + 2 x vigorous), floors, active calories, average and maximum stress level, minutes per stress band, Body Battery at wake, highest, lowest, charged and drained. Negative "no data" values are NULL. `coach_ro` and `coach_agent` read it; `contract.toml` lists it.
- `coach analysis day [--date D] [--days N] [--json]`: how active and how stressful a day was, each value against the athlete's usual day of the same kind (training or rest) over the 60 days before (median, middle 80 %, high or low; not judged with fewer than 14 such days). On a training day the totals include the session, so they are shown but not judged; the steps outside the sessions are judged instead (no activity judgement when they cannot be computed). Body Battery is a finding only when lower than usual; Garmin's low band (25 or less) is shown beside the value. Short findings state facts, not causes. Default yesterday; today, and a past day until the sync has read it `COACH_SYNC_STEPS_FINAL_AFTER_H` hours after it ended, are partial and not judged in the direction a value can still move (a total not low). `--days N` lists the days in a table. Definitions: docs/analysis/recovery.md, "day".
- The night context of `coach analysis night` and `readiness` has the evening's day (`context.day`): an unusually active day (on a training day: besides the sessions), much high stress during the day and Body Battery lower than usual are new `factors` (`active_day`, `high_stress_day`, `body_battery_low`) and one line of text. `training_explains` is unchanged.
- Workspace: AGENTS.md lists `coach analysis day` and the view; the morning briefing looks at the day before, and at how active a rest day was when it matters.

### Upgrade notes

- Run `coach db migrate` (migration 0014: the view `daily_activity`) and `coach workspace init` (the updated AGENTS.md and `playbooks/morning-briefing.md`).
- In Docker the usual upgrade does both (docs/deploy.md, "Upgrading"): `docker compose up -d` runs the migration before the other services start, and the bridge runs `coach workspace init` on its next start, which updates `AGENTS.md` and `playbooks/` (here `playbooks/morning-briefing.md`); `memory/` and `scripts/` are left alone.
- `contract.toml` gains the view `daily_activity` and its columns, an additive change: nothing else in it changes and `schema_version` stays 1.

### Known limits

- `daily_activity` reads Garmin's daily summary (`wellness_daily.raw_stats`): a day without a stored summary has no row, or a row of mostly NULL values. A value Garmin leaves out or reports as no data is NULL; which values a watch records (floors, intensity minutes, Body Battery) depends on the device.
- A value is judged only against at least 14 complete earlier days of the same kind among the 60 before it that have the value: a new athlete, or one with few rest days or few training days, gets the values and their usual median without a judgement.
- The steps outside the sessions cannot be computed on a day with a multisport activity, a session logged by hand or an activity without a step count (Garmin's summaries of rides and swims carry none), nor when the activities hold more steps than the day. Such a training day gets no activity judgement and does not count towards the usual value of other training days, so an athlete who trains mostly on such sessions gets none at all.
- Stress and Body Battery are Garmin's own estimates from its own models: `day` compares them with the athlete's own values and uses no study of their validity, and Garmin's low band of Body Battery (25 or less) is shown as information only. That the four stress durations of the summary count exactly the minutes in the four bands of Garmin's manual was not checked against the stress readings (docs/analysis/recovery.md, "day").
- In the morning, yesterday is usually still partial (until the sync has read it `COACH_SYNC_STEPS_FINAL_AFTER_H` hours after it ended, 12 by default): the night context and the morning briefing see numbers that can still change, with the average stress not judged and no total judged low.
- The morning briefing's new step (`playbooks/morning-briefing.md`: the day before, and an active rest day before a session that needs fresh legs) has not been used by a live coach yet.
- The known limits of 0.4.0 still apply (that version's "Known limits", below).

## [0.4.0] - 2026-12-15

Finger-strength training on a hangboard, for climbers and boulderers: the coach tests finger
strength, plans blocks with loads from the last test and logs hangs from chat, on the athlete's
own board. The Beastmaker 2000 comes first; every grip on it has an approximate climbing grade.

### Added

- `coach hangboard`: hangboards for finger-strength training. `boards`, `board` and `grips` are read-only and need no database; the athlete's side (next entry) does. `coach hangboard boards` lists the boards; `coach hangboard board KEY [--scale font|v|french|uiaa|yds]` lists every grip of a board (hold x fingers x grip type) easiest first, with its load factor and an approximate climbing grade; `coach hangboard grips KEY --grade G [--spread N]` lists the grips around a grade. The Beastmaker 2000 comes first. Monos and full crimp are listed but never prescribed. The library (`thresy.hangboard`) also converts finger-strength tests (two-arm on any edge, one-arm on 20-22 mm) to one reference strength. The model, its sources and its assumptions are in docs/hangboard.md.
- The athlete's side of `coach hangboard` (tables `hangboard_boards` and `hangboard_sets`, migration 0013; the agent's role may write both):
  - `coach hangboard my-board add|list|default|remove`: the athlete's boards from the catalogue; the first is the default.
  - `coach hangboard test TEST --added KG [--seconds 10]`: a finger-strength test on one of the board's tests, stored in a new or given session (sport climb, kind hangboard); prints S20, the grade it suggests with its uncertainty and the change since the last and the first test. Body weight from `--weight`, the stored `weight_kg` or Garmin's weigh-in, else refused. `--grip KEY` records a maximal hang on any grip to calibrate it.
  - `coach hangboard log --set "little-edge:4F:half-crimp 5x1 10s/3min +12kg fail=5"`: hang groups from chat, several in one call, into a new logged session, `--manual ID` or `--activity ID`; grips are checked against the board, monos and full crimp logged with a warning. `--planned ID` copies a planned session's prescription and marks it done.
  - `coach hangboard plan --age N --years-climbing N [--weeks 4] [--per-week 2] [--goal strength|mixed|endurance] [--focus edges|pockets|mixed] [--save]`: a block on the athlete's board with loads from the last test (at most 6 weeks old): max hangs (10 s at the load held for 13 s, 3 min rest, after López-Rivera & González-Badillo), repeaters (7 s on, 3 s off), a written-out warm-up, a deload week and a retest. Refuses under 16, in the first year of climbing, with an injured finger and on two hangboard days in a row; repeaters only with one or two years of climbing; never monos, full crimp or one-arm grips. `--save` writes planned workouts of the new kind `hangboard` (sport climb) with the prescription in `target.hangboard`.
  - `coach hangboard list|delete`: the logged hang groups.
  - Per-grip calibration: test and maximal efforts give the athlete's own load factor per grip, shrunk towards the model's (which counts as two efforts); the plan uses it.
- `coach analysis finger-strength [--weeks N] [--scale S]`: S20 history with grades and changes, retest due, grip calibration, weekly hangboard volume, planned hangboard sessions done and missed.
- Workspace playbook `playbooks/sports/hangboard.md`: onboarding, testing, planning, logging from chat, progress and safety; AGENTS.md and `strength.md` point to it.

### Changed

- `coach analysis adherence` and `coach plan done --activity auto` keep hangboard work and other climbing apart: a workout of kind `hangboard` is done only by a hangboard session (a logged session of kind `hangboard`, or one with hangboard sets), and a climb workout of another kind not by a logged hangboard session; an activity with hangboard sets and other climbing may do either.

### Upgrade notes

- Run `coach db migrate` (migration 0013: `hangboard_boards`, `hangboard_sets`, kind `hangboard` planned as climb) and `coach workspace init` (the new playbook and the updated AGENTS.md).
- In Docker the usual upgrade does both (docs/deploy.md, "Upgrading"): `docker compose up -d` runs the migration before the other services start, and the bridge runs `coach workspace init` on its next start, which adds `playbooks/sports/hangboard.md` and updates `AGENTS.md` and `playbooks/`; `memory/` and `scripts/` are left alone.
- `contract.toml` is unchanged: `schema_version` stays 1, and the new tables `hangboard_boards` and `hangboard_sets` are not in it.

### Known limits

- Grip grades, and the grade a test suggests, are approximate: the strength-to-grade fit has a residual SD of 11.7% of body weight, about 3.3 IRCRA steps, so about ±3 grades (docs/hangboard.md, "The fit").
- One board so far, the Beastmaker 2000; docs/hangboard.md, "Adding a board", says how to add one.
- The Beastmaker 2000's board file (`src/thresy/hangboard/boards/beastmaker-2000.toml`) lists four open questions about its layout: two pairs of monos or three monos; the asymmetric 3-finger pockets, 40 mm on the left and 20 mm on the right; which holds take one hand only (the centre pocket and the middle edge); and the unmeasured angle of the sloping 2-finger pockets, for which the model uses 18 mm.
- Boulder grades err on the hard side: the fit does not keep boulder and sport apart (only two of its anchors are boulder groups), and studies of bent-elbow pulling suggest boulderers are stronger at a given IRCRA grade (docs/hangboard.md, "The fit").
- The hangboard playbook (`playbooks/sports/hangboard.md`) has not been used by a live coach yet.
- The known limits of 0.3.0 still apply (that version's "Known limits", below).

## [0.3.0] - 2026-12-14

The coach coaches the athlete's sports (`COACH_SPORTS`), not only runs. Sessions the watch did
not record count, rides and swims get their own evaluations, Garmin's own numbers can be read
beside thresy's, and the dashboard shows every sport.

### Added

#### Coach for the athlete's sports

- `COACH_SPORTS` (the sports the coach coaches, families of `thresy.sports`, default `run`) and `COACH_DEBRIEF_SPORTS` (which uploads get a debrief, default `COACH_SPORTS`); both are handed to the agent.
- Debriefs by sport: a new activity of a family in `COACH_DEBRIEF_SPORTS` gets one, and the prompt names the sport ("post-ride debrief. New ride uploaded: ..."; swims in metres, sessions without a distance in minutes). Uploads in a row are merged across sports; a multisport parent gets none unless `multisport` is listed.
- Workspace playbooks per sport: `playbooks/sports/run.md`, `ride.md`, `swim.md` and `strength.md` (strength, climbing, mobility): metrics, thresholds, sessions and what to look at after one, planning, common mistakes. `week-plan.md` plans weeks of several sports (hours per sport, hard days across sports, where strength and climbing go); `onboarding.md` asks for the sports, thresholds per sport and what the watch does not record.
- `coach route plan --sport ride|gravel|mtb` plans bike routes (openrouteservice's cycling-road, cycling-regular, cycling-mountain); familiar ground and the usual start then come from the athlete's rides. `coach route show --sport` likewise.
- The workspace template ships in the package (`src/thresy/workspace/template/`): `pip install thresy` then `coach workspace init` works without a checkout.

#### Every session counts

- `coach manual add|list|change|delete`: sessions the watch did not record (bouldering, gym, yoga, a ride without the watch), stored with sport family, kind, duration, optional start time, distance, session RPE (1-10) and note in `manual_sessions` (migration 0011). The agent's role may write the table.
- The load group (`load`, `weeks`, `months`, `consistency`, `adherence`, `quality`) counts logged sessions: their time always, their distance when given. Their session RPE load (RPE x minutes, Foster et al. 2001) is reported apart (`srpe_load`, `manual_sessions`, `without_rpe`) and never added to Garmin's training load.
- Hard sessions: a logged session rated RPE 7 or more is hard (`source: manual`, reason `rpe`); `hrv`, `readiness` and the night context count it as a strain day. Unrated logged sessions are easy.
- Planned workouts have a sport (`planned_workouts.sport`, `coach plan add|change --sport`, default run); matching (`coach plan done --activity auto`, `adherence`) looks for a session of that sport, an activity or a logged session. `coach plan done --manual ID` links a logged session (`planned_workouts.manual_id`). New kinds `endurance` and `technique` for every sport.
- `training_log` has the logged sessions as rows (`source = 'manual'`) and three new columns at the end: `manual_id`, `rpe`, `srpe_load`.

#### Sport-specific evaluations

- `coach analysis power-curve [--days N | --since D --until D] [--compare-last-season]`: mean-maximal power from 5 s to 60 min from the ride records (Garmin's summary bests for rides without them), with ride, date, indoor or outdoor, W/kg (a stored `weight_kg`, else Garmin's weigh-in nearest to the day), the same dates last season, critical power (Monod & Scherrer), the FTP estimate with its confidence, and Garmin's own cycling FTP beside it (`garmin_ftp`).
- `coach analysis ride-climbs [ACTIVITY]`: VAM, power, W/kg and heart rate per climb.
- `coach analysis cadence [ACTIVITY | --days N]`: time in cadence bands, coasting, and cadence in each power zone.
- `coach analysis indoor-outdoor [--days N]`: power per heartbeat of steady rides indoors against outdoors.
- `coach analysis swim [ACTIVITY]`: a pool swim length by length (pace per 100 m, strokes, SWOLF, stroke), its sets and rests, and the drift of pace and SWOLF.
- `coach analysis swim-trend [--days N] [--stroke S]`: pace, SWOLF, strokes per length and stroke rate of steady sets by month, with a trend.
- `coach analysis css [--test400 ID --test200 ID | --t400 T --t200 T]`: critical swim speed from a test or from the bests (Wakayoshi et al. 1992).

#### Web dashboard

- Activities page (`/activities?sport=&year=`): every session of a year, or one sport family, in that sport's units (pace per km, km/h and watts, pace per 100 m, or time); the runs page is its run tab. Sessions logged in chat appear as "logged".
- A page for every session that is not a run (`/activities/<id>`): rides with speed, power (NP, IF, TSS), cadence in rpm, heart rate, altitude and the track; pool swims with sets, every length and pace per 100 m; hikes with climbing rate; other sports by time.
- Shoes and bikes (`/gear`): distance against the planned maximum, activities, first use; retired gear marked.
- Today: hours per sport per week over the last 12 weeks and this week's hours per sport, shown when the athlete did more than one sport. The coach's latest message may also be the debrief of another sport (`post_session`), labelled "Debrief"; a debrief of runs keeps "Run debrief".
- The demo athlete also swims, rides indoors with power and outdoors, does strength work, went on a hike and keeps shoes and bikes.
- Sessions logged in chat in the dashboard: the activities list shows them as "logged" with the athlete's word for them, time, RPE, session RPE load and a short note; hours by sport say how many hours were logged without a watch; a planned workout fulfilled by a logged session shows it; the Data page counts them. The demo athlete logs bouldering, a gym session and yoga.
- A pool swim's pace in the activities list is the one its page shows (over the active lengths).

#### Garmin's own numbers

- Typed views over Garmin's own numbers (migration 0012, optional, docs/garmin-views.md): `garmin_training_readiness`, `garmin_training_status`, `garmin_race_predictions`, `garmin_vo2max`, `garmin_scores`, `garmin_thresholds`, `garmin_weather` and `body_weight`. They read payloads stored by 0.2.0 and by this version alike.
- `coach analysis garmin-status [--days N] [--date D]`: Garmin's training status, ACWR and load, load balance, readiness, VO2max, endurance and hill score, race predictions, lactate threshold and FTP, each with its date and change, each marked as Garmin's estimate.
- `coach analysis readiness`: Garmin's training readiness with its main factors and against its own 60-day median (`garmin_readiness`).
- `coach analysis predict`: Garmin's own prediction for 5 km, 10 km, half and marathon beside thresy's (`garmin_prediction`), never part of the fit.
- `coach analysis fitness`: Garmin's daily VO2max with one decimal, endurance score and hill score per month (`vo2max_precise`, `endurance_score`, `hill_score`); the text adds their columns only when there are values.
- `coach analysis heat` and `efficiency --heat-adjust`: the air temperature of Garmin's activity weather when the watch recorded none (`temp_used: weather`), and `--temp-source weather`.
- `thresy.analysis.garmin_views.body_weight(conn, day)`: the nearest weigh-in within 30 days, for W/kg.
- `coach sync scrub [--dry-run]`: applies the identity rules to payloads already stored. Run it once after upgrading (`docker compose run --rm sync coach sync scrub`).

### Changed

- `playbooks/post-run.md` is now `playbooks/post-session.md`, for every sport; the run specifics moved to `playbooks/sports/run.md`. The debrief prompt says `Follow playbooks/post-session.md.`; otherwise a run's debrief prompt is unchanged. `coach workspace init` removes the old `post-run.md` from an existing workspace and reports it (`removed`, also in `--json`).
- The coach's brief names `$COACH_SPORTS` and reads as the running coach it was with the default `run`.
- The coach's brief and playbooks know the new commands: `coach manual` for sessions the watch did not record (logged in the run the athlete mentions them, with the session RPE), plans by sport (`coach plan add --sport`, `done --manual`), the ride and swim evaluations, and Garmin's own numbers (`garmin-status`, Garmin's readiness and prediction), quoted as Garmin's estimates and never as the verdict.
- A debrief of sports other than runs is recorded with the trigger `post_session` (runs only: `post_run`, as before); a new activity the bridge does not debrief is marked `bridge:not-debriefed:<family>` (was `bridge:not-a-run`).
- The Docker image no longer copies `workspace/`; the template comes with the package.
- `thresholds-estimate --sport ride` computes the FTP from the rides' per-second power instead of Garmin's `maxAvgPower_1200` (which it still uses for rides without power records), with the function `power-curve` uses; without a 20-minute best it suggests critical power with confidence `low`, and it marks a 20-minute best that was probably not all-out as `low` (short of what the 3-15 min bests predict, or a curve flat from 20 to 30 min). The FTP is never below the best hour: when the best 60 minutes reach 95 % of the best 20, the suggestion is the best hour (`best_60min`, confidence `low`). New JSON keys `confidence_note`, `critical_power`, `max_effort_check`, `curve_check`, `garmin_ftp` (Garmin's own cycling FTP, never mixed in); text lines `confidence low: ...`, `alternative: critical power ...` and `Garmin's estimate: ...`.
- `thresholds-estimate --sport swim` uses the function of `css`: confidence `low` for an implausible 400/200 pair; new JSON keys `source`, `css_mps`, `ratio_400_200`, `notes`, and `from_length`/`to_length` in the evidence.
- Web dashboard: with more than one sport the navigation shows "Activities" instead of "Runs", and the runs page carries the sport tabs; an athlete who only runs sees the pages as before. `/runs/<id>` of a session that is not a run shows that session's page in its own units instead of the run page. Every page links to shoes and bikes in its footer.
- `coach plan done --activity auto` links a strength session to a planned `strength` workout and a session of another sport than run and strength to a planned `cross` workout, as `adherence` already counted them; before it linked only runs.
- Existing planned workouts get a sport from their kind: `strength` → strength, `cross` → other, everything else → run.
- Garmin payloads lose account ids (`userProfilePK`, `userId`, `ownerId`, …) and device ids (`deviceId`) before storing; maps keyed by device id get the keys `device`, `device_2`, … (primary training device first).
- `coach analysis readiness --json`: `garmin_readiness` replaces `garmin` (always null) and `garmin_note`; the text's last line shows Garmin's readiness or "none stored for DATE".
- `coach analysis heat`: `no_temperature` has `in_weather`, and its `way_forward` names `--temp-source weather` or the backfill (`--activity-feeds`) instead of saying thresy does not read the weather yet; JSON has `temp_used`.

Without logged sessions every evaluation prints what 0.2.0 printed and JSON outputs only gain new keys, except the Garmin readiness line of `readiness` (above).

### Upgrade notes

- `coach db migrate` applies 0011 and 0012; in Docker, `docker compose up -d` runs it (docs/deploy.md, "Upgrading"). 0011 gives every existing planned workout a sport from its kind (`strength` → strength, `cross` → other, every other kind → run); 0012 only adds views and their helper functions.
- Then run `coach sync scrub` once (first with `--dry-run`, which only counts, if you like), in Docker `docker compose run --rm sync coach sync scrub`. It removes the account and device ids that Garmin payloads stored before 0.3.0 still hold, renames device-id map keys to `device`, `device_2`, …, keeps `fetched_at` and `changed_at`, and deletes a payload left empty. It is idempotent and never contacts Garmin; the Garmin views do not need it.
- New optional settings `COACH_SPORTS` and `COACH_DEBRIEF_SPORTS`, which compose.yml passes to the bridge; compare `.env.example` and `compose.yml` with your copies. With neither set, the coach stays a running coach and debriefs runs only.
- The workspace template moved into the package (`src/thresy/workspace/template/`): the repository's top-level `workspace/` is gone, and so is `/app/workspace` in the image. If you set `COACH_WORKSPACE_TEMPLATE` to that directory, unset it or point it at your own copy. Rebuild the image (`docker compose build`). The bridge updates the workspace's `AGENTS.md` and `playbooks/` on its next start, adds `playbooks/sports/` and removes `playbooks/post-run.md` (now `post-session.md`); `memory/` and `scripts/` are left alone.
- Optional, to fill the Garmin views with history: `coach sync backfill --since <YYYY-MM-DD> --no-wellness --no-fit --activity-feeds`, in Docker `docker compose run -d --name thresy-backfill sync coach sync backfill --since <YYYY-MM-DD> --no-wellness --no-fit --activity-feeds` (docs/deploy.md, "History"). Sync passes store Garmin's day feeds for today and yesterday only, and the activity feeds (activity weather among them, which `heat` reads) only for activities a pass inserted since 0.2.0. A backfill run under 0.2.0 already fetched the day feeds' history unless it had `--no-feeds`; chunks stored complete are skipped without a request. The day feeds cost about 238 requests per year of history with all feeds on, the activity feeds up to 7 requests per activity without stored ones; `--no-feeds` fetches only the activity feeds, and without `--activity-feeds` the summary says how many requests they would take.
- `contract.toml` changes are additive: new optional settings `COACH_SPORTS` and `COACH_DEBRIEF_SPORTS`, table `manual_sessions`, optional views `garmin_training_readiness`, `garmin_training_status`, `garmin_race_predictions`, `garmin_vo2max`, `garmin_scores`, `garmin_thresholds`, `garmin_weather` and `body_weight` with their columns, and in `training_log` rows for the logged sessions and three columns at the end (`manual_id`, `rpe`, `srpe_load`); `schema_version` stays 1 and the hosts are unchanged.
- For consumers of `training_log`: a logged session's row has `source = 'manual'` and `id` NULL (as are `start_utc`, `moving_s` and every Garmin measure). A consumer that joins on `id` or assumes it is not null should filter by `source` or handle NULL.

### Known limits

- Triathlon specifics (multisport child activities, bricks, transitions) are not covered yet.
- The bike profiles of `coach route plan --sport ride|gravel|mtb` were tested against a fake openrouteservice only, not against the real API.
- No real Garmin weigh-in has been seen: `body_weight` assumes the entry `calendarDate`, `weight` in grams, `date` or `timestampGMT`, because the samples had none (docs/garmin-views.md, "What is not verified", which lists the views' other assumptions too).
- The ride, swim and strength playbooks (`playbooks/sports/`) have not been used by a live coach yet.
- Garmin's payload shapes for cycle and lifestyle data are partly unverified: no active pregnancy and no alcohol entry was seen in a real payload (docs/analysis/recovery.md, `cycle` and `lifestyle`, "seen in real payloads").
- Garmin's feeds have run against one account and one device only: which feeds answer 403 on others, whether the 28-day history range holds for every method and whether the refresh intervals are worth their requests are open (docs/sync.md, "What is verified, and what is not").
- The Codex and Cursor runners are still unverified against the real CLIs (docs/runners.md).

## [0.2.0] - 2026-12-14

Thresy stores and evaluates rides, swims, hikes and the other sports Garmin records, not only
runs, and the coach looks up a tested evaluation before it writes SQL.

### Added

#### Sport model

- Every activity has a sport family in `activities.sport` (run, ride, swim, walk, ski, row, paddle, climb, strength, cardio, mobility, multisport, other), from `thresy.sports` and its SQL twin `thresy_sport()` (migration 0006).
- Ride, swim and strength columns from Garmin's summary: speed, normalized and 20-minute power, TSS, ride cadence, pool length, lengths, strokes, stroke rate, SWOLF, sets and reps.
- FIT files: rpm cadence of rides, swims, rowing and paddling in `activity_records.cadence_rpm` and `activity_laps.avg_cadence_rpm`; pool lengths in `activity_lengths`.
- Views `training_log` (every sport, no personal columns) and `bikes`.
- `coach db reparse-fit [--sport S] [--since D] [--limit N]` re-reads stored FIT files into records, laps and lengths without contacting Garmin.
- `coach analysis activity` reports rides (km/h, power, NP, IF), walks and hikes (vertical speed) and swims (lengths, pace per 100 m) in their own units; plots follow the sport.

#### Garmin feeds

- 62 further Garmin feeds (training readiness and status, VO2max, body battery, stress, SpO2, zones, splits, weather, scheduled workouts, ...) stored raw in `garmin_payloads` (migration 0007), identity fields removed.
- A sync pass ends with the feeds that are due, at most `COACH_SYNC_FEEDS_PER_PASS` requests.
- `coach sync backfill` also imports the feeds' history in 28-day chunks (`--no-feeds` skips it; `--activity-feeds` adds the per-activity feeds).
- `coach sync feeds` lists every feed with its state, `coach sync feed NAME [--day D | --activity ID]` prints a stored payload, `coach sync forget FEED...` deletes one.
- The sync caches the segment efforts of new FIT files (when the analysis extra is installed).

#### Evaluation catalog

- `coach analysis catalog [--group G] [--sport S] [--search WORDS]` lists the tested evaluations and helpers (63 entries) with the question each answers; it needs neither pandas nor a database.
- Session group: `laps`, `timeline`, `stretch`, `drift`, `zones`, `effort` (Garmin load, TRIMP, hrTSS, NP/IF/TSS), `compare`, `similar`; `intervals --top-lap/--top-point` for hill reps.
- Recovery group: `hrv`, `rhr`, `sleep`, `readiness` and `illness-watch` against the athlete's own baseline; `wellness --since/--until`.
- Load group: `load` (7- and 28-day windows, acute:chronic ratio, monotony, strain), `months`, `distribution`, `consistency`, `adherence`, `quality`, `taper`; `weeks --sport`.
- Fitness group: `bests`, `records`, `predict`, `efficiency`, `heat`, `terrain`, `fitness`, `thresholds-estimate`, `race-review`.
- One rule for hard sessions (plan, races, Garmin's intensity signals), shared by recovery, load and quality (docs/analysis.md, "Hard sessions").
- `coach analysis list --sport --min-km --max-km --min-gain-per-km --max-gain-per-km --sort`.
- Methods, constants and sources in docs/analysis/session.md, recovery.md, load.md and fitness.md.

#### Athlete thresholds and schema

- `athlete_thresholds` (migration 0008) and `coach athlete thresholds show|set|history|delete`: dated max and resting HR, LTHR, threshold pace, FTP and CSS per sport.
- Heart-rate, power and pace zones from the thresholds in force; a stored LTHR or HR reserve is preferred to an observed max HR.
- `coach schema [TABLE]` lists the readable tables and views, or one table's columns.

#### Cycle tracking (opt-in)

- With `COACH_CYCLE_TRACKING=true`: Garmin's `menstrual` and `pregnancy_summary` feeds, and `cycle_log` (migration 0009) with `coach athlete cycle log|show|delete`.
- `coach analysis cycle`: cycle day and phase, cycle lengths against FIGO limits, the athlete's own pattern by phase from 3 cycles, flags worth raising with a doctor.
- `hrv`, `rhr`, `readiness` and `illness-watch` take the athlete's usual phase shift into account once that pattern exists.
- `playbooks/cycle.md` for the coach.

#### Lifestyle log (opt-in)

- With `COACH_LIFESTYLE_TRACKING=true`: Garmin's `lifestyle_logging`, `nutrition_food_log`, `hydration` and `glucose` feeds.
- `lifestyle_log` (migration 0010) and `coach athlete log add|show|delete` for what the athlete reports about an evening (alcohol, late meal, late caffeine, stress, travel, ...).
- `coach analysis lifestyle`: the nights after each kind of evening against the other nights, as an association in the athlete's own data.

#### Night context

- `coach analysis night` and `readiness` carry `context`: the previous day's training and its strain, bedtime, evening stress, travel and illness signals (plus the cycle phase and logged evening when tracked), and whether training explains the night.
- The morning briefing reads that context when a night is below normal.

#### Fixes from the live deployment

- `coach chat search "<words>"` finds earlier messages in the chat log (read-only).
- `coach workspace check` shows the memory files' sizes against the 10 KB budget and the kept scripts' problems.
- Today's resting heart rate is marked provisional in `night`, `wellness` and the numbers-only briefing.
- `coach analysis sensor` flags heart-rate surges at a constant effort and a sensor that starts low and catches up.
- `coach sql` gives a hint when `round()` fails on floating point, and `--help` describes the JSON shape.
- Coaching lessons from real use in the playbooks (maximal efforts, early-night HRV, carbohydrate, race predictions).

#### Settings

- `COACH_ATHLETE_SEX` (`m` or `f`): the default of `coach analysis effort --sex`.
- `COACH_CYCLE_TRACKING` and `COACH_LIFESTYLE_TRACKING`, both off by default.
- `COACH_SYNC_FEEDS` (default `all`), `COACH_SYNC_FEEDS_EXCLUDE`, `COACH_SYNC_FEEDS_PER_PASS` (default 10).

### Changed

- **Breaking:** `is_run` is `sport = 'run'`, so `obstacle_run`, `wheelchair_push_run` and types 0.1.1 did not know but Garmin files under running now count as runs (`runs` view, `new_activity` events).
- **Breaking:** FIT cadence of swims, rowing and paddling goes to `cadence_rpm` as strokes per minute; `cadence_spm` stays empty for them (0.1.1 stored the stroke rate doubled as steps). Applies to new files and to files re-read with `coach db reparse-fit`.
- **Breaking:** `coach sql` suffixes a repeated column name (`id`, `id_2`); 0.1.1 let the second value overwrite the first.
- **Breaking:** `coach analysis activity` on a ride, walk, hike or swim prints that sport's units, and `--split-m` defaults by sport (1 km; rides 5 km, rowing 500 m); a run's output is unchanged.
- `coach analysis activity` leaves Pa:HR decoupling out for walks and hikes, and `--plot` on a swim says why there is no plot.
- `coach analysis sensor` leaves surge samples out of `avg_hr_clean` and `max_hr_clean`, so a verdict can change from 0.1.1.
- Each sync pass makes up to 10 more Garmin requests (about 140 a day with all feeds), and a backfill about 238 more per year of history; `COACH_SYNC_FEEDS_PER_PASS=0` and `--no-feeds` switch them off.
- With the default `COACH_SYNC_FEEDS=all`, the sync also stores health feeds such as weight, blood pressure, SpO2 and health snapshots, which the agent can read; `COACH_SYNC_FEEDS_EXCLUDE` leaves them out.
- The brief and playbooks use the new evaluations (morning: `readiness`, `hrv`, `rhr`, `illness-watch`; week plan: `load`, `quality`, `adherence`; race prep: `predict`, `bests`, `race-review`).
- `COACH_SYNC_GEAR_REFRESH_H` set in `.env` now reaches the sync container (compose.yml did not pass it).
- Pace labels of plots round to the second before splitting minutes (0.1.1 could print `4:60`).

### Upgrade notes

- `coach db migrate` applies 0006-0010 (0004-0010 from 0.1.0); in Docker, `docker compose up -d` runs it (docs/deploy.md, "Upgrading"). 0006 sets `sport` for every stored activity.
- Then re-read stored FIT files for rpm cadence and pool lengths: `coach db reparse-fit --sport ride,swim` (add `row,paddle` if the athlete has them), in Docker `docker compose run --rm sync coach db reparse-fit --sport ride,swim`. It never contacts Garmin.
- New optional settings: `COACH_ATHLETE_SEX`, `COACH_CYCLE_TRACKING`, `COACH_LIFESTYLE_TRACKING`, `COACH_SYNC_FEEDS`, `COACH_SYNC_FEEDS_EXCLUDE`, `COACH_SYNC_FEEDS_PER_PASS`, and `COACH_SYNC_GEAR_REFRESH_H` now in compose.yml; compare `.env.example` and `compose.yml` with your copies.
- Privacy: cycle, pregnancy, intake and glucose data are neither fetched nor stored until `COACH_CYCLE_TRACKING` or `COACH_LIFESTYLE_TRACKING` is `true`; other health feeds are on with `COACH_SYNC_FEEDS=all` (docs/deploy.md, "Privacy"; docs/sync.md, "Privacy").
- `contract.toml` changes are additive: new optional settings, tables `garmin_payloads`, `athlete_thresholds`, `cycle_log`, `lifestyle_log`, `activity_lengths`, views `training_log` and `bikes`; `schema_version` stays 1 and the hosts are unchanged.
- The bridge updates the workspace's `AGENTS.md` and `playbooks/` (now with `cycle.md`) on its next start; `memory/` and `scripts/` are left alone.

### Known limits

- The coach persona and playbooks still speak to a runner; other sports get data and evaluations but no sport-specific coaching guidance.
- Garmin's payload shapes for cycle and lifestyle data are partly unverified: no active pregnancy and no alcohol entry was seen in a real payload (docs/analysis/recovery.md, `cycle` and `lifestyle`, "seen in real payloads").
- Every Garmin feed was verified offline only, against the pinned `garminconnect` 0.3.20 (docs/sync.md).
- The Codex and Cursor runners are still unverified against the real CLIs (docs/runners.md).

## [0.1.1] - 2026-12-10

### Added

- Garmin gear: `gear` and `activity_gear` tables, the `shoes` view (migration 0004); the sync refreshes gear and links it to activities.
- The `wellness` view without raw payloads (migration 0005).
- `coach sync once --budget-s N`: no item starts once less than a reserve is left; garminconnect's retries are off under a budget.
- Two-step login for hosts without a terminal: `coach sync login --code -` reads the code from stdin.
- `coach sync backfill --json` writes progress as NDJSON; `contract.toml` lists exit codes per command.

### Fixed

- `coach sync once` also refuses to run while a backfill holds its lock (exit 5, busy).
- A backfill stopped by SIGTERM before it finished exits 3, not 0; a finished backfill makes the next pass link gear to the imported activities.
- An unexpected error while reading gear is a warning of the pass, not a failed pass.

## [0.1.0] - 2026-12-08

First release on PyPI.

### Added

- Garmin sync into Postgres: activities with per-second FIT records and laps, sleep, HRV, daily stats, personal records; `coach sync once|poll|backfill|login|request|status`.
- `coach db migrate|status` with migrations 0001-0003, shipped in the wheel with `contract.toml`, the runtime contract for hosting the sync.
- The bridge (Telegram transport, Claude Code runner, adapters for Codex and Cursor), the coach workspace template, `coach analysis`, `coach plan`, `coach races`, `coach route`, `coach weather`, `coach backup` and the `coach web` dashboard.
- Optional extras `analysis`, `bridge`, `web`, `backup`, `tools` and `all`; the core install covers `coach db` and `coach sync`.

[Unreleased]: https://github.com/andretheile/thresy/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/andretheile/thresy/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/andretheile/thresy/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/andretheile/thresy/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/andretheile/thresy/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/andretheile/thresy/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/andretheile/thresy/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/andretheile/thresy/releases/tag/v0.1.0

# Garmin sync

`thresy.garmin` talks to Garmin Connect; `thresy.sync` writes what it gets into Postgres and raises events. No LLM is involved. The service is `coach sync poll`, running as the `sync` Compose service, the only one with Garmin credentials and the Garmin token volume.

What it fixes compared with the old once-a-day bot:

- **The right night.** Garmin keys sleep by the date you woke up. The sync fetches today's local date (`COACH_TZ`) as "last night", and raises `sleep_arrived` only for that date.
- **No stale mornings.** The poller keeps looking, and looks more often in the morning until last night's sleep has really arrived (not Garmin's empty placeholder).
- **Runs noticed right away.** A new activity is picked up on the next pass (every 20 minutes, or immediately on request) and raises `new_activity` once its FIT file is stored.

## Commands

| Command | What it does |
|---|---|
| `coach sync poll` | The service: passes on a schedule, answers sync requests, stops cleanly on SIGTERM. |
| `coach sync once [--json]` | One pass now. Refused while the poller runs; use `request` then. |
| `coach sync request [--wait SECONDS] [--json]` | Ask the poller for a pass now and print what came in. Works with the agent's database role. |
| `coach sync login [--code CODE] [--restart] [--json]` | Log in to Garmin and save the session (see [Logging in](#logging-in)). |
| `coach sync backfill --since DATE [--until DATE] [--wellness/--no-wellness] [--fit/--no-fit] [--feeds/--no-feeds] [--activity-feeds] [--restart] [--json]` | Import history, slowly and resumably, without events. |
| `coach sync status [--json]` | Last success, last error, login and token state, pending requests, whether last night has arrived. |
| `coach sync feeds [--json]` | Every [Garmin feed](#garmin-feeds): scope, enabled, stored rows, last fetch and change, last error, unavailable until. Database only; works with the agent's role. |
| `coach sync feed NAME [--day DATE \| --activity ID] [--json]` | A stored feed payload, the latest by default. Database only, never Garmin; works with the agent's role. |
| `coach sync forget FEED... [--json]` | Delete every stored payload of the named feeds, their history included, and print how many went. Asks no questions; needs the read/write role, not the agent's (see [Privacy](#privacy)). |
| `coach sync scrub [--dry-run] [--json]` | Apply today's identity rules (see [Privacy](#privacy)) to the payloads already stored, keep `fetched_at` and `changed_at`, delete a payload that would be left empty, and print how many changed. Idempotent; run it once after upgrading from 0.2.0. `--dry-run` only counts and works with the agent's role; the change needs the read/write role. |

Exit codes: 0 success, 1 failure (`feed`: nothing stored; `forget`, `scrub`: a role that may not change payloads), 2 invalid arguments (`feed`, `forget`: an unknown feed; `feed`: both `--day` and `--activity`) or a settings error (`COACH_SYNC_FEEDS` names an opt-in feed whose setting is off), 3 not finished yet (a login waiting for its verification code, or `request --wait` timing out while the request is still pending).

On a database that has not been migrated (a missing table or column), the commands that use it stop with one line instead of a traceback: ``error: database is not migrated (relation "agent_requests" does not exist); run `coach db migrate` ``.

## One pass

1. **Activities.** List the activities of the last `COACH_SYNC_LOOKBACK_DAYS` local days and upsert each (`source = 'garmin'`). For every listed activity that has neither records nor a stored file, download the original, extract the FIT file, save it as `fit/<YYYY>/<activity_id>.fit` under `COACH_DATA_DIR` (`YYYY` = year of the local start) and store records and laps. A download that fails is retried on later passes, at most `COACH_SYNC_FIT_MAX_ATTEMPTS` times; an activity without a file (HTTP 404, e.g. manual entries) or with an unusable file is not retried. A FIT file that cannot be parsed is kept (`fit_path` set, `has_records` false) so it can be parsed again later.
2. **Wellness.** Today's local date: sleep, HRV and daily stats on every pass. Yesterday and up to `COACH_SYNC_RECHECK_DAYS` older days: only what is still incomplete, namely sleep not synced, no HRV, or a step count fetched before the day was over (a day's count is final once fetched `COACH_SYNC_STEPS_FINAL_AFTER_H` hours after it ended). Days older than yesterday are rechecked at most every `COACH_SYNC_RECHECK_INTERVAL_S`. The 15-minute step intervals are fetched only when the daily stats have no step count. Empty answers (Garmin's HTTP 204) are treated as "no data" and never overwrite stored values; the store keeps step counts from decreasing.
   An activity whose records were stored is matched against the stored segments right away and its efforts are written to `segment_efforts`, as `coach analysis segments history` would cache them (needs the `analysis` extra; without it this is skipped quietly; an error is a warning, never a failed pass).
3. **Personal records** every `COACH_SYNC_PR_REFRESH_H` hours and after every new run.
4. **Gear** every `COACH_SYNC_GEAR_REFRESH_H` hours and after every new activity.
5. **Garmin feeds** that are due, at most `COACH_SYNC_FEEDS_PER_PASS` requests (see [Garmin feeds](#garmin-feeds)).

A pass needs about 6 to 10 requests, plus up to 10 for the feeds. Garmin errors other than "not found" end the pass (the feeds have their own rules); everything stored until then stays stored, and the next pass carries on.

## Events

| kind | dedupe key | when |
|---|---|---|
| `sleep_arrived` | `sleep:<wake_date>` | Real sleep (`sleepTimeSeconds > 0`) for **today's** wake date is stored for the first time. Raised in the same transaction as the sleep row, so it can be neither lost nor doubled. Never for yesterday or older nights, never from a backfill. |
| `new_activity` | `activity:<id>` | An activity first inserted by a pass (not by the importer or a backfill), raised once its FIT file is stored or given up, and only if it started at most `COACH_SYNC_NEW_ACTIVITY_MAX_AGE_H` hours ago. A first sync of a long history therefore raises events only for the last two days. Payload `{activity_id, type, is_run}`. |
| `garmin_auth_required` | `garmin_auth:<UTC date>` | Logging in needs a human: no session and no credentials, a password login failed (and further automatic attempts are paused), or Garmin sent a verification code. Payload `{reason}`: a sentence for the athlete, including the command to run. At most one per UTC day. |
| `sync_failed` | `sync_failed:<UTC date>:<UTC hour>` | `COACH_SYNC_FAIL_EVENT_AFTER` passes in a row failed for reasons other than login (network, Garmin errors, rate limits, bugs). At most one per hour. Payload `{error}`. |

## The poller

- One pass every `COACH_SYNC_INTERVAL_S` (default 20 minutes), randomly shifted by up to `COACH_SYNC_JITTER_S`.
- Between `COACH_SYNC_MORNING_START` and `COACH_SYNC_MORNING_END` (local time) every `COACH_SYNC_MORNING_INTERVAL_S` (default 5 minutes) while today's sleep has not arrived. Not while the login is broken.
- After HTTP 429 the next request waits `COACH_SYNC_RATE_LIMIT_BACKOFF_S`, doubling with every further 429 up to `COACH_SYNC_RATE_LIMIT_BACKOFF_MAX_S`. A good pass resets it. Requests during the back-off are answered with an error at once, without calling Garmin.
- Every `COACH_SYNC_REQUEST_CHECK_S` it looks for `sync_now` requests and serves all pending ones with one pass.
- Only one poller works per database: it holds a Postgres advisory lock. A second one waits in standby and takes over when the first stops. `coach sync once` uses the same lock.
- SIGTERM or SIGINT: the current step (one activity, one day of wellness) finishes, the pass stops, a request it was serving is answered as interrupted, and the process exits 0.
- A failing pass never ends the loop. A lost database connection is retried every 30 seconds. Requests left `running` by a poller that died are marked failed when the next one starts.

## Sync requests

The agent cannot reach Garmin. When the athlete says "it's synced now, look again", the agent runs:

```sh
coach sync request --wait 120
# sync done: 1 new activity (…); sleep of 2030-01-02 synced
```

This inserts an `agent_requests` row (`kind = 'sync_now'`) with the agent's own database role and polls it. The poller answers with `status = 'done'` and `result = {new_activities: [ids], sleep_synced: bool, wake_date}`, or `status = 'failed'` and `error`. `new_activities` lists the activities inserted by that pass; `sleep_synced` says whether the night of `wake_date` (today's local date) is in the database now. The bridge can use the same table for a `/sync` chat command (`thresy.sync.agent_requests.create_request` and `wait_for_request`).

## Logging in

The session tokens live in `COACH_GARMIN_TOKEN_DIR` (the `garmin-auth` volume): `garmin_tokens.json`, written by `garminconnect` itself (mode 0600 in a 0700 directory; the library rewrites it when it refreshes the access token). Email and password (`COACH_GARMIN_EMAIL`, `COACH_GARMIN_PASSWORD`) are needed only when there is no usable token; once a token exists they can be removed from `.env`.

Rules, because Garmin locks accounts and rate-limits after repeated password logins:

- The token is always tried first. A network error, a server error or a rate limit during the token login never leads to a password login.
- A password login runs only when the token is missing or rejected and credentials are configured. Before each attempt, automatic password logins are paused for `COACH_SYNC_LOGIN_RETRY_H` hours (default 24); only a success lifts the pause. So one failure means: wait for a human or the long back-off. `coach sync login` by a human is always allowed.

### First set-up on a terminal

```sh
docker compose run --rm sync coach sync login    # or locally: uv run coach sync login
```

On a terminal you are asked for email and password if they are not configured, and for the verification code if Garmin sends one. The session is saved to the token directory.

### On a server without a terminal (two steps)

If the poller (or `docker compose exec -T sync coach sync login`) starts a password login and Garmin asks for a code, the waiting login is saved privately in the token directory (`mfa_pending.json`, mode 0600; it holds the SSO session cookies, so it is as sensitive as a password and never goes into the database). The athlete gets `garmin_auth_required` with the instructions, and finishes with:

```sh
docker compose exec sync coach sync login --code 123456
```

A wrong code leaves the waiting login in place; try again with the right one. `--restart` discards the waiting login and starts a new one. A waiting login is offered for one hour; after that, start a new one.

## Backfill

```sh
coach sync backfill --since 2024-01-01            # activities, FIT files, wellness
coach sync backfill --since 2024-01-01 --no-fit   # summaries and wellness only
```

- Activities are listed in four-week chunks; files are downloaded for activities that have no records or file yet. Wellness is fetched day by day; days that are already complete are skipped without a request.
- Before every request it pauses `COACH_SYNC_BACKFILL_PAUSE_S` (default 2 s). On HTTP 429 it waits with exponential back-off and retries; after five rate limits in a row it stops.
- Progress is saved after every chunk and day. Running the same command again continues where it stopped; `--restart` starts over. Everything is idempotent.
- It raises no events, and it never touches today: `--until` is at most yesterday, so the poller still raises `sleep_arrived` and `new_activity` for today.
- It can run while the poller runs (it has its own lock), but both share Garmin's rate limit.
- After activities and wellness it imports the history of the [Garmin feeds](#garmin-feeds) that have a range method (`--no-feeds` skips this). `--activity-feeds` also fetches the activity feeds of the range's activities; it is off by default because it costs up to 7 requests per activity, and the summary says how many requests it would have taken.

## Garmin feeds

Garmin offers far more than activities, sleep, HRV and daily stats: training readiness and status, load balance, VO2max, body battery, stress, scheduled workouts, zones, thresholds, splits, weather and more. `thresy.garmin.feeds` registers each such feed of the pinned `garminconnect` 0.3.20: its library method, its scope, how its arguments are built, how often it is fetched again, which activities it applies to, and the range method a backfill uses for its history.

### Raw first, typed later

Every payload is stored as Garmin sent it in `garmin_payloads` (`jsonb`), except for the identity fields removed before storing. Nothing in the sync reads a payload's inner structure, so a changed shape cannot break a pass. Typed views over the feeds whose real payloads have been looked at (training readiness and status, race predictions, VO2max, endurance and hill score, thresholds, activity weather, weigh-ins) are described in [garmin-views.md](garmin-views.md); whoever reads `raw` directly must expect shapes to differ between feeds, accounts and devices, and keys to be missing.

| Scope | Key | Fetched |
|---|---|---|
| day | ISO date (`day` set) | Today's payload when it was never fetched or `refresh_h` has passed since; yesterday's once more when the day is final (`COACH_SYNC_STEPS_FINAL_AFTER_H` after it ended), because the watch may upload late. |
| activity | activity id (`activity_id` set) | Once, for every activity a pass inserts for the first time (queued in `sync_state`, so a pass that runs out of requests or time leaves them for the next). A failed request is tried again on later passes, at most 3 times; not found and 400 are final for that activity. Feeds limited to sport families (`activities.sport`) or needing a column (power zones need a power value) apply only to matching activities. |
| profile | `current` | When never fetched or `refresh_h` has passed. |
| history | `<start>/<end>` (`day` = start), under `<feed>_history` | Only by `coach sync backfill`, in chunks of 28 days. A range payload is shaped differently from a day payload, hence its own name. `coach sync feed NAME --day D` falls back to the chunk that holds `D`. |

`fetched_at` is the last successful fetch, `changed_at` the last time `raw` differed.

### Priority and cost

The feeds step is the last of a pass and has the lowest priority. Activity feeds go first (newest activity first), then everything else, the longest overdue first, ties in registry order (training readiness, training status, max metrics, body battery, ... before profile feeds). At most `COACH_SYNC_FEEDS_PER_PASS` (10) requests per pass, and the stop check (`--budget-s`, SIGTERM) runs before each. Running out of budget among the feeds does not make the pass one that stopped early: the due feeds simply wait for the next pass.

With all feeds on (the opt-in feeds included): about 106 requests a day for the 32 day feeds, 27 for the 21 profile feeds, and up to 7 per new activity (a run with heart rate and power): about 140 a day with one activity, next to a few hundred for the passes themselves at the default intervals. A backfill adds about 238 requests per year of history (17 feeds with a range method, 14 chunks each), about 10 minutes per year at the default 2 s pause. A first pass after installing fetches 10 feeds; everything due is fetched within about 9 passes.

### Errors

| Error | Effect |
|---|---|
| Rate limit (429/427), rejected session (401) | Ends the pass, as everywhere (the pass then counts as failed). |
| Network error or Garmin server error (5xx, after the library's retries) | Ends the feeds for this pass; the next pass tries again. |
| HTTP 403 (a premium feature, or no device that records it) | The feed is unavailable for 7 days. |
| Not found (404), another 4xx, or an error of the library method (a refused argument, an answer it cannot parse) | The feed is unavailable for a day, doubling while it repeats, up to 7 days; a success resets it. For an activity feed this affects only that activity: not found and 400 are final, other errors are tried 3 times. |
| Empty answer (`None`, `{}`, `[]`, HTTP 204) | Counts as fetched; nothing is stored and nothing stored is overwritten. |
| Payload larger than 2 MB (as JSON) | Not stored; one warning per feed. |

`coach sync feeds` shows each feed's last error and how long it is unavailable. In the backfill, a feed that is unavailable, refused (403) or whose method fails is skipped for the rest of the run, a missing chunk or a network error is a warning, and three network errors in a row stop the run (resumable).

### The feeds

Day feeds (key: date):

| Feed | Method | Refresh | Yesterday once more | History method |
|---|---|---|---|---|
| `training_readiness` | `get_training_readiness` | 3 h | yes | `get_training_readiness_range` |
| `training_status` | `get_training_status` | 6 h | yes | `get_weekly_training_status` |
| `max_metrics` | `get_max_metrics` | 12 h | yes | `get_max_metrics_range` |
| `body_battery` | `get_body_battery` | 6 h | yes | `get_body_battery` |
| `body_battery_events` | `get_body_battery_events` | 6 h | yes | |
| `stress` | `get_stress_data` | 6 h | yes | |
| `respiration` | `get_respiration_data` | 12 h | yes | |
| `spo2` | `get_spo2_data` | 12 h | yes | |
| `heart_rates` | `get_heart_rates` | 12 h | yes | |
| `intensity_minutes` | `get_intensity_minutes_data` | 12 h | yes | |
| `floors` | `get_floors` | 24 h | yes | |
| `hydration` (opt-in) | `get_hydration_data` | 6 h | yes | |
| `weigh_ins` | `get_daily_weigh_ins` | 6 h | yes | `get_weigh_ins` |
| `blood_pressure` | `get_blood_pressure` | 12 h | yes | `get_blood_pressure` |
| `race_predictions` | `get_race_predictions` | 24 h | yes | `get_race_predictions` |
| `fitness_age` | `get_fitnessage_data` | 24 h | yes | `get_fitness_age_daily` |
| `heat_altitude_acclimation` | `get_heat_altitude_acclimation` | 24 h | yes | `get_heat_altitude_acclimation_range` |
| `training_load_balance` | `get_training_four_week_load_balance` | 12 h | yes | |
| `endurance_score` | `get_endurance_score` | 24 h | yes | `get_endurance_score` |
| `hill_score` | `get_hill_score` | 24 h | yes | `get_hill_score` |
| `cycling_ability` | `get_cycling_ability` | 24 h | yes | `get_cycling_ability_range` |
| `running_economy` | `get_running_economy` | 24 h | yes | `get_running_economy_range` |
| `critical_swim_speed` | `get_critical_swim_speed` | 24 h | yes | `get_critical_swim_speed_range` |
| `naps` | `get_naps` | 12 h | yes | |
| `all_day_events` | `get_all_day_events` | 12 h | yes | |
| `lifestyle_logging` (opt-in) | `get_lifestyle_logging_data` | 6 h | yes | |
| `menstrual` (opt-in) | `get_menstrual_data_for_date` | 24 h | yes | `get_menstrual_calendar_data` |
| `nutrition_food_log` (opt-in) | `get_nutrition_daily_food_log` | 6 h | yes | |
| `health_snapshots` | `get_health_snapshots` | 12 h | yes | `get_health_snapshots_range` |
| `jetlag_status` | `get_jetlag_status` | 24 h | no | |
| `glucose` (opt-in) | `get_glucose_data` | 12 h | yes | `get_glucose_data_range` |
| `resting_hr` | `get_rhr_day` | 12 h | yes | |

Activity feeds (key: activity id):

| Feed | Method | Applies to |
|---|---|---|
| `activity` | `get_activity` | all (the detail record, with the athlete's own rating of effort and feel) |
| `typed_splits` | `get_activity_typed_splits` | all |
| `hr_time_in_zones` | `get_activity_hr_in_timezones` | activities with an average heart rate |
| `power_time_in_zones` | `get_activity_power_in_timezones` | activities with an average power |
| `weather` | `get_activity_weather` | all |
| `exercise_sets` | `get_activity_exercise_sets` | sports `strength` and `cardio`, and type `fitness_equipment` (family `other`) |
| `rounds` | `get_activity_rounds` | sport `cardio` (HIIT), and types `boxing`, `mixed_martial_arts` (family `other`) |
| `activity_personal_records` | `get_personal_records_for_activity` | all |
| `activity_segments` | `get_activity_segments` | all (Garmin Connect segments, not thresy's own) |

The filter reads the activity's stored sport family (`activities.sport`, see `thresy.sports`); `extra_types` adds Garmin types whose family is too broad to list.

Profile feeds (key: `current`): `scheduled_workouts` (`get_scheduled_workouts_by_period`, today − 7 to today + 60 days, every 4 h), and every 24 h `user_profile` (`get_user_profile`: weight, VO2max, lactate threshold, sleep times), `heart_rate_zones` (`get_heart_rate_zones_v2`), `power_zones`, `cycling_ftp`, `lactate_threshold` (two requests; the library combines them, and its first call per session also looks up the time zone), `active_training_plans`, `training_plans`, `upcoming_events`, `primary_event`, `goals` (active), `workouts` (the first 100), `courses`, `pace_bands`, `one_rep_max`, `strength_benchmarks`, `devices`, `primary_training_device`, `sensors`, `lifetime_totals`, `pregnancy_summary` (opt-in). Their methods are named like the feeds (`get_<feed>`).

### Left out

Deliberately not fetched: golf, badges, challenges, device alarms, device and profile settings (`get_userprofile_settings`, device settings), messages, solar and app information, privacy settings, usage indicators, reports and downloads, gear reference data, activity and workout type lists, and ECG (it lives on another host, `ghs.garmin.com`, which the contract does not list).

Not fetched because another feed already has the data: `get_morning_training_readiness` (filters `get_training_readiness`), `get_user_summary` (what `get_stats` returns for wellness), `get_all_day_stress` (the same endpoint as `get_stress_data`), `get_heart_rate_zones` (`_v2` replaces it), `get_daily_training_status` (part of the aggregated training status), `get_current_biometrics` and `get_personal_information` (in `user_profile`, `lactate_threshold`, `cycling_ftp`), and the daily step, stress and intensity range statistics (the wellness rows already hold the day's totals). `get_rhr_daily` reshapes Garmin's answer, so `get_rhr_day` is used.

### Privacy

The feeds hold health data: menstrual cycle, pregnancy, blood pressure, glucose, weight, food and water intake, lifestyle entries (alcohol, caffeine). `COACH_SYNC_FEEDS` and `COACH_SYNC_FEEDS_EXCLUDE` decide what is fetched (for instance `COACH_SYNC_FEEDS_EXCLUDE=glucose`); an unknown name stops the sync with an error rather than fetching everything.

**Opt-in feeds.** Some feeds are fetched only when the athlete has switched them on (`Feed.opt_in` names the setting):

| Setting (default off) | Feeds | Also |
|---|---|---|
| `COACH_CYCLE_TRACKING` | `menstrual`, `pregnancy_summary` | `userMenstrualCycleSettings` is removed from every payload (the `user_profile` feed carries it) while the setting is off |
| `COACH_LIFESTYLE_TRACKING` | `lifestyle_logging` (alcohol, caffeine and other entries), `nutrition_food_log`, `hydration`, `glucose` | |

While its setting is off, an opt-in feed is not part of `all`, the backfill skips its history, and naming it in `COACH_SYNC_FEEDS` is a settings error (exit code 2) rather than a way round the setting. `coach sync feeds` marks such a feed `opt-in: <setting>`. Whatever the settings, the `menstrual` payloads never keep the day log's sexual activity and sex drive (`sexualActivity`, `sexDrive`): nothing needs them.

Feeds already stored stay stored when they are switched off or excluded. `coach sync forget FEED...` deletes them (docs/deploy.md, "Privacy").

Before storing, every payload loses, recursively and case-insensitively: display, full, first, last, nick and user names (also of owners, creators and updaters), email addresses (also as values), phone numbers, addresses, locations (`location`, `locationName`, `...Location`), birth dates, profile image URLs, serial numbers, and anything that looks like a credential (`password`, `token`, `secret`, `cookie`, `apiKey`, `authorization`). Coordinates are not removed: weather and splits may hold positions along an activity, which `activities` and `activity_records` hold anyway. Tokens and credentials are never stored.

Account and device numbers go too (since 0.3.0): the account ids `userProfilePK`, `userProfileId`, `userProfileNumber`, `userId`, `userPk`, `userGuid`, `userUuid`, `ownerId`, `ownerProfilePk`, `ownerProfileId`, `creatorId`, `authorId`, `updaterId`, `customerId`, `profileId`, `profilePk` and `garminGuid` (`ACCOUNT_ID_KEYS` in `thresy.garmin.feeds`), and the device ids `deviceId` and `deviceIds`, also at the end of a longer key (`primaryDeviceId`). Some payloads key maps by device id (`latestTrainingStatusData`, `metricsTrainingLoadBalanceDTOMap`, a history's `reportData`, or any map whose numeric keys equal the `deviceId` of their entries): those keys become `device`, `device_2`, … with the primary training device first and the others by id, the same in every map of one payload. `primaryTrainingDevice` stays, so which entry is the main watch is still known. A key such as `activityId` is kept: activity ids are in `activities` anyway. Payloads stored by 0.2.0 still hold these numbers: `coach sync scrub` removes them in place (the typed views read both shapes, so it is not needed for them). The weather payload keeps its coordinates and station name, for the reason above; the views do not expose them.

### Storage

Not measured yet. A guess: 20-60 MB per year with all feeds on, most of it the per-day stress, heart-rate and body-battery series; history chunks are larger per row but few.

## Settings

From the core settings: `COACH_TZ` (the athlete's local date decides "today"), `COACH_DATA_DIR` (FIT files), `COACH_GARMIN_EMAIL`, `COACH_GARMIN_PASSWORD`, `COACH_GARMIN_TOKEN_DIR`, and the opt-in settings of the [feeds](#privacy) (`COACH_CYCLE_TRACKING`, `COACH_LIFESTYLE_TRACKING`, default off). The sync's own, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `COACH_SYNC_LOOKBACK_DAYS` | 7 | Activities listed on every pass. |
| `COACH_SYNC_NEW_ACTIVITY_MAX_AGE_H` | 48 | `new_activity` only for activities that started this recently. |
| `COACH_SYNC_INTERVAL_S` | 1200 | Time between passes. |
| `COACH_SYNC_JITTER_S` | 120 | Random shift of each interval, up to this. |
| `COACH_SYNC_MORNING_START` / `_END` | 05:00 / 11:00 | Local morning window. |
| `COACH_SYNC_MORNING_INTERVAL_S` | 300 | Interval in the morning window while today's sleep is missing. |
| `COACH_SYNC_REQUEST_CHECK_S` | 5 | How often the poller looks for sync requests. |
| `COACH_SYNC_RECHECK_DAYS` | 3 | Days before yesterday fetched again while incomplete. |
| `COACH_SYNC_RECHECK_INTERVAL_S` | 10800 | At most this often per such day. |
| `COACH_SYNC_STEPS_FINAL_AFTER_H` | 12 | A step count fetched this long after the day ended is final. |
| `COACH_SYNC_PR_REFRESH_H` | 24 | Personal records refresh interval (also after every new run). |
| `COACH_SYNC_FIT_MAX_ATTEMPTS` | 3 | Downloads of an original file before giving up. |
| `COACH_SYNC_LOGIN_RETRY_H` | 24 | Pause of automatic password logins after an attempt that did not succeed. |
| `COACH_SYNC_RATE_LIMIT_BACKOFF_S` / `_MAX_S` | 300 / 21600 | Back-off after HTTP 429. |
| `COACH_SYNC_FAIL_EVENT_AFTER` | 3 | Failed passes in a row before `sync_failed`. |
| `COACH_SYNC_BACKFILL_PAUSE_S` | 2 | Pause before each backfill request. |
| `COACH_SYNC_FEEDS` | `all` | Garmin feeds to fetch: `all` or a comma list of names (`coach sync feeds`). An unknown name is an error, and so is an opt-in feed whose setting is off. |
| `COACH_SYNC_FEEDS_EXCLUDE` | (none) | Comma list of feeds never to fetch, applied after `COACH_SYNC_FEEDS`. |
| `COACH_SYNC_FEEDS_PER_PASS` | 10 | Feed requests per pass at most; 0 switches the feeds off in passes. |

## State

`sync_state` keys: `sync_status` (last attempt, last success, last error and its kind, failures in a row, last result), `garmin_auth` (login status and reason, when automatic password logins may resume), `garmin_rate_limit`, `wellness_fetched` (when each recent day was last fetched), `activities_pending` (new activities whose event waits for the file), `fit_failures`, `personal_records_at`, `backfill` (progress, for feeds the last chunk per feed), `garmin_feeds` (per feed: when each recent key was fetched, last error, unavailable until; activities waiting for their feeds; the feeds the poller has enabled, which `coach sync feeds` shows). `coach sync status` reads them; it works with the agent's role, so the agent can answer "when did we last sync?".

## Code

| Module | Contents |
|---|---|
| `thresy.garmin.client` | `GarminClient` (the protocol), `ConnectClient` (over `garminconnect.Garmin`), error translation |
| `thresy.garmin.fake` | `FakeGarminClient`: canned payloads for tests and imports |
| `thresy.garmin.feeds` | The feed registry, identity removal, cost estimates (standard library only) |
| `thresy.garmin.auth` | Token store, token login, password login, verification-code flow |
| `thresy.sync.auth` | When logging in is allowed (`ClientProvider`), `coach sync login` |
| `thresy.sync.passes` | `run_pass`, `sync_once` |
| `thresy.sync.poller` | `Poller`, the advisory lock |
| `thresy.sync.agent_requests` | `sync_now` requests |
| `thresy.sync.backfill` | History import |
| `thresy.sync.fitfiles` | FIT extraction and the file layout |
| `thresy.sync.feeds` | Due feeds, the pass's feeds step, backfill helpers, `coach sync feeds`/`feed`/`forget` |
| `thresy.sync.segments` | Segment efforts of newly stored activities |

## What is verified, and what is not

Verified by tests: everything above against the fake client and the test database; the login, token-file and error-handling code of the installed `garminconnect` 0.3.20 with only its HTTP methods replaced (`Client.connectapi`, `download`, `login`, `resume_login`); real payloads from the old bot's export pushed through the pass and compared with the old store.

Run in one deployment: since the 0.2.0 deploy, the Garmin feeds have run against one account and one device. A backfill there stored a year of the day feeds and 90 days of the activity feeds, 546 payloads from 55 feeds, and the typed views of 0.3.0 were checked against those stored payloads ([garmin-views.md](garmin-views.md#what-is-not-verified) lists what still rests on few samples or on assumptions).

Never run against the real Garmin service (watch these on the first deployment):

- The password login and the verification-code flow (`Garmin.login(return_on_mfa=True)`, saving `client_state`, `Garmin.resume_login` in a second process). In particular, how long Garmin keeps a waiting login is unknown; one hour is a guess.
- Token refresh during a long-running poller, and that the library's rewritten token file keeps working after a container restart.
- The shape of `download_activity(..., ORIGINAL)` for every activity type (zip with one FIT file is assumed; bare FIT files are accepted too), and which activities answer 404.
- Real rate limits: how many requests per hour Garmin tolerates, and whether the 20-minute and 5-minute intervals are acceptable.
- HTTP 204 answers for days without HRV, and the step-interval endpoint's shape for days without a summary.
- The Garmin feeds on other accounts and devices: which feeds answer 403 there, and how their payloads differ from the ones seen. Not settled either: whether the 28-day range holds for every history method (it is assumed to be safe for all), and whether the refresh intervals are worth their requests. Verified offline for every feed: every registered method exists in `garminconnect` 0.3.20, accepts the arguments built for it, and makes exactly the registered number of requests, all to Connect API paths.

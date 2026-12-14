# Garmin's own numbers: typed views

The sync stores every Garmin feed raw in `garmin_payloads` ([sync.md](sync.md#garmin-feeds)).
Migration `0012_garmin_views.sql` adds typed views over the feeds that hold Garmin's own
estimates, so evaluations, dashboards and the coach read columns instead of JSON. They are
optional: a view is empty while its feed is not synced, and nothing else depends on them.

Every number here is Garmin's estimate from Garmin's own models (training readiness, training
status, race predictor, VO2max, endurance and hill score, lactate threshold, FTP). thresy shows
them beside its own evaluations, says whose they are, and never feeds them into its own fits.

| View | One row per | Feeds |
| --- | --- | --- |
| [`garmin_training_readiness`](#garmin_training_readiness) | calendar day | `training_readiness`, `training_readiness_history` |
| [`garmin_training_status`](#garmin_training_status) | calendar day | `training_status`, `training_status_history`, `training_load_balance` |
| [`garmin_race_predictions`](#garmin_race_predictions) | calendar day | `race_predictions`, `race_predictions_history` |
| [`garmin_vo2max`](#garmin_vo2max) | calendar day | `max_metrics`, `max_metrics_history`, `training_status` |
| [`garmin_scores`](#garmin_scores) | calendar day | `endurance_score`, `hill_score` and their `_history` |
| [`garmin_thresholds`](#garmin_thresholds) | date Garmin gives | `lactate_threshold`, `cycling_ftp` |
| [`garmin_weather`](#garmin_weather) | activity | `weather` |
| [`body_weight`](#body_weight) | calendar day | `weigh_ins`, `weigh_ins_history` |

The `coach_ro` and `coach_agent` roles read them (default privileges of migrations 0001 and
0002). `contract.toml` lists them, with every column in order, as additive views.

## Rules

- **Records by content.** A view finds its records anywhere in a payload: every JSON object
  with a `calendarDate` (`thresy_dated_records`) that has the keys of its kind (`score` for
  readiness, `trainingStatus` for the status, `monthlyLoadAerobicLow` for the load balance …).
  Maps keyed by device id are never read by their keys, so payloads stored by 0.2.0 (numeric
  device ids as keys) and payloads stored or scrubbed since 0.3.0 (`device`, `device_2`) give
  the same rows. The views need no `coach sync scrub` first.
- **Each day once.** The daily feed and its history chunks are merged. Of several records of a
  day the view takes the primary training device's (`primaryTrainingDevice`, for readiness
  `primaryActivityTracker`), then the newest payload (`fetched_at`), the daily feed before a
  history chunk fetched at the same time.
- **Robust types.** A value of an unexpected JSON type becomes NULL (`thresy_jnum`,
  `thresy_jtext`, `thresy_jbool`, `thresy_jdate`, `thresy_jlocal`, `thresy_jtime`), so a changed
  payload empties a column instead of breaking the view.
- **No identity.** No account or device ids, names or coordinates.

## `garmin_training_readiness`

Garmin's training readiness per day. Garmin computes it several times a day (after waking, after
an activity); the view prefers the **wake-up calculation** (`input_context` =
`AFTER_WAKEUP_RESET`), else the earliest calculation in the newest payload of the day.

`score` (0-100), `level` (Garmin's code, e.g. `MODERATE`), `feedback_short`, `feedback_long`,
`input_context`, `timestamp_local`, `sleep_score`, and per factor Garmin's percent and word:
`sleep_factor_pct`/`sleep_factor`, `sleep_history_factor_pct`/`sleep_history_factor`,
`recovery_factor_pct`/`recovery_factor` with `recovery_time_min` (recovery time left; Garmin's
`recoveryTime`, read as minutes) and `recovery_time_change`, `hrv_factor_pct`/`hrv_factor` with
`hrv_weekly_avg`, `acwr_factor_pct`/`acwr_factor` with `acute_load`,
`stress_history_factor_pct`/`stress_history_factor`; `valid_sleep`, `fetched_at`.

Used by [`readiness`](analysis/recovery.md#readiness) (`garmin_readiness`) and
[`garmin-status`](analysis/fitness.md#garmin-status).

## `garmin_training_status`

Garmin's training status, acute and chronic load and the 4-week load balance per day (a full
join of the two: a day may have only one of them).

- Status: `status_code` (Garmin's number), `status` (Garmin's phrase without its numeric suffix:
  `PRODUCTIVE_2` gives `PRODUCTIVE`), `status_feedback` (the whole phrase), `sport`,
  `since_date`, `training_paused`, `fitness_trend`, `fitness_trend_sport`.
- Load (`acuteTrainingLoadDTO`): `acwr` (acute:chronic workload ratio), `acwr_pct`,
  `acwr_status` (e.g. `OPTIMAL`), `acute_load`, `chronic_load`, and Garmin's range of the
  chronic load `chronic_load_min`, `chronic_load_max`.
- Load balance: `load_aerobic_low`, `load_aerobic_high`, `load_anaerobic`, each with Garmin's
  target `_min` and `_max`, and `load_balance_feedback` (e.g. `ANAEROBIC_SHORTAGE`).

## `garmin_race_predictions`

Garmin's race predictor per day, in seconds: `time_5k_s`, `time_10k_s`, `time_half_s`,
`time_marathon_s`; `fetched_at`. Used by [`predict`](analysis/fitness.md#predict)
(`garmin_prediction`, beside thresy's own and never in its fit) and `garmin-status`.

## `garmin_vo2max`

Garmin's daily VO2max: `run_vo2max` and `run_vo2max_precise` (max metrics' `generic` entry, one
decimal), `ride_vo2max` and `ride_vo2max_precise` (`cycling`), `fitness_age`. From `max_metrics`
and its history, and the training status's `mostRecentVO2Max` (max metrics first). The VO2max
stamped on each activity stays in `activities.vo2max`. Used by
[`fitness`](analysis/fitness.md#fitness) (`vo2max_precise`) and `garmin-status`.

## `garmin_scores`

`endurance_score` and `endurance_classification` (Garmin's class number); `hill_score`,
`hill_strength`, `hill_endurance` and `hill_classification`. A full join: a day may have only
one of the two.

## `garmin_thresholds`

Garmin's current lactate threshold and FTP, with the date Garmin gives for each: `lt_hr_bpm`, `lt_speed_mps`, `lt_speed_raw`,
`lt_hr_ride_bpm`, `run_ftp_w` (running power), `ride_ftp_w`, `ride_ftp_stale`. The profile
feeds hold only the current values (key `current`, replaced when Garmin's value changes), so
this is not a history: one row per date in them.

Garmin sends the threshold speed in units of 10 m/s (0.34 for 3.4 m/s, 4:54/km); a value below 1
is multiplied by 10, one of 1 or more is taken as m/s. `lt_speed_raw` keeps Garmin's number.
The thresholds thresy uses are in `athlete_thresholds` ([`thresholds-estimate`](analysis/fitness.md#thresholds-estimate));
this view only shows Garmin's.
Garmin's cycling FTP is shown beside thresy's estimate in [`power-curve`](analysis/sport.md#power-curve)
and `thresholds-estimate --sport ride` (`garmin_ftp`).

## `garmin_weather`

Garmin's activity weather, one row per activity (`activity_id`): the reading of a weather
station near the start at about the start time. `issued_at`, `temp`, `apparent_temp` and
`dew_point` as Garmin sent them with their unit `temp_unit`, the same in °C (`temp_c`,
`apparent_temp_c`, `dew_point_c`), `humidity_pct`, `wind_speed` and `wind_gust` (as sent),
`wind_direction_deg`, `wind_compass`, `weather` (Garmin's description); `fetched_at`.

**Unit.** The payloads seen were in Fahrenheit, but the unit is not in the payload. The
view tells it per reading from the relative humidity: computed again from temperature and dew
point read as °C and as °F (Magnus formula, Alduchov and Eskridge 1996), the reading whose
humidity fits clearly better (by more than 3 points) wins; above 60 it is °F. A reading that
does not tell (no dew point or humidity, both fit alike) takes the unit most readings show,
else °F. The wind's unit is not known and is left as sent.

The payload's station name and coordinates stay in `garmin_payloads.raw` and are not in the
view: the activity's track and start already hold the position (`activities`,
`activity_records`), so removing them from the raw payload would protect nothing, but a view
column would spread them to every reader.

Used by [`heat`](analysis/fitness.md#heat) and `efficiency --heat-adjust` when the watch
recorded no temperature, or with `--temp-source weather`.

## `body_weight`

Garmin's weigh-ins: per day the last weigh-in (`weight_kg`; grams are converted), its
`source_type` and `fetched_at`. Personal data.

The library function `thresy.analysis.garmin_views.body_weight(conn, day, max_days=30)` returns
the weigh-in nearest to `day` within 30 days before or after it as `{"date", "weight_kg",
"days_away"}` (negative before the day; of two equally far the earlier), or None: the weight for
W/kg on a day. The ride evaluations ([sport.md](analysis/sport.md)) use it when no `weight_kg` is
stored.

## Reading them from Python

`thresy.analysis.garmin_views` reads the views for the evaluations (standard library only):
`readiness`, `readiness_scores`, `status_on`, `status_series`, `predictions_on`,
`prediction_for` (5 km, 10 km, half and marathon within 0.5 %), `vo2max_on`, `by_month`,
`scores_on`, `thresholds`, `weather_temps` (air temperature per activity in °C, −50 to 60 °C)
and `body_weight`.

## Identity in the stored payloads

Since 0.3.0 the sync removes account and device ids from every payload before storing it and
replaces device-id map keys with `device`, `device_2`, … ([sync.md, Privacy](sync.md#privacy)).
`coach sync scrub [--dry-run]` applies the same rules to payloads stored earlier; it is
idempotent, keeps `fetched_at` and `changed_at`, and deletes a payload that holds nothing else
(e.g. a device list). The views do not need it, but the raw payloads keep the ids until it runs.

## What is not verified

The views were written against real payload shapes of each feed, but these points rest on few
samples or on assumptions:

- The weather unit (°F for the samples seen) and the wind speed's unit.
- The lactate threshold speed in units of 10 m/s.
- `recoveryTime` in minutes.
- The weigh-in entry (`calendarDate`, `weight` in grams, `date` or `timestampGMT`): the samples
  had no weigh-ins.
- The history shapes of the endurance and hill score (found by content either way).
- Garmin's numeric training status codes are kept as numbers; only the phrase is read as words.

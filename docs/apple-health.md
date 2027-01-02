# Apple Health

`coach import apple-health` takes in what an Apple Watch and an iPhone measure: steps, nights,
resting heart rate, workouts and more. It is for an athlete without a Garmin watch, and also works
beside one.

Apple Health has no server that Thresy could ask. The data stay on the iPhone until something there
sends them, so this is an import and not a sync: the app
[Health Auto Export](https://apps.apple.com/app/id1115567069) reads Apple Health and sends or saves
JSON, and the command stores it. The app is not part of Thresy and not affiliated with it. Exports
that run by themselves need its paid version.

## Getting the data in

```sh
coach db migrate                                   # once: the table apple_health_daily
coach import apple-health export.json              # files the app saved
coach import apple-health - --json < export.json   # or the body of a request, on stdin
```

A file holds one export, or a list of them. Nothing is stored unless every file can be read.

Thresy publishes no port, so it does not receive the app's requests itself. Either the app saves
files (to iCloud Drive, for instance) and you import those, or something you run receives the
requests and hands each body to the command on stdin. For a program that hosts Thresy,
`contract.toml` names the command (`import_apple_health`).

### Settings in the app

Create one automation for **Health Metrics** and one for **Workouts** (an automation sends one kind
of data):

| Setting | Value | Why |
|---|---|---|
| Export format, version | JSON, 2 | version 1 is read too |
| Date range | Default (yesterday and today) | a day sent too early is completed by the next one |
| Summarize Data | on | else steps counted by both watch and phone are added up twice |
| Time grouping | Day | hours and minutes work too, and are added up |
| Include routes | off | they are not stored |

For the history, send a longer date range once by hand ("Manual Export"). It raises no events, so
years of it do not wake the coach.

The iPhone must be unlocked for an app to read Apple Health, and iOS decides when an app may work in
the background: expect new data some time after the phone was last used, not at a fixed time.

### Other senders

Anything that sends the same shape works, such as an iPhone Shortcut. The least is:

```json
{"data": {"metrics": [{"name": "step_count", "units": "count", "data": [{"date": "2030-01-07", "qty": 8123}]}]}}
```

A `date` may have a time and an offset (`2030-01-07 08:00:00 +0100`). Without an offset it is taken in
`COACH_TZ`.

A shortcut makes lines more easily than nested JSON, so one text with a line for each sample is read too:

```json
{"samples": "steps|2030-01-07T00:00:00+01:00|2030-01-08T00:00:00+01:00|8123|count|\nsleep|..."}
```

A line is `type|start|end|value|unit|source`. The type is a name as above or `sleep`, whose value is the
stage as the iPhone shows it (`Core`, `REM`, `Deep`, `Awake`; English or German). A number may have a
decimal comma. Let the shortcut's **Find Health Samples** group by day for everything but sleep: Health
then counts a step once that both the phone and the watch have seen. Shortcuts has no action that reads
workouts, so they need the app.

## What is stored

| Apple Health | Where |
|---|---|
| steps, resting heart rate, active energy, flights climbed | `wellness_daily`, and so the views `wellness` and `daily_activity` |
| nights: time asleep, deep, core (as light), REM, awake, start and end | `wellness_daily`, under the day of waking up; single stages also in `sleep_levels` |
| workouts: type, start, duration, distance, climb, average and maximum heart rate, energy, cadence, steps | `activities` with `source = 'apple_health'`, and so `runs` and `training_log` |
| all daily numbers: the four above and walking and running distance, exercise minutes, stand hours, HRV, blood oxygen, respiratory rate, VO2max, weight, body fat | `apple_health_daily`, one row per calendar day |

Units are converted (miles, kilojoules, pounds, ...). A value with a unit the command does not know, or
one that cannot be true, is left out and counted in `unusable`.

**HRV is not Garmin's HRV.** Apple records SDNN from short readings at any time of the day; Garmin's
night average is rMSSD. They cannot be compared or put into one series, so Apple's is only in
`apple_health_daily.hrv_sdnn_ms`, and `coach analysis hrv` has nothing to say about an Apple Watch.

## Rules

- **Repeats are normal.** The same export again changes nothing. Totals of a day never decrease; other
  values are replaced by newer ones.
- **The longer version of a night stays.** An export that begins at midnight holds only the second half
  of its first night. A night the app sends for the first time like that stays short until a longer
  version comes: one export of the last week by hand, after setting up, avoids it.
- **Garmin first.** A night or daily summary from Garmin is never touched, and replaces Apple's when it
  arrives later (`steps` keeps the higher count). A workout that mostly overlaps a stored activity is left
  out, because Garmin Connect can write its activities into Apple Health too. In the other order both
  stay: a Garmin activity that arrives after Apple's version of it is stored beside it.
- **Events** are the sync's: `sleep_arrived` for the night to today, `new_activity` for a workout of the
  last 48 hours.
- **Activity ids** are 4,000,000,000,000,000 plus the start in Unix seconds, far from Garmin's.

## Privacy

Only what the table above names is read. Everything else in an export is ignored and not logged:
cycle, pregnancy and sexual activity, symptoms, medication, nutrition, blood glucose, blood pressure,
ECGs, the names of the devices, and the routes of workouts. In the app you can also choose which metrics
it sends at all. What is stored is health data and reaches the model provider when the coach reads it,
like Garmin's ([deploy.md](deploy.md#privacy)).

## Known limits

- Built from the app's documentation of its JSON and tested with invented exports; not yet run with a real
  iPhone. Not known from the documentation: whether workout names are translated on a phone in another
  language (German names are recognised as well, others are filed under the sport `other`).
- No per-second or per-minute records: evaluations that need them (splits, time in zones, segments) say
  that the activity has none, and training load is computed from the average heart rate.
- Garmin's own numbers (sleep score, stress, Body Battery, training load, readiness) do not exist in Apple
  Health and stay empty.
- Apple's weight is not used for W/kg: store it with `coach athlete thresholds set weight_kg`.

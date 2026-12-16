# Recovery evaluations

Sleep, HRV and resting heart rate: one night in detail, the trend over days and weeks, each
measure against the athlete's own baseline, readiness in components and an illness watch; and
how active and how stressful a day was. The commands live in
`thresy.analysis.commands.recovery`, the methods in `thresy.analysis.night`, `wellness`, `day`,
`hrv`, `rhr`, `sleep`, `readiness`, `illness`, `cycle` and `recovery_common`;
`coach analysis catalog --group recovery` lists them with the questions they answer.

Conventions shared by every command (selecting an activity, output, plots, times) and the
catalog of all evaluations: [docs/analysis.md](../analysis.md).

## What the wellness data hold

`wellness_daily` has one row per **wake date** (the night that ended that morning), written by
`thresy.store.upsert_wellness` from Garmin's sleep, HRV and daily-stats payloads: sleep time
(`sleep_s`, the sum of deep, light and REM), the stage totals, awake time, sleep score, sleep
start and end (UTC); Garmin's HRV night average (`hrv_night_avg`, rMSSD in ms), its 7-day
average, status and balanced range; the resting heart rate; steps, average stress and body
battery charged. The view `wellness` is the same without the raw payloads. `hrv_readings` holds
the 5-minute HRV readings of each night and `sleep_levels` the stages.

**The daily summary and its day.** The row of wake date D also holds Garmin's daily summary
(`raw_stats`, `get_stats`) of **calendar day D**: the sync fetches it for the same date as the
night, and `thresy.store` refuses a summary whose `calendarDate` is another day. It covers D from
local midnight to midnight (`wellnessStartTimeLocal`, `durationInMilliseconds`): the part of the
night to D after midnight and the day after it, not the evening before that night. "The day D" means
these stats of calendar day D everywhere: in `day`, in the night context (whose evening is the
day D − 1) and in the view `daily_activity` (migration 0014), which has them as columns, one row
per day (`day` = `wake_date`), without the raw payload:

| column | Garmin's key in the summary | |
| --- | --- | --- |
| `steps`, `step_goal` | `totalSteps` (the column `steps`: else the sum of the 15-minute intervals; it never decreases), `dailyStepGoal` | activities included |
| `active_min`, `highly_active_min`, `sedentary_min` | `activeSeconds`, `highlyActiveSeconds`, `sedentarySeconds` / 60 | disjoint: with `sleepingSeconds` they add up to the day |
| `moderate_intensity_min`, `vigorous_intensity_min`, `intensity_min` | `moderateIntensityMinutes`, `vigorousIntensityMinutes`; moderate + 2 × vigorous | how Garmin counts them towards the weekly goal (Sources) |
| `floors_up`, `active_kcal` | `floorsAscended` (metres climbed / 3.048, a fraction), `activeKilocalories` | |
| `stress_avg`, `stress_max` | `averageStressLevel`, `maxStressLevel` | Garmin's stress level, 0–100 |
| `stress_rest_min`, `stress_low_min`, `stress_medium_min`, `stress_high_min` | `restStressDuration`, `lowStressDuration`, `mediumStressDuration`, `highStressDuration` / 60 | seconds in the payload |
| `bb_at_wake`, `bb_high`, `bb_low`, `bb_charged`, `bb_drained` | `bodyBatteryAtWakeTime`, `bodyBatteryHighestValue`, `bodyBatteryLowestValue`, `bodyBatteryChargedValue`, `bodyBatteryDrainedValue` | Body Battery, 0–100; charged includes the sleep after midnight |

Garmin sends −1 or −2 for "no data" in its stress fields; every negative value is NULL in the
view, as are missing keys and values of another JSON type. The names and units were checked
against real summaries: the four activity buckets add up to the day's duration, the stress
durations (with the time in activity and without a reading) to `totalStressDuration`.

The raw payloads are stored with the row (`raw_sleep`, `raw_hrv`, `raw_stats`). Two values are
read from the sleep payload because no column holds them: the night's local offset
(`dailySleepDTO.sleepStartTimestampLocal` minus `sleepStartTimestampGMT`, for local times) and
the night's average breathing rate (`dailySleepDTO.averageRespirationValue`, breaths per minute,
used by `illness-watch`). A night whose payload lacks either has None there. Garmin's sleep
payload also carries its own sleep need, SpO2 and skin temperature; the recovery evaluations do
not use them (sleep is measured against the athlete's own median, below).

**Baselines.** Unless a section says otherwise, a day's baseline is the mean and sample SD of
the same measure on the **60 days before it** (the day itself left out), with at least 14
values; a z-score is (value − mean) / SD. Rolling means cover the day and the six before, with
at least three values (Plews et al. 2014 found three measurements a week enough to stand for a
7-day average). The constants are module-level names in `thresy.analysis.recovery_common`
(`BASELINE_DAYS`, `MIN_BASELINE_VALUES`, `ROLLING_DAYS`, `MIN_ROLLING_VALUES`) and are repeated
under `constants` in the JSON.

**Hard days and races** (used by `hrv` and `readiness`; `thresy.analysis.hard.hard_days`). A
hard day is a day that strained the body, from the classification every group shares
([Hard sessions](../analysis.md#hard-sessions)): a race, a session typed hard or long (by the
plan, or unplanned by Garmin's intensity signals or a load at the top of the athlete's own,
`hard_load_threshold` in JSON), or an activity with such a Garmin signal whatever the plan
said, so a planned easy run that was run hard counts. Each hard day has its `type` (`hard`,
or `long` when only its length or load counted), its `reasons` (`race`, `plan:<kind>`,
`zones_4_5`, `anaerobic_te`, `garmin_label`, `load_top_decile`), the race name, the planned
kinds, the ids of its activities and the day's largest training load, which the text shows.
A session the athlete logged without a watch (`coach manual`) strains the body when rated RPE 7
or more (reason `rpe`; `manual_ids` and the highest `rpe` of the day, shown as "logged RPE n").

## `night`

```sh
coach analysis night                    # last night: wake date = today
coach analysis night --date 2030-05-02 --plot
```

Nights are keyed by **wake date**: `--date 2030-05-02` is the night that ended on the morning
of 2 May. When that night has not been synced yet the command says so and names the latest
synced night instead of silently showing an older one.

Stages come from `sleep_levels` with Garmin's activityLevel mapped as 0 = deep, 1 = light,
2 = REM, 3 = awake (the old bot treated 2 as awake, which is wrong). Each HRV reading (about
every 5 minutes) gets the stage it falls into. Reported: sleep window, duration, score and
stage totals; Garmin's night average, 7-day average, status and balanced range; resting heart
rate; and from the readings: the average over all readings, the average **while asleep**
(readings in awake periods left out), the average over the **first 3 hours** after sleep start
(awake readings left out), minimum and maximum with their times, the average per stage, and
the awake periods (consecutive awake levels merged) with start, end and duration. Local times
use the offset Garmin reports for the night, falling back to `COACH_TZ`. The resting heart rate
is followed by "(provisional …)" and `resting_hr_provisional: true` in JSON while Garmin can
still change it (below).

`context` (JSON, always; null when the night is not synced) is the [night
context](#night-context); the text shows it only when the night is below normal.

## `wellness`

```sh
coach analysis wellness --days 28 --plot
coach analysis wellness --since 2030-04-01 --until 2030-04-30
```

`--since`/`--until` give a range of wake dates instead of `--days` (default 28) and `--end`
(default today); `--until` is `--end` under another name. Giving both of a pair is an error
(exit code 2), as is a range that runs backwards.

Per wake date: HRV night average against the balanced range (flagged below or above),
7-day average and status, resting heart rate, sleep duration and score, steps. The summary
compares the last 7 days with the 7 before and counts nights below the range and days without
sleep data. A provisional resting heart rate is marked `*` in the table and explained below it
(`resting_hr_provisional` per day and `summary.provisional_resting_hr` in JSON); the means of
the summary include it.

## `day`

```sh
coach analysis day                      # yesterday, the last complete day
coach analysis day --date today         # so far
coach analysis day --date 2030-05-02 --days 14 --json
```

How active and how stressful a day was, each value against the athlete's usual day of the same
kind. It matters most on a day without training: the athlete may have rested, or spent the day
on their feet, and Garmin's steps, stress and Body Battery show which. A day of moving house is
not a rest day for the legs, whatever the plan said.

**The day** is a calendar day with Garmin's daily summary of it (`daily_activity`, [above](#what-the-wellness-data-hold)).
`--date` takes `YYYY-MM-DD`, `today` or `yesterday`; the default is yesterday, the last complete
day, so that `night` (default: the night that ended this morning) and `day` (default: the day
before that night) make a pair. A date in the future is an error (exit code 2).

**Kind.** `training` when an activity of any sport (its `local_date`) or a session logged with
`coach manual` (its `date`) is on the day, else `rest`. `sessions` lists them: `sport`, `kind`
(Garmin's type key, or the kind logged), `duration_s`, `source` (`garmin` or `manual`),
`activity_id` or `manual_id`, and the activity's `steps` (from Garmin's activity summary; null
when it has none).

**The own normal.** Each value is compared with the same measure on the days of the same kind
among the 60 days before (D − 60 to D − 1; days without the value and partial days left out),
so a rest day is compared with rest days and a training day with training days. `measures.<key>`
has `value`, `n` (the days compared), `median`, `p10`, `p90` (linear interpolation, as
`own_history`), `high` (at or above p90 and above the median) and `low` (at or below p10 and
below the median): the night context's rule for high stress, mirrored for low, so a flat
history (the same value every day) has neither. With fewer than 14 days (`MIN_DAYS`, as the
recovery baselines) a value has a median but no `p10`, `p90`, `high` or `low`. `comparison`
names the days (`kind`, `from`, `to`, `days`); `flags` lists every measure that is high or low
(`steps high`, `steps_outside_sessions high`), `labels` the short words of the table (`active`,
`stressful`, `BB low`). A low total on a rest day is a flag only: a quiet day is nothing the
coach needs to report.

**Activity on a training day.** On a training day the totals (`steps`, `active_time_min` and its
parts, `sedentary_min`, the intensity minutes, `floors_up`, `active_kcal`) mostly measure the
session: a long run doubles the day's steps. So they are shown with the training days' median
and range but never judged high or low there. What is judged instead is how active the day was
besides the sessions: `steps_outside_judged`, the steps outside the sessions (below) against the
same value on the training days among the 60 before that have it (at least 14). When the day's
steps outside the sessions cannot be computed (a ride, a session logged by hand, ...), the
training day has no activity judgement at all; `activity_note` says how the day's activity was
judged and why not. Stress and Body Battery are judged on training days as on rest days, against
training days. Rest days are judged on their totals (`steps_outside_judged` is null).

| measure | what |
| --- | --- |
| `steps` | the day's steps, activities included; `step_goal` beside it, not judged |
| `active_time_min` | `active_min` + `highly_active_min`: Garmin's time active and highly active |
| `active_min`, `highly_active_min`, `sedentary_min` | Garmin's buckets of the day |
| `intensity_min`, `moderate_intensity_min`, `vigorous_intensity_min` | intensity minutes, vigorous counted twice in `intensity_min` |
| `floors_up`, `active_kcal` | floors climbed, active kilocalories |
| `stress_avg`, `stress_max` | Garmin's stress level of the day |
| `stress_rest_min`, `stress_low_min`, `stress_medium_min`, `stress_high_min` | minutes in Garmin's stress bands |
| `bb_at_wake`, `bb_high`, `bb_low`, `bb_charged`, `bb_drained` | Body Battery |

**Partial days** (`partial`): today, and a past day until the sync has read its stats
`COACH_SYNC_STEPS_FINAL_AFTER_H` hours (default 12) after it ended: the rule of the
[provisional resting heart rate](#provisional-resting-heart-rate). Such a day is left out of
every normal. On it a total can still grow and a lowest value still fall, so a measure that only
rises during a day (steps, minutes, intensity minutes, floors, calories, the highest stress and
Body Battery, charged and drained) is not judged low, the lowest Body Battery not high, and the
average stress not at all; Body Battery at wake is judged. The text says the day is partial.

**Steps outside sessions** (`steps_outside_sessions`): the day's steps minus the steps of its
activities (`steps_in_sessions`, from `steps` in Garmin's activity summaries; Garmin's daily
count includes the steps taken during activities: on the days checked, it was never lower than
the activities' steps). Null, with the reason in `steps_outside_note`, when an activity of the
day has no step count (Garmin's summaries of rides or swims carry none), a session was logged by
hand (whether the watch counted its steps is unknown), a multisport activity is on the day (its
legs may be stored as activities of their own) or the activities hold more steps than the day.

**Body Battery** (`body_battery`): `at_wake`, `high`, `low`, `charged`, `drained` and
`in_low_band`, true when the lowest value was 25 or less (`BB_LOW`, Garmin's band of low reserve
energy, 0 to 25; Sources). The band is information beside the value, never a flag or a finding
on its own: many athletes reach it on most days, training or not. What is flagged is the own
normal: `measures.bb_low` low, the lowest value lower than on the usual day of the same kind
(label `BB low`).

**Findings** (`findings`): short sentences on what stood out, each with the usual value (the
median of the days compared): on a rest day "an unusually active rest day: 24,800 steps (usual
8,900), 3 h 40 min active (usual 1 h 10 min)" when steps or active time is high (intensity
minutes are added when high too); on a training day "an unusually active day besides the
session: 9,800 steps outside it (usual 4,100)" when the steps outside the sessions are high; "a
stressful day: 95 min high stress (usual 20)" when the minutes of high stress or the average
stress are high; "Body Battery lower than usual: 8 at its lowest (usual 39)" when the lowest
value is low, with ", in Garmin's low band (25 or less)" when it lay there; "Body Battery at
wake lower than usual". They state facts, never causes: the athlete knows why the day was busy,
the coach asks when it matters.

**Text.** One day: the head (date, kind, the number of days compared), the sessions, one line
each for steps (with the goal and, on a training day, the steps outside the sessions), active
time, intensity minutes, stress and Body Battery with the usual value, the range of the middle
80 % and the verdict (a training day's totals: the usual value and "not judged"), then floors,
active calories, sedentary time and the findings. Without a daily summary
it says so and names the newest day that has one. `--days N` (1 to 3660) lists the N days up to
`--date`, each against its own 60 days: day (`*` partial), kind, steps, outside (a training
day's steps outside the sessions, `-` when not known; empty on rest days), active time (h:mm),
intensity minutes, minutes of high stress, Body Battery at wake and lowest, labels; the findings
follow. JSON: one day as above with `constants` and `note`; with `--days`, `{from, to, days,
constants, note}`.

**What Garmin's numbers are**, as Garmin's manuals describe them (Sources): the stress level is
estimated from heart rate variability while the athlete is inactive, 0 to 100 in four bands
(resting 0–25, low 26–50, medium 51–75, high 76–100); Body Battery is an estimate of reserve
energy, 0 to 100 in four bands, low at 0–25; intensity minutes add moderate and vigorous
minutes, the vigorous ones doubled. They are Garmin's estimates from Garmin's own models; `day`
compares them with the athlete's own values and does not read more into them.

**Not verified.** That the four stress durations count exactly the minutes in the four bands of
the manual: the payload names them rest, low, medium and high and they add up as above, but they
were not checked against the readings of the `stress` feed. Whether the watch counts
steps during rides and swims (their summaries carry no step count, so such a day has no steps
outside sessions). Garmin's models themselves: no study of their validity is used here.

## Provisional resting heart rate

Garmin recomputes a day's resting heart rate during that day; a value read in the morning can
be several bpm off by the afternoon. The sync fetches today's daily stats on every pass and a
past day's again until it has fetched them `COACH_SYNC_STEPS_FINAL_AFTER_H` hours (default 12)
after the day ended (docs/sync.md), and records the time of the last fetch per wake date in
`sync_state` (`wellness_fetched`, `stats_at`). A day's resting heart rate is **provisional**
when that record exists and the last fetch came earlier, or, without a record (older days are
pruned from it, imported days never had one), when the day is today or later in `COACH_TZ`. So
today's value is always provisional, and yesterday's usually until midday. `night`, `wellness`
and the bridge's numbers-only briefing mark it (`thresy.analysis.provisional`).

## `hrv`

```sh
coach analysis hrv                      # the last 28 nights, ending last night
coach analysis hrv --days 60 --end 2030-05-02 --plot
```

Garmin's nightly HRV (`hrv_night_avg`, the night's average rMSSD in ms) per wake date, three
ways:

- **Against Garmin's balanced range** of the same night (`band`: `below`, `in`, `above`).
- **Against the athlete's own baseline.** HRV is skewed, so it is compared as ln(rMSSD), as in
  the HRV-monitoring literature (Plews et al. 2012, 2013). A night's `z` is its ln(rMSSD)
  against the mean and SD of ln(rMSSD) over the 60 nights before it; the night is `low` below
  z −1 and `high` above +1 (`NIGHT_Z_LIMIT`; Kiviniemi et al. 2007 eased training when a
  morning's value fell below the mean minus 1 SD of a 10-day reference), and `below_baseline`
  when low.
- **The 7-night mean** (`rolling7`): the mean of ln(rMSSD) over the night and the six before
  (shown in ms as its exp), against the **normal range**, baseline mean ± 0.5 SD
  (`NORMAL_RANGE_SD`). Half an SD is the smallest worthwhile change that the HRV-guided
  training studies used to decide whether a 7-day mean had moved (Plews et al. 2012, 2013;
  Vesterinen et al. 2016; Javaloyes et al. 2019). Those studies took the baseline from 10 days
  to 4 weeks; the 60 nights here make the range steadier and slower to follow a real change.
  `rolling7_z` is (7-night mean − baseline mean) / SD; `low` below −0.5, `high` above +0.5.
- **CV** (`cv_pct`): SD / mean × 100 of ln(rMSSD) over the same seven nights, with the median
  CV of the 60 nights before for comparison (`cv_median_60_pct`). Plews et al. (2012) read it
  next to the 7-day mean; in their case comparison it fell steadily in the athlete who became
  overreached. It is neither good nor bad by itself. **It is not comparable to published
  values**: those come from short morning readings (1 to 5 minutes, often taken by the athlete
  at home), while Garmin's value is the average of the whole night, which varies far less from
  night to night, so its CV comes out much smaller than the values those studies report. The
  only yardstick is the athlete's own median (`cv_median_60_pct`), which the output gives next
  to it.

**Last night** (`latest`, the night whose wake date is `--end`, default today): the value,
band, z, the **first 3 hours** (`first_3h_ms`: the mean of the 5-minute readings in the first
three hours after sleep start with awake periods left out, exactly as `night` defines it,
aggregated in the database), Garmin's 7-day average and status, and `own_history` of the value
(and `first_3h_own_history`) against the nights of the year before. When the night has no HRV
yet, `latest` is null and `latest_with_hrv` names the newest night that has one; it is never
shown as last night.

**Streaks**: runs of consecutive wake dates below Garmin's range (`below_band`) and below the
own baseline (`below_baseline`): `current` (the run ending on the newest night with a value),
`longest` and every run. A night without HRV ends a run.

**After races and hard days** (`recovery`, see [hard days](#what-the-wellness-data-hold)): for
each race and hard day in the period, `nights_below_band` is the number of calendar nights
after the day until the first night that is not below Garmin's range (0: the first night after
was not below it), `back_in_band` that night's wake date; `nights_below_baseline` and
`back_to_baseline` likewise for the own baseline (z ≥ −1). Nights without HRV count as nights
and are skipped; null means HRV was not back by the end of the period. `night_before_band` and
`night_before_z` show whether HRV was already low before the day. `recovery_summary` gives the
median nights for races and for the other hard days. Consecutive hard days each get their own
entry; their recoveries overlap.

JSON: `latest`, `latest_with_hrv`, `rolling7`, `baseline` (ln mean and SD, nights, the window),
`summary`, `streaks`, `recovery`, `recovery_summary`, `hard_load_threshold`, `nights` (per wake
date: `hrv_ms`, `ln_rmssd`, `band`, `z`, `verdict`, `below_baseline`, `rolling7_ms`,
`rolling7_z`, `rolling7_verdict`, `normal_low_ms`, `normal_high_ms`, `cv_pct`, `first_3h_ms`,
the baseline), `constants`. `--plot` draws the nights, the 7-night mean, Garmin's range and the
own normal range. With cycle tracking, `cycle` names the phase and the usual shift
([cycle](#in-the-recovery-evaluations)).

## `rhr`

```sh
coach analysis rhr --days 28
coach analysis rhr --days 90 --end 2030-05-02 --plot
```

Garmin's daily resting heart rate (`resting_hr`, bpm) per wake date. Today's value, and a
recent day's until the sync has read its stats again after the day ended, is **provisional**
([below](#provisional-resting-heart-rate)): it is shown, marked `*` (`provisional: true`), and
left out of every baseline and of the 7-day trend.

- `z`: the value against the mean and SD of the final values of the 60 days before
  (`baseline_60_bpm`, `sd_60_bpm`); `delta_60_bpm` the difference in bpm. A day is
  **elevated** (`verdict: high`) at z ≥ 1 (`ELEVATED_Z`) and `low` at z ≤ −1.
- `baseline_7_bpm`: the mean of the final values of the 7 days before (at least three);
  `delta_7_bpm` the value minus it.
- `trend`: the mean of the final values of the last 7 days of the period against the 60-day
  baseline of the last day, in bpm (`delta_bpm`) and SDs (`z`).
- `streaks.elevated`: runs of consecutive elevated days; `current_includes_provisional` says
  whether the current run counts today's provisional value. A day without a value ends a run.
- `latest`: the newest day with a value, with `own_history` against the final values of the
  year before (rank 1 = the lowest).
- `cycle` (with cycle tracking): the phase of the latest day and the usual shift
  ([cycle](#in-the-recovery-evaluations)).

## `sleep`

```sh
coach analysis sleep --days 28
```

Nights with sleep (`sleep_s` > 0) per wake date.

- **Duration, score and stages**: sleep time, Garmin's sleep score, deep, light and REM as
  shares of the sleep time (`deep_share` …, 0–1), awake time and its share of sleep plus awake
  time. The summary gives the means over the period and the stage shares of all its sleep.
- **Timing**: sleep start and end in local time (the night's own offset from Garmin's sleep
  payload, else `COACH_TZ`). For averaging, times count as minutes from noon of the day before
  the wake date, so 23:30 and 00:30 average to midnight. `start_sd_min`, `end_sd_min` and
  `mid_sd_min` are the sample SDs of start, end and mid-sleep (at least 5 nights,
  `MIN_TIMING_NIGHTS`).
- **Weekday against weekend**: a night counts as **free** when its wake date is a Saturday or
  Sunday (the night before a day off), else as a work night; holidays and shift work are not
  known. `start_shift_min`, `end_shift_min` and `mid_shift_min` are the free-day mean minus the
  work-day mean (positive: later on free days); the **social jet lag** (`social_jet_lag_min`)
  is the absolute mid-sleep shift, as Wittmann et al. (2006) define it. Each group needs at
  least two nights.
- **Sleep debt** (`debt`): the sum over the last 7 and 14 nights of (yardstick − sleep time),
  nights without data left out and counted (`missing_nights`). `debt_s` and `mean_deficit_s`
  (per night) are signed: positive is a debt (less sleep than the yardstick), negative a
  surplus; the text says it in words (`debt 1:20 h`, `surplus 6:04 h`, `even`). The **yardstick** is the athlete's own median sleep
  time over the 60 nights before the 14-night window (at least 14 nights), so a run of short
  nights does not lower its own yardstick. It is what this athlete usually sleeps, not a
  sleep need: no need is assumed, and Garmin's own sleep need is not used.
- `latest`: last night (wake date = `--end`) with `own_history` of its sleep time and score
  against the nights of the year before; null when the night has not been synced, with
  `latest_synced` naming the newest synced night.

## `readiness`

```sh
coach analysis readiness                # today
coach analysis readiness --date 2030-05-02 --json
```

How the day looks in components, each against the athlete's own normal and with a plain
verdict, `low`, `normal` or `high` (null when the data are missing; `missing` lists those).
The verdict says where a value lies, not whether that is good: high resting heart rate and
high acute load are the warning signs, low HRV and low sleep likewise. There is **no combined
score**; `deviations` lists the components away from normal.

| component | numbers | verdict |
| --- | --- | --- |
| `hrv` | last night's HRV, z against the 60-night baseline, Garmin's band, the 7-night mean and its z | low below z −1, high above +1 (as `hrv`); `trend_verdict` for the 7-night mean against the normal range (± 0.5 SD) |
| `resting_hr` | the day's resting HR, `provisional`, 60-day mean and SD of final values, z | high at z ≥ 1, low at z ≤ −1 (as `rhr`) |
| `sleep` | last night's sleep time, the median of the 60 nights before, percent of it, the score and its median | low below 90 %, high above 110 % of the median (`SLEEP_LOW_SHARE`, `SLEEP_HIGH_SHARE`) |
| `acute_load` | the summed training load of the 7 days before the day (the day itself is left out: the load the athlete brings into it), with `own_history` of the 7-day sums ending on each day of the year before (rank 1 = the largest) | low below the 10th, high above the 90th percentile of those sums |
| `days_since_hard` | days since the last race or [hard day](#what-the-wellness-data-hold) up to the day (0 = today), that day's reasons, the median and 90th percentile of the gaps between hard days over the year | low at 0 or 1 day, high above the 90th percentile of the gaps (at least 5 gaps), else normal |

The acute load is computed here from `training_log` (every sport); the full load evaluations
are in [load.md](load.md).

**Garmin's own training readiness** (`garmin_readiness`, the last line of the text) stands beside
the components and is never one of them: Garmin's score of the day from the
[`garmin_training_readiness`](../garmin-views.md#garmin_training_readiness) view (the wake-up
calculation, `context` `AFTER_WAKEUP_RESET`, when there is one), its `level` and `feedback`
(Garmin's codes), and its `factors` (sleep, sleep history, recovery time, HRV, acute load, stress
history), each with Garmin's percent and word, lowest percent first: the main factors are the
first ones. `median_60` is the median of Garmin's score over the 60 days before (`baseline_days`
scores, at least 14), `diff` the day's score minus it, `own_history` the rank among them; with
fewer scores these are null. Null when Garmin's readiness of the day is not stored (the text:
"none stored"). It is Garmin's estimate from Garmin's own model, and the text says so.

When the night to the day has not been synced, `synced` is false
and `latest_synced` names the newest synced night; HRV and sleep then have no verdict. With
cycle tracking, the HRV and resting-HR verdicts are taken after the usual shift of the phase
([cycle](#in-the-recovery-evaluations)).

`context` (JSON, always; null when the night is not synced) is the [night
context](#night-context) of the night to the day, judged with these components; the text shows
it only when the night is below normal.

## Night context

**Why.** A poor night has many causes, and training is only one of them. Before the coach
changes the plan, it should know whether training explains the night: if it does not, the
cause lies elsewhere and an easier session will not fix it. The context gathers, for the night
with wake date D (the evening is D − 1), the facts that separate the causes, each with the
athlete's own normal. It is a context, not a diagnosis: it says what is consistent with the
night and what was logged, never what caused it. `coach analysis night` and `readiness` add it
as `context`; the methods are in `thresy.analysis.night_context`.

**Below normal.** A night is below normal when readiness judges HRV low, resting HR high or
sleep low (`judgements`, `below`, `below_normal`; with cycle tracking after the usual shift of
the phase, as readiness). Only then does the text show the context. JSON always has it.

| part | what | the own normal |
| --- | --- | --- |
| `training` | the sessions of the evening's date, and those of D that ended before sleep start (rare: a session after midnight), typed by the [hard-session rules](../analysis.md#hard-sessions): `type`, `strain` (`hard.strain`: why it strained the body), load, `end_local`, `hours_before_sleep`, `vigorous` (typed hard, or a Garmin intensity signal), `late` | `day_load`: the evening date's summed load (`training_log`) against the training days (load > 0) of the 365 days before: median and 90th percentile (at least 20 days, as the load rule of `hard`) |
| `sleep_timing` | bedtime (sleep start, local) and sleep length | bedtime against the median of the 28 nights before (at least 7); `late` at 60 min or more after it. Sleep length is readiness' sleep component (`short` = low) |
| `stress` | `source: evening`: the mean of Garmin's stress readings in the 3 h before sleep start (at least 10 readings) | the same window of the 60 evenings before (at least 14); `high` at or above their 90th percentile and above their median |
| | `source: day`, without the time series: the evening date's average stress (`wellness_daily.stress_avg`) | the 60 days before |
| `day` | the evening's day as [`day`](#day) judges it (Garmin's daily summary of calendar day D − 1): `kind`, `partial`, `steps`, `steps_outside_sessions` (training days; null on rest days), `active_time_min`, `stress_high_min`, `bb_low` (each `value`, `median`, `n`), `unusually_active` (a rest day: steps or active time high; a training day: the steps outside the sessions high, null when they are not known), `high_stress` (minutes of high stress high), `bb_lower_than_usual` (the lowest Body Battery low against the own normal), `bb_in_low_band` (information only), `findings`; null without a daily summary | the days of the same kind (training or rest) among the 60 before, at least 14 |
| `travel` | `change`: the night's UTC offset (Garmin's sleep payload) moved by 30 min or more between the nights D − 3 and D; `kind: clock_change` when `COACH_TZ` itself changed by as much (daylight saving), else `time_zone`. `jet_lag_adviser_days`: the days D − 1 and D with a stored `jetlag_status` payload holding anything | – |
| `illness` | illness-watch's signals of the night (`fired`, `match`) | as [illness-watch](#illness-watch) |
| `cycle` | only with `COACH_CYCLE_TRACKING`: cycle day and phase of D (none in a pregnancy); `adjusted` when the usual shift of the phase is already taken out of the judgements | as [cycle](#cycle) |
| `lifestyle` | only with `COACH_LIFESTYLE_TRACKING`: the evening's entries from the athlete's log and Garmin's lifestyle logging, and Garmin's other behaviours of that evening | – |

With a setting off, its part is left out without comment.

**Verdict.** `training_explains` is true when one of `explained_by` held:

- `strain_day`: a session of the evening strained the body (a hard or long session, a race, or
  a Garmin intensity or top-decile-load signal whatever the plan said);
- `load_p90`: the day's load was at or above the athlete's 90th percentile of training days;
- `late_vigorous`: a vigorous session ended at most 1 h before sleep start
  (`LATE_VIGOROUS_HOURS`).

It is false when none held and there are training data (a session that evening, or training
days in the year before), and null without any. `wording` says it plainly: "consistent with
training", "not explained by training" or "no training data". Every vigorous session is also a
strain session, so `late_vigorous` never decides alone; it says when the session ended.

The 1-hour rule comes from Stutz et al. 2019, a meta-analysis of 23 studies on evening
exercise: overall, evening exercise did not disturb sleep (slow-wave sleep rose by 1.3
percentage points), but sleep-onset latency, total sleep time and sleep efficiency might be
impaired after vigorous exercise ending one hour or less before bedtime. ETH Zurich's press
release on the study (EurekAlert! 617842) quotes the senior author calling this a preliminary
observation based on one study, and describes vigorous as too hard to talk through; here it is
a session typed hard or with a Garmin intensity signal, and sleep start stands in for bedtime. Frimpong et al. 2021 (high-intensity evening exercise only) found no effect on sleep
when it ended 2 to 4 hours before bedtime, and only a small decrease in REM sleep when it
ended 0.5 to 4 hours before.

**Other factors.** `factors` lists what else was present, in this order: `illness_pattern`
(illness-watch matches), `time_zone_change`, `jet_lag_adviser`, `clock_change`, `stress_high`,
`high_stress_day`, `active_day`, `body_battery_low` (the evening's day: much high stress, an
unusually active day, Body Battery lower than usual), `late_bedtime`, `short_sleep`, `cycle_luteal`
(the luteal phase, when its usual shift was not taken out: HRV and resting HR shift in it,
Schmalenberger et al. 2019), then each logged kind (`alcohol`, `late_meal`, ...). A logged entry
is named as logged, never as the cause. The day never changes `training_explains`, which is
about training only: an active rest day is not a training session, but it is one of the things
that were there. The text shows the day in one line: steps (on a training day also those
outside the sessions), active time, minutes of high stress and the lowest Body Battery, each
with its usual value where it is judged, Garmin's low band when the lowest value lay in it, and
what stood out.

### What is read from Garmin

| payload | keys read | seen in real payloads |
| --- | --- | --- |
| stress (`garmin_payloads`, feed `stress`, `get_stress_data`) | `stressValueDescriptorsDTOList` (the indices of `timestamp` and `stressLevel`), `stressValuesArray` (`[epoch ms UTC, level]`, one per 3 minutes while worn; gaps left out); negative levels are no reading and are dropped, as is anything above 100 | yes: a day from the test cassettes of the garth library (`startTimestampGMT`, `avgStressLevel`, `maxStressLevel`, the descriptors and values; levels −1 and −2 for no reading) |
| daily summary (`wellness_daily.stress_avg`, from `averageStressLevel`) | the fallback when the time series is not stored | yes |
| daily summary of the evening's date (`daily_activity`, from `raw_stats`) | the keys of the [view](#what-the-wellness-data-hold), for `day` | yes |
| sleep (`wellness_daily.raw_sleep`) | `dailySleepDTO.sleepStartTimestampGMT` and `sleepStartTimestampLocal`: their difference is the night's UTC offset | yes |
| jet lag (`garmin_payloads`, feed `jetlag_status`, `get_jetlag_status`) | only whether a stored payload holds anything | only empty answers (`{}`, which are not stored): the shape during a trip is unknown, so nothing in it is read |

## `illness-watch`

```sh
coach analysis illness-watch            # the last 14 days
coach analysis illness-watch --days 30 --json
```

**A training signal, not a diagnosis.** It finds the pattern that often comes with the start
of an infection, and also with poor sleep, alcohol, heat, travel or a hard block: the body is
under more strain than usual. What it is belongs to the athlete (and a doctor), not to the
coach. Per wake date, three components:

| component | fires when | constant |
| --- | --- | --- |
| `resting_hr` | the resting heart rate is at least 5 bpm above the mean of the final values of the 60 days before, on at least 2 consecutive days (this day included; a day without a value ends the run) | `RHR_UP_BPM`, `RHR_MIN_DAYS` |
| `hrv` | the night's ln(rMSSD) lies more than 1 SD below its 60-night baseline (`below_baseline` of `hrv`) | `HRV_Z` |
| `resp_rate` | the night's average breathing rate is at least 1 breath per minute above the mean of the 60 nights before | `RESP_RATE_UP` |

A day **matches** when at least two components fire on it (`MIN_COMPONENTS`). The breathing
rate is the one in Garmin's sleep payload ([above](#what-the-wellness-data-hold)); when no
night in the data has one, the component is left out (`components` lists the ones used,
`resp_rate_available` says so) and a match needs both others. A provisional resting heart rate
counts (an early warning should not wait for the afternoon) and is marked.

The thresholds are conventions chosen for a coach, not validated cut-offs: 5 bpm is a coaching
rule of thumb for a morning heart rate that is clearly up (`rhr` shows the same rise as a
z-score against the athlete's own spread), 1 breath per minute a rise well beyond the usual
night-to-night change of the breathing rate. Studies with wearables found these signals before
symptoms: a resting heart rate raised against a personal baseline (Mishra et al. 2020) and a
raised breathing rate during sleep (Miller et al. 2020). JSON: `daily` (per wake date the
values, baselines, deltas, `resting_hr_up_days`, `fired`, `match`, `provisional`), `matches`,
`latest`, `components`, `thresholds`, `note`.

The text lists every match, but of the days with a single signal only the count and the
newest, at most 5 from the last 14 days of the period: over a long period one signal alone is
common and the full list would not fit a chat message. JSON has every day. With cycle
tracking, each day's usual phase shift is taken out before the thresholds
([cycle](#in-the-recovery-evaluations)).

## `cycle`

```sh
coach analysis cycle                         # today: cycle day, phase, cycles, pattern, flags
coach analysis cycle --date 2030-03-04 --cycles 12 --json
coach athlete cycle log yesterday            # a period started (the athlete said so)
coach athlete cycle log 2030-03-08 --kind period_end
coach athlete cycle show --json              # the log and the merged period starts
```

**Why.** In the luteal phase, after ovulation, resting heart rate, breathing rate and skin
temperature are usually higher and HRV lower than in the follicular phase (numbers below).
Without the phase a coach reads a normal luteal week as fatigue or a coming illness. A period
that stays away for three months or more can be a sign of low energy availability (RED-S) among
other causes, and is worth a doctor's look.

**Opt-in.** Everything about the menstrual cycle runs only with `COACH_CYCLE_TRACKING=true`
(off by default; docs/deploy.md, "Privacy"). Off, the sync neither fetches nor stores Garmin's
cycle and pregnancy feeds, and every cycle command says that tracking is off, stores nothing,
and exits 0 (`{"enabled": false, "note": ...}` in JSON). The methods are in
`thresy.analysis.cycle` (standard library only).

### Period starts

A start comes from one of two sources, and each start says which (`source`):

| source | where | what is read |
| --- | --- | --- |
| `garmin` | the `menstrual` feed: the day views the sync stores daily, and the calendar chunks of a backfill (`menstrual_history`) | `daySummary.startDate` of a day view and `startDate` of each `cycleSummaries` entry, with the period length (`periodLength`) where given; a start marked `predictedCycle` is Garmin's guess, not a start |
| `manual` | `cycle_log`, written by `coach athlete cycle log DATE [--kind K] [--note TEXT]` | kind `period_start`, `period_end` (gives the period length of the start before it) or `none` (no bleed this cycle, e.g. on hormonal contraception) |

A logged start replaces a Garmin start within ± 3 days (`MANUAL_WINS_DAYS`): the athlete knows
better than a watch that only knows what she entered. Two Garmin starts within 3 days are one
start that Garmin moved: the one reported later wins. A cycle runs from one start to the next.
It is listed but not counted (not in the lengths, the median, the flags or the pattern) when it
is longer than 90 days (`LONG_GAP_DAYS`: a missing period, or starts that were not logged),
holds a `none` entry, or holds a pregnancy.

`show` lists the log (with ids for `delete ID`) and the merged starts; `log` stores the same
day and kind once. The agent writes `cycle_log` with its own role (as `athlete_thresholds`).

### Now

`now` gives the **cycle day** (the start is day 1) and the **estimated phase** of the day, from
the expected length of the current cycle: the median of the last 6 counted cycles
(`basis: own_median`), or Garmin's `predictedCycleLength` while there is none
(`garmin_predicted_cycle_length`). Ovulation is estimated 14 days before the next start
(`LUTEAL_DAYS`), and the phases (`phase_of`) are:

| phase | days | why |
| --- | --- | --- |
| `menstrual` | day 1 to the end of the period (its length from Garmin or a `period_end` entry, else day 5: `MENSES_DAYS`) | bleeding lasted 4.0 ± 1.5 days in 600,000 app-tracked cycles (Bull et al. 2019) |
| `follicular` | from the end of the period to the window around ovulation | its length is what varies between cycles (Fehring et al. 2006) |
| `around_ovulation` | the estimated ovulation day and the 2 days before it (`OVULATION_WINDOW_DAYS`) | the end of the 6-day fertile window, which ends on the day of ovulation (Wilcox et al. 2000) |
| `luteal` | the 14 days from the day after the estimated ovulation to the next start | the luteal phase lasts about 14 days and varies little: 14.1 ± 1.4 days (Lenton et al. 1984), 12.4 ± 2.4 days by temperature (Bull et al. 2019) |

The estimate is no better than about ± 2 days, the spread of the luteal phase; only a
temperature shift or an ovulation test would place ovulation. A day later than the athlete's
longest cycle gets no phase (`later_than_longest`). `expected_next_start` is the last start plus
the median, `expected_range` the last start plus the shortest and the longest cycle.
`garmin_phase` (from `currentPhase`) and `garmin_predicted_start` (Garmin's cycle start plus its
predicted length) are shown next to the estimate when a day view of the last 14 days has them.

### Cycles against FIGO

`cycles` lists the last `--cycles` counted cycles (default 6) with their median, shortest,
longest and **variation** (longest − shortest), against the normal limits of the FIGO
classification (Munro et al. 2018): a normal frequency is **24 to 38 days** (shorter is
`frequent`, longer `infrequent`); cycles are **regular** while the variation stays within
**7 to 9 days**, depending on age (18–25 years ≤ 9, 26–41 ≤ 7, 42–45 ≤ 9). The age is not
known here, so `regular` uses 9 days (`FIGO_REGULAR_MAX_DAYS`), and the variation is shown so
that it can be read against 7. Regularity is judged from 3 counted cycles. `not_counted` lists
the cycles left out and why.

### The own pattern by phase

For each night of the last 12 counted cycles (`PATTERN_CYCLES`), the shift of HRV (ln rMSSD,
shown in percent), resting heart rate (final values only), breathing rate and, where the watch
measures it, skin temperature (Garmin's `avgSkinTempDeviationC`) from **its own 60-night
baseline** ([Baselines](#what-the-wellness-data-hold)); the mean per phase, with the number of
nights (`n`) and cycles (`n_cycles`). The phase of a night in a finished cycle comes from that
cycle's actual length. A cycle counts with at least 7 nights against a baseline; the pattern
is shown (`available`), and adjusts the recovery evaluations (below), from **3 such cycles**
(`MIN_PATTERN_CYCLES`, `min_cycles` in JSON). `complete_cycles` counts the counted cycles of
the window and `n_cycles` those with nightly data; with fewer than 3 of those, `needed` says
how many more, and `phases` is null.

The studies show what to expect, not what to subtract: between the follicular and the late
luteal phase, resting heart rate rose by 3.9 bpm, breathing rate by 0.5 per minute and wrist
skin temperature by 0.45 °C (Goodale et al. 2019); against menses, heart rate
was 2.4–2.5 bpm higher and rMSSD 5.5–6.0 ms lower in the mid and late luteal phase, finger
temperature 0.20–0.24 °C higher (Alzueta et al. 2022); wrist and finger temperature rose by 0.3 °C
after ovulation (Shilaih et al. 2018; Maijala et al. 2019), core temperature by 0.3–0.7 °C
(Baker et al. 2020); cardiac vagal activity, the source of HRV, fell from the follicular to the
luteal phase with an effect size d = −0.39 in a meta-analysis (Schmalenberger et al. 2019). The
sizes differ between women, and oral contraceptives remove the cyclical swings of the body's
own sex hormones (Elliott-Sale et al. 2020), which is why the evaluation uses the athlete's own data.

### Flags

Signals **worth raising with a doctor, not diagnoses**; the output stays short and neutral:

| flag | when | source |
| --- | --- | --- |
| `no_period` | no period start for 90 days or more (`MISSING_PERIOD_DAYS`) after an earlier one, unless a pregnancy is tracked or the log has a `none` entry since | amenorrhea of 3 months or more calls for an evaluation (Gordon et al. 2017) |
| `frequency` | 2 of the last 3 counted cycles outside 24–38 days | FIGO 2018 frequency |
| `regularity` | variation over 9 days across the shown cycles (at least 3) | FIGO 2018 regularity |

A missing or irregular period has many causes: pregnancy, breastfeeding, hormonal
contraception, perimenopause, thyroid disease, polycystic ovary syndrome, stress, and low
energy availability, too little energy for the training (Relative Energy Deficiency in Sport;
missed periods are a primary indicator in the REDs Clinical Assessment Tool, Mountjoy et al.
2023, Stellingwerff et al. 2023). Which one it is belongs to a doctor.

**Pregnancy.** While Garmin tracks a pregnancy (the day view's `pregnancyCycle` or `cycleType:
PREGNANT` within the last 14 days, else a pregnancy snapshot fetched within 3 days and up to 6
weeks after its due date), `pregnancy.active` is true: no phase, no flags, and the recovery
evaluations are not adjusted.

JSON: `enabled`, `date`, `pregnancy`, `now`, `starts`, `cycles`, `pattern`, `flags`,
`adjusts_recovery`, `constants`.

### In the recovery evaluations

`hrv`, `rhr`, `readiness` and `illness-watch` take the cycle into account only when tracking
is on, the own pattern covers 3 cycles (`adjusts_recovery` above) and the day's phase is known;
not in a pregnancy. Otherwise their output is exactly what it is without tracking. The shift
used is the mean of the day's phase in the own pattern (`usual_shift`).

| evaluation | what changes |
| --- | --- |
| `hrv`, `rhr` | context only: `cycle: {day, phase, usual_shift, n_cycles, today}`, where `today` holds the night's (the latest day's) z and verdict before and after the usual shift is taken out (`adjusted_z`, `adjusted_verdict`); one text line, e.g. "cycle day 22, luteal (estimated): your HRV in this phase is usually 8 % lower than your baseline; allowing for that, last night is normal". The verdicts of the nights do not change. |
| `readiness` | the HRV and resting-HR verdicts are taken after the shift: `z` stays the raw value, `z_adjusted` and `verdict` are after it, `verdict_unadjusted` before it; `deviations` follow the adjusted verdicts; `cycle` lists the components whose verdict changed (`changed`), and the text says "(without your usual luteal shift: high)" there. |
| `illness-watch` | per day with a known phase, the three deltas lose the usual shift before the thresholds: `fired` and `match` are after it, `fired_unadjusted` and `match_unadjusted` before it, the raw deltas stay and the adjusted ones (`resting_hr_delta_adjusted_bpm`, `resting_hr_up_days_adjusted`, `hrv_z_adjusted`, `resp_rate_delta_adjusted`) sit next to them; `cycle` names the phase of the newest adjusted day and the days whose match changed (`changed`), and the text lists them. |

So a resting heart rate that rises in the luteal phase as it always does no longer reads as a
coming illness, while a rise on top of the usual one still does.

### What is read from Garmin

All knowledge of Garmin's cycle payloads is in one function, `parse_garmin(feed, raw)`, whose
docstring gives the shapes; anything missing or of an unexpected type gives an empty field,
never an error. Dates are read as `"YYYY-MM-DD"` strings (also with a time) or as
`{"date": ..., "localDate": ...}` objects. The test payloads (`tests/analysis/cycle_synth.py`)
are synthetic, in these shapes.

| payload | keys read | seen in real payloads |
| --- | --- | --- |
| day view (`menstrual`) | `daySummary`: `startDate`, `dayInCycle`, `periodLength`, `currentPhase`, `predictedCycleLength`, `predictedCycle`, `cycleType`, `pregnancyCycle`, `dueDate`, `numberOfWeek` | yes (python-garminconnect issue #134, the go-garminconnect test cassettes); `daySummary` is null in Garmin's "no period" mode |
| `currentPhase` | 1 menstrual, 2 follicular, 3 ovulation (fertile window), 4 luteal, 5 pregnancy | 1, 3 and 5 seen; 2 and 4 as the open-source clients read them |
| calendar (`menstrual_history`) | `cycleSummaries[]`: `startDate`, `periodLength`, `predictedCycle`, `pregnancyCycle`, `dueDate` | yes; it has no cycle length (taken from the next start) |
| `pregnancy_summary` | `dueDate`, `pregnancyCycleStartDate`, `deliveryDate`, `endDate`, `stopTracking` | no: Garmin answers HTTP 204 without a pregnancy, and no example of an active one was found; the keys follow Garmin's Health API, so the day view's `pregnancyCycle` / `cycleType: PREGNANT` decides first |
| sleep (`wellness_daily.raw_sleep`) | `skinTempDataExists`, `avgSkinTempDeviationC` (next to `dailySleepDTO`) | yes, on watches that measure skin temperature; only the flag without data |

## `lifestyle`

```sh
coach athlete log add alcohol --amount 3 --time 21:30   # the evening before last night
coach athlete log add late_meal --date 2030-03-03
coach athlete log add other --note "neighbours' party"
coach athlete log show --days 14 --json
coach analysis lifestyle                                 # the last 365 wake dates
coach analysis lifestyle --days 120 --end 2030-03-04 --json
```

**Why.** A poor night has causes outside training: alcohol, a late or heavy meal, late caffeine,
stress, travel, a short night by choice, an illness starting. Athletes rarely log them in
Garmin, so what they tell the coach in chat is often the only source. The coach logs it, with
the athlete's agreement, so that the [night context](#night-context) can name it and
`coach analysis lifestyle` can show what it does to this athlete's nights.

**Opt-in.** Everything here runs only with `COACH_LIFESTYLE_TRACKING=true` (off by default;
docs/deploy.md, "Privacy"). Off, every lifestyle command says that tracking is off, stores
nothing and exits 0 (`{"enabled": false, "note": ...}` in JSON), and the night context leaves
the logged entries out without comment. The methods are in `thresy.analysis.lifestyle`.

### The log

`lifestyle_log` holds one row per thing the athlete reported (`coach athlete log add KIND
[--date D] [--time HH:MM] [--amount X] [--note TEXT]`). **`date` is the local date of the
evening** the entry describes: an entry dated 2030-03-03 belongs to the night with wake date
2030-03-04. `--date` defaults to yesterday, the evening before last night, because the coach
asks in the morning. The kinds (`KINDS`):

| kind | amount | for |
| --- | --- | --- |
| `alcohol` | standard drinks (as the athlete counts them; a standard drink is about 10 g of alcohol in most of Europe, 14 g in the USA) | any alcohol in the evening |
| `late_meal` | – | a meal late in the evening |
| `heavy_meal` | – | a large or rich meal |
| `caffeine_late` | servings | coffee, tea, cola or an energy drink in the afternoon or evening |
| `stress` | – | stress the athlete reports (work, family, an exam) |
| `travel` | – | a journey, a night away |
| `short_night_planned` | – | a short night by choice (an early flight, a night out) |
| `other` | – | anything else; `--note` says what and is required |

Only `alcohol` and `caffeine_late` take an amount; amounts above 30 drinks or 20 servings are
refused as typing mistakes, as are dates in the future. The same date and kind is stored once
(for `other`: with the same note); `show` lists the entries with their ids and `delete ID`
removes one. The agent writes the table with its own role (as `cycle_log`).

### Garmin's lifestyle logging

With tracking on, the sync stores Garmin Connect's lifestyle logging per day (the
`lifestyle_logging` feed). A behaviour logged `YES` that matches a kind becomes an entry with
`source: garmin`, dated with Garmin's calendar date and taken as that evening (an assumption:
Garmin files a behaviour under the day it was logged for, and no time of day is given). A
manual entry of the same kind on the same date replaces it: the athlete said it to the coach,
often with an amount or a time. Garmin's other behaviours logged `YES` are kept apart
(`garmin_other`) and listed by `show`; the night context names those of the categories
`LIFE_STATUS`, `SLEEP_RELATED` and `CUSTOM_SLEEP_RELATED` (illness, an infant at home, screens
before bed, ...). They are not kinds and are not compared by `coach analysis lifestyle`.

All knowledge of the payload is in one function, `parse_garmin(raw)`; anything missing or of an
unexpected type gives an empty field, never an error. The test payloads
(`tests/analysis/lifestyle_synth.py`) are synthetic, in these shapes.

| key | read as | seen in real payloads |
| --- | --- | --- |
| `dailyLogsReport[]` | the behaviours the athlete tracks; null or empty on a day with nothing tracked | yes: a full day with 48 built-in and 4 custom behaviours (garmin-grafana issue #165 and its attachment); `null` on an empty day (garmin-grafana PR #306) |
| `behaviourId`, `name`, `category`, `sleepRelated` | which behaviour; the id decides the kind (`GARMIN_KINDS`: 1 Alcohol, 42 Late Caffeine, 6 Late Meals, 5 Heavy Meals, 41 Traveling/Vacation), the English name when there is no id | yes; custom behaviours have 6-digit ids and the categories `CUSTOM` or `CUSTOM_SLEEP_RELATED` |
| `logStatus` | `YES` logged, `NO` logged as not done, missing when not logged that day | yes, all three |
| `details[].amount` | added up as the amount of a counted behaviour logged `YES` (`measurementType: QUANTITY`) | yes for Morning Caffeine (`subTypeName: COFFEE`) and custom behaviours; for Alcohol the shape is inferred from those, with sub-types per drink (beer, wine, ...) per the library's changelog |
| `calendarDate` (top level and per entry) | not read: the stored payload's day decides | yes |

No entry carries a time of day; the timing is in the name only (Morning or Late Caffeine, ...
Before Bed), and names may be localised by the account's language, which is why the id
decides.

### The athlete's own effect

`coach analysis lifestyle [--days N] [--end WAKE_DATE]` compares, for each kind except `other`,
the nights after an evening with it against the other nights of the period (wake dates
`end - N + 1` to `end`, 365 by default; only synced nights):

| measure | in each group | difference |
| --- | --- | --- |
| `hrv` | median of Garmin's HRV night average | `diff_pct`: (median after / median other − 1) × 100 |
| `resting_hr` | median of the final resting heart rates (provisional ones left out) | `diff` in bpm |
| `sleep` | median sleep time | `diff` in s |
| `sleep_score` | median sleep score | `diff` in points |

Each measure carries `n_after` and `n_other`; each kind `evenings_logged` (the evenings with
it in the period, whether or not a night followed), `nights_after` (the synced nights after
them that are compared), `nights_other` and `wake_dates_after`. A kind with logged evenings is
always listed, even when no night after it has data yet. **Nights after a strain day** (a hard or long session, a race, an intense or
big one whatever the plan said: [hard sessions](../analysis.md#hard-sessions)) are left out of
both groups (`excluded_after_strain`): otherwise a hard evening session would be counted as the
evening's alcohol. A kind needs `MIN_NIGHTS` = 5 nights after it (and 5 others); with fewer,
`enough` is false, the differences are null and `needed` says how many more nights are needed.
Medians, because a single night of illness or a red-eye flight should not decide.

What it shows is an **association in the athlete's own data, not proof**: what comes with an
evening of alcohol (a late night, a weekend, a party) comes with its night too, and the athlete
logs some evenings and not others. The text says so. The coach mentions a finding when it bears
on the day, not every morning (the workspace template's playbooks/morning-briefing.md).

## Sources

- Garmin. Venu owner's manual: "Heart Rate Variability and Stress Level" (stress level 0–100
  and its four bands) and "Body Battery" (reserve energy 0–100 and its four bands; 0 to 25 is
  low). Garmin's device manuals, www8.garmin.com/manuals/webhelp; the same text appears in the
  manuals of many other devices.
- Garmin. fēnix 5/5S owner's manual: "Intensity Minutes" (moderate plus vigorous minutes,
  vigorous doubled, towards a weekly goal).
- Stutz J, Eiholzer R, Spengler CM. Effects of evening exercise on sleep in healthy
  participants: a systematic review and meta-analysis. *Sports Med* 2019;49:269–287.
  doi:10.1007/s40279-018-1015-0
- Frimpong E, Mograss M, Zvionow T, Dang-Vu TT. The effects of evening high-intensity exercise
  on sleep in healthy adults: a systematic review and meta-analysis. *Sleep Med Rev*
  2021;60:101535. doi:10.1016/j.smrv.2021.101535
- Kiviniemi AM, Hautala AJ, Kinnunen H, Tulppo MP. Endurance training guided individually by
  daily heart rate variability measurements. *Eur J Appl Physiol* 2007;101:743–751.
- Plews DJ, Laursen PB, Kilding AE, Buchheit M. Heart rate variability in elite triathletes,
  is variation in variability the key to effective training? A case comparison. *Eur J Appl
  Physiol* 2012;112:3729–3741.
- Plews DJ, Laursen PB, Stanley J, Kilding AE, Buchheit M. Training adaptation and heart rate
  variability in elite endurance athletes: opening the door to effective monitoring. *Sports
  Med* 2013;43:773–781.
- Plews DJ, Laursen PB, Le Meur Y, Hausswirth C, Kilding AE, Buchheit M. Monitoring training
  with heart-rate variability: how much compliance is needed for valid assessment? *Int J
  Sports Physiol Perform* 2014;9:783–790.
- Vesterinen V, Nummela A, Heikura I, et al. Individual endurance training prescription with
  heart rate variability. *Med Sci Sports Exerc* 2016;48:1347–1354.
- Javaloyes A, Sarabia JM, Lamberts RP, Moya-Ramon M. Training prescription guided by
  heart-rate variability in cycling. *Int J Sports Physiol Perform* 2019;14:23–32.
- Wittmann M, Dinich J, Merrow M, Roenneberg T. Social jetlag: misalignment of biological and
  social time. *Chronobiol Int* 2006;23:497–509.
- Mishra T, Wang M, Metwally AA, et al. Pre-symptomatic detection of COVID-19 from smartwatch
  data. *Nat Biomed Eng* 2020;4:1208–1220.
- Miller DJ, Capodilupo JV, Lastella M, et al. Analyzing changes in respiratory rate to predict
  the risk of COVID-19 infection. *PLoS One* 2020;15:e0243693.
- Munro MG, Critchley HOD, Fraser IS; FIGO Menstrual Disorders Committee. The two FIGO systems
  for normal and abnormal uterine bleeding symptoms and classification of causes of abnormal
  uterine bleeding in the reproductive years: 2018 revisions. *Int J Gynaecol Obstet*
  2018;143:393–408. doi:10.1002/ijgo.12666
- Lenton EA, Landgren BM, Sexton L. Normal variation in the length of the luteal phase of the
  menstrual cycle: identification of the short luteal phase. *Br J Obstet Gynaecol*
  1984;91:685–689.
- Fehring RJ, Schneider M, Raviele K. Variability in the phases of the menstrual cycle. *J
  Obstet Gynecol Neonatal Nurs* 2006;35:376–384.
- Wilcox AJ, Dunson D, Baird DD. The timing of the "fertile window" in the menstrual cycle: day
  specific estimates from a prospective study. *BMJ* 2000;321:1259–1262.
- Bull JR, Rowland SP, Scherwitzl EB, et al. Real-world menstrual cycle characteristics of more
  than 600,000 menstrual cycles. *NPJ Digit Med* 2019;2:83.
- Goodale BM, Shilaih M, Falco L, et al. Wearable sensors reveal menses-driven changes in
  physiology and enable prediction of the fertile window. *J Med Internet Res* 2019;21:e13404.
- Alzueta E, de Zambotti M, Javitz H, et al. Tracking sleep, temperature, heart rate, and daily
  symptoms across the menstrual cycle with the Oura Ring in healthy women. *Int J Womens Health*
  2022;14:491–503.
- Shilaih M, Goodale BM, Falco L, et al. Modern fertility awareness methods: wrist wearables
  capture the changes in temperature associated with the menstrual cycle. *Biosci Rep*
  2018;38:BSR20171279.
- Maijala A, Kinnunen H, Koskimäki H, et al. Nocturnal finger skin temperature in menstrual
  cycle tracking: ambulatory pilot study using a wearable Oura ring. *BMC Womens Health*
  2019;19:150.
- Baker FC, Siboza F, Fuller A. Temperature regulation in women: effects of the menstrual
  cycle. *Temperature* 2020;7:226–262.
- Schmalenberger KM, Eisenlohr-Moul TA, Würth L, et al. A systematic review and meta-analysis
  of within-person changes in cardiac vagal activity across the menstrual cycle. *J Clin Med*
  2019;8:1946.
- Elliott-Sale KJ, McNulty KL, Ansdell P, et al. The effects of oral contraceptives on exercise
  performance in women: a systematic review and meta-analysis. *Sports Med* 2020;50:1785–1812.
- McNulty KL, Elliott-Sale KJ, Dolan E, et al. The effects of menstrual cycle phase on exercise
  performance in eumenorrheic women: a systematic review and meta-analysis. *Sports Med*
  2020;50:1813–1827.
- Gordon CM, Ackerman KE, Berga SL, et al. Functional hypothalamic amenorrhea: an Endocrine
  Society clinical practice guideline. *J Clin Endocrinol Metab* 2017;102:1413–1439.
- Mountjoy M, Ackerman KE, Bailey DM, et al. 2023 International Olympic Committee's (IOC)
  consensus statement on Relative Energy Deficiency in Sport (REDs). *Br J Sports Med*
  2023;57:1073–1097.
- Stellingwerff T, Mountjoy M, McCluskey WT, et al. Review of the scientific rationale,
  development and validation of the International Olympic Committee Relative Energy
  Deficiency in Sport Clinical Assessment Tool: V.2 (IOC REDs CAT2). *Br J Sports Med*
  2023;57:1109–1118.

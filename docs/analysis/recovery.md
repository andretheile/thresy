# Recovery evaluations

Sleep, HRV and resting heart rate: one night in detail and the trend over days and weeks. The
commands live in `thresy.analysis.commands.recovery`; `coach analysis catalog --group
recovery` lists them with the questions they answer.

Conventions shared by every command (selecting an activity, output, plots, times) and the
catalog of all evaluations: [docs/analysis.md](../analysis.md).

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

## `wellness`

```sh
coach analysis wellness --days 28 --plot
```

Per wake date: HRV night average against the balanced range (flagged below or above),
7-day average and status, resting heart rate, sleep duration and score, steps. The summary
compares the last 7 days with the 7 before and counts nights below the range and days without
sleep data. A provisional resting heart rate is marked `*` in the table and explained below it
(`resting_hr_provisional` per day and `summary.provisional_resting_hr` in JSON); the means of
the summary include it.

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

# Load and training evaluations

Training volume and load over days, weeks, months and years; how intensity was distributed;
how regularly the athlete trains; how much of the plan was done; how hard sessions were spaced;
and how tapers before races went. The commands live in `thresy.analysis.commands.load`, the
library in `thresy.analysis` (`load_rolling`, `weeks`, `months`, `distribution`, `consistency`,
`adherence`, `quality`, `taper`, with shared pieces in `load_common`, `periods` and `shared`);
`coach analysis catalog --group load` lists them with the questions they answer.

Conventions shared by every command (selecting an activity, output, plots, times) and the
catalog of all evaluations: [docs/analysis.md](../analysis.md).

Common to the group:

- **Summaries only.** Everything is aggregated in SQL over `activities` (summary columns and
  keys of Garmin's summary in `raw`), `planned_workouts` and `races`. No command reads
  per-second samples, so each runs in one or a few queries however long the history is, and
  activities imported without a FIT file count like the others.
- **Days** are the athlete's local dates (`local_date`). A window of N days ending on a date
  includes that date. "Today" is the date in `COACH_TZ`; the current week, month or year is
  partial and marked so.
- **Time** is moving time, else the timer duration (`coalesce(nullif(moving_s, 0),
  duration_s)`, as `weeks` has always counted it). **Ascent** is Garmin's elevation gain.
- **Load** is Garmin's training load of an activity (`training_load`, Garmin's
  `activityTrainingLoad`), Garmin's estimate of the activity's excess post-exercise oxygen
  consumption (EPOC) from heart rate. It is not TSS and not session RPE × minutes, so numbers
  from the literature that use those do not carry over one to one. An activity without a
  training load (no heart rate, some sports, old imports) counts as 0; every total says how
  many such activities it holds (`without_load`).
- **Sports.** `--sport` takes families separated by commas (`run,ride`) or `all`; the default
  is every family (`weeks` keeps runs as its default). Totals come with a per-sport breakdown
  (`per_sport`, the sport with the most time first).
- **Totals** have the same keys everywhere: `activities`, `distance_km`, `time_s`, `ascent_m`,
  `training_load`, `without_load`.
- **Hard sessions from the plan.** A session is hard when it is a planned workout of kind
  `threshold`, `intervals`, `hills`, `tempo`, `fartlek` or `race` that was done; `long` runs
  are counted apart (`HARD_KINDS`, `LONG_KIND` in `load_common`). "Done" and the matching of
  workouts to activities follow [`adherence`](#adherence).

## `load`

```sh
coach analysis load
coach analysis load --windows 7,14,28 --sport run --plot
coach analysis load --date 2030-05-01 --since 2029-01-01 --json
```

How high the load of the last days is, against what is usual for this athlete.

- **Windows** (`--windows`, default `7,28`): the N days ending with `--date` (default today),
  included. Per window: activities, km, time, ascent and training load, in total and per sport
  (`total`, `per_sport`).
- **Own history** (`own_history.distance_km`, `own_history.training_load`): the window's km
  and load against the same sums of every window of the same length that ended on a day from
  `--since` (default a year before `--date`) to the day before `--date`. Windows that would
  start before the first activity of the selection are left out, so an empty time before the
  athlete's data does not count as rest. The object is the shared
  [own history](../analysis.md#own-history) shape with `better: "higher"`: `rank` 1 is the
  highest window, `n` the number of earlier windows. Added: `max` with its end date `max_to`
  (the most recent of equal ones), and `from`/`to`, the end dates compared. Overlapping
  windows are not independent: 365 7-day windows are about 52 different weeks.
- **Hard sessions** (`hard_sessions`) of each window from the plan (above), with the long runs
  apart. `plan_first_date` is the first date in `planned_workouts`; when it lies after the
  window's start, `plan_covers_window` is false and `note` says that the counts are too low.
  Without any planned workout the counts are null.
- **Acute:chronic workload ratio** (`acwr`), on the daily load with rest days as 0:
  - *Rolling* (Hulin et al. 2014, Gabbett 2016): mean daily load of the last 7 days divided by
    the mean daily load of the last 28 days (both ending `--date`).
  - *EWMA* (Williams et al. 2017): exponentially weighted moving averages of the daily load,
    `EWMA_today = λ · load_today + (1 − λ) · EWMA_yesterday` with `λ = 2 / (N + 1)` and the
    time decay constant N = 7 (acute, λ = 0.25) and 28 days (chronic, λ ≈ 0.069), started at
    0 the day before the first activity; the ratio is acute / chronic.
  - `history_days` counts the days from the first activity; with fewer than 28,
    `chronic_complete` is false and the chronic values are too low (the ratio too high).
    The EWMA forgets its start slowly: give it about three time constants (some 80 days)
    before reading the chronic value.
  - *Limits.* A ratio, not a verdict. The rolling ratio is mathematically coupled (the acute
    week is part of the chronic 28 days; Lolli et al. 2019), both ratios jump when the
    chronic load is small (after a break), and the claim that a "sweet spot" of the ratio
    lowers injury risk has been strongly criticised (Impellizzeri et al. 2020). Read it with
    the absolute loads and the own history above, never alone.
- **Monotony and strain** (`monotony`, Foster 1998), over the 7 days ending `--date` with rest
  days as 0: monotony = mean daily load / standard deviation of the daily loads (the population
  standard deviation of the 7 values; tools that use the sample standard deviation report
  about 8 % less), strain = the 7 days' load × monotony. With the same load every day (or no
  load) the standard deviation is 0 and both are null. Foster used session RPE × minutes, not
  Garmin's load; high monotony means little difference between hard and easy days, and Foster
  linked high strain with illness and overtraining in that setting.
- `--plot` writes `out/load-<date>.png`: daily load with the acute and chronic EWMA, and both
  ratios, over the last 120 days.

JSON: `{date, sport, since, first_activity, windows: [{days, from, to, total, per_sport,
own_history, hard_sessions}], acwr: {history_days, chronic_complete, rolling: {acute_days,
chronic_days, acute_mean, chronic_mean, ratio}, ewma: {acute_days, chronic_days, acute_lambda,
chronic_lambda, acute, chronic, ratio}}, monotony: {days, from, to, daily_load, load, mean, sd,
monotony, strain}}`.

## `weeks`

```sh
coach analysis weeks --weeks 12
coach analysis weeks --weeks 8 --sport all          # hours per sport in multi-sport weeks
coach analysis weeks --sport ride,swim
```

Monday-to-Sunday weeks by local date: number of runs, distance, time (moving time, else timer
duration), ascent (Garmin's elevation gain) and longest run; the current week is partial. Then
the year to date against the same period last year. `--all-types` counts every activity.

`--sport` counts the activities of the given families instead (`all`: every one; not together
with `--all-types`): `runs` then counts those activities, each week and both year-to-date
blocks add `activities` (the same number) and `per_sport` (`sport`, `activities`,
`distance_km`, `time_s`, `ascent_m`, `longest_km`, the most time first), the JSON adds `sport`,
and the text adds a table of the hours per sport and week. Without `--sport` the output is the
same as before.

## `months`

```sh
coach analysis months
coach analysis months --years 3 --sport run
```

Calendar months of the last `--years` years (default 2: this year and the last), up to today:
per month the totals (activities, km, hours, ascent, load), in total and per sport, and the
same month a year earlier (`last_year`) with the change in percent of km, time and load
(`change`: `distance_km_pct`, `time_s_pct`, `training_load_pct`; null without a base). The
current month runs to today (`partial`) and is compared with the same days of last year's
month (1st to the same day), not with the whole month. Then the totals per calendar year
(`year_totals`, the current one partial), and the year to date against the same period last
year (`ytd`, `ytd_last_year`, `ytd_change`; 29 February compares with 28 February).

## `distribution`

```sh
coach analysis distribution                 # the last 8 weeks
coach analysis distribution --months 6 --sport run
```

How intensity was distributed per Monday-to-Sunday week (`--weeks`, default 8) or calendar
month (`--months`), in the three-zone model of endurance training (Seiler and Kjerland 2006,
Seiler 2010): zone 1 below the first ventilatory or lactate threshold, zone 2 between the two
thresholds, zone 3 above the second.

- **Source**: the seconds Garmin counted in each of its five heart-rate zones for an activity
  (`hrTimeInZone_1` to `_5` of the summary in `activities.raw`), summed per period.
  Activities without these keys (no heart rate, older imports) count in `without_zones`.
- **Mapping** (`GARMIN_TO_THREE`): Garmin zones 1-3 → low, zone 4 → moderate, zone 5 → high.
  With Garmin's default zones (percent of maximum heart rate: zone 4 from 80 %, zone 5 from
  90 %) these are the Garmin boundaries nearest to the thresholds that the three-zone model
  puts at about 82 % and 87 % of maximum heart rate (Seiler 2010).
- **Shape** (`label`), from the shares of the three zones (Treff et al. 2019; Stöggl and
  Sperlich 2015):
  - `threshold`: zone 2 at least as large as zone 1 and zone 3;
  - `high_intensity`: zone 3 the largest;
  - with zone 1 the largest: `polarized` when zone 3 > zone 2 and the polarization index
    `PI = log10(Z1 / Z2 × Z3 × 100)` (zones as fractions of the total) is above 2.00 (Treff
    et al.); `low_only` when zones 2 and 3 are both 0; otherwise `pyramidal` (zone 2 ≥ zone
    3, or zone 3 > zone 2 with PI ≤ 2.00, which Treff et al. call not polarized). The index
    is not defined when zone 2 is 0; this command then calls zone 1 > zone 3 > 0 polarized
    (its own rule: the index grows without bound as zone 2 shrinks).
  - A period with less than an hour of zone time is not classified (`label` null).
- **Limits.** Garmin bins heart rate in the zones set on the watch when the activity was
  recorded: if the athlete set them on lactate threshold or heart-rate reserve instead of the
  default percentages, or the maximum heart rate behind them is wrong, the mapping lands
  elsewhere, and a zone change shows as a change in distribution. Heart rate lags behind
  effort, so short hard repetitions count partly in lower zones: heart-rate time-in-zone
  understates zone 3 compared with classifying whole sessions by their goal (Seiler and
  Kjerland 2006). A wrist sensor locked on the cadence produces wrong zone times as well
  (`coach analysis sensor`).
- **Own thresholds (`--own`) are not offered.** Garmin's summary has only the time per Garmin
  zone; time in the athlete's own zones (`zones_in_force`) cannot be recovered from it,
  because a Garmin zone that straddles an own boundary cannot be split. That needs the
  per-activity time in zones from the samples (the session group's zones per activity); once
  those are stored per activity, this command can sum them.

JSON per period: `from`, `to`, `partial`, `activities`, `with_zones`, `without_zones`,
`activity_time_s`, `zone_time_s`, `garmin_zones_s` (five numbers), `low_s`, `moderate_s`,
`high_s`, `low_pct`, `moderate_pct`, `high_pct` (of the zone time), `polarization_index`,
`label`; plus `total` over all periods and `mapping`.

## `consistency`

```sh
coach analysis consistency
coach analysis consistency --days 365 --sport run
```

How regularly the athlete trains over the last `--days` days (default 84, twelve weeks, so
every weekday occurs equally often), today included; in total and per sport (`per_sport`, the
sport with the most activities first):

- `training_days` (days with at least one activity), `rest_days`, `training_days_per_week`;
- `longest_gap` and `longest_streak`: the longest run of rest days and of training days within
  the period (`days`, `from`, `to`; the most recent of equal ones). A gap at the start of the
  period counts too;
- `current_streak_days`: training days in a row up to today, or up to yesterday when today has
  no activity yet (the day is not over); `last_activity` and `days_since_last`;
- `weekdays`: per weekday the training days out of the weekdays of that name in the period
  (`training_days`, `of_days`, `share_pct`), activities and time;
- `time_of_day`: activities by local start hour (`TIME_OF_DAY`: morning 5-11, midday 11-14,
  afternoon 14-18, evening 18-22, night 22-5) and `median_start_local`.

## `adherence`

```sh
coach analysis adherence
coach analysis adherence --weeks 8 --json
```

Planned against done per Monday-to-Sunday week (`--weeks`, default 4, the current week to its
Sunday so that what is still open shows) and per kind (`per_kind`), and in total.

**Matching.** The rules mirror `coach plan` (`thresy.tools.plan`; analysis may not import it,
so `thresy.analysis.adherence` implements them, and a test holds both to the same answers on
the same data):

1. A workout with status `moved` does not count; its copy on the new day carries the plan on
   (as in `plan show`'s totals).
2. A workout's activity is the one linked to it (`coach plan done`, `link`, `change
   --activity`).
3. A workout without a link whose day has come (still `planned`, or `done` without an
   activity) takes the activity `coach plan done ID --activity auto` would link: the only run
   of that day that is not linked to any workout. Workouts of one day are taken in id order,
   so the second of two workouts on one day finds the run taken. With several free runs that
   day nothing is linked, and the workout is `unclear`.

Beyond `plan show`: a `strength` workout looks for a free activity of sport `strength`, a
`cross` workout for one of another sport than run and strength (`--activity auto` only links
runs). `rest` workouts are not sessions: they are not counted, and an activity on a planned
rest day is an extra.

**States** of a counted workout: `done` (status done, or an activity linked or found by rule
3), `skipped`, `missed` (still planned, its day is over, no activity found), `unclear`
(several candidate runs), `open` (today or later and not done yet). Activities of the period
that are neither linked nor found are `extra` (count, km, time, per sport, ids).

Per week, per kind and in total: `planned` (counted workouts), the number per state,
`done_without_activity`, `planned_km` and `planned_time_s`, `done_km` and `done_time_s`,
`done_pct` (done of the workouts that were due, that is not open).

- `planned_km` and `planned_time_s` sum only the workouts that have such a target
  (`distance_km`, `duration_min`); `with_planned_km` and `with_planned_time` say how many
  those are. When no workout of the group has one, the value is null (`-` in the text), not
  0. A plan written in distances only therefore has no planned time.
- `done_km` and `done_time_s` sum the activities of all done workouts, also those without a
  target, so they can exceed a planned value that covers only some workouts.

Each week also lists its workouts with their state, how they were matched (`how`: `linked`,
`auto` or null) and the candidate runs of an unclear one, and `plan_show`: the totals
`coach plan show` prints for the same week (its `planned_km` is 0 without targets, as there).

## `quality`

```sh
coach analysis quality
coach analysis quality --days 28 --sport run
```

The hard sessions and long runs of the last `--days` days (default 14), counted over the last
7 days (`hard_7d`, `long_7d`) and the whole period (`hard`, `long`), and how many days apart
they were (`days_since_previous` per session, the first one measured to the session before the
period; `min_days_apart` within the period). Every activity of the period is listed in
`sessions` with its type (`hard`, `long`, `easy`), `source` and `reasons`; `key_sessions` are
the hard ones and long runs. `own_history.hard_7d` puts `hard_7d` against the number of hard
sessions in every 7-day window that ended in the 365 days before (windows reaching before the
first activity left out), judged by the same rules; `rank` 1 is the most.

- **From the plan** (`source: plan`, reason `plan:<kind>`): an activity matched to a planned
  workout (as [`adherence`](#adherence) matches) takes the workout's kind: hard for the hard
  kinds, long for `long`, easy for every other kind, whatever Garmin says. A workout of a hard
  kind or `long` marked done without an activity counts too.
- **From Garmin** (`source: garmin`) for an activity without a planned workout (before the
  plan started, or an extra session), when at least one holds:
  - `aerobic_te`: Garmin's aerobic training effect ≥ 3.5 (`AEROBIC_TE_HARD`; Garmin calls
    3.0-3.9 "improving", 4.0-4.9 "highly improving");
  - `anaerobic_te`: Garmin's anaerobic training effect ≥ 2.0 (`ANAEROBIC_TE_HARD`; 2.0 starts
    Garmin's "maintaining" band of anaerobic capacity);
  - `load_top_decile`: the training load is above the 90th percentile of the same sport's
    training loads in the 365 days up to the end (`load_thresholds`, with the number of
    activities), used only with at least 20 such activities.
  
  The training effects come from the summary columns, else from Garmin's summary in `raw`
  (`aerobicTrainingEffect`, `anaerobicTrainingEffect`). These constants are this project's
  choices to call a session hard, not Garmin's.
- `plan_first_date` and `plan_covers_period` say whether the plan reaches back over the whole
  period; before it, every session is judged by Garmin's numbers.

## `taper`

```sh
coach analysis taper
coach analysis taper --race 2030-10-12
```

How the weeks before races went, side by side. For each race in `races` up to today (status
`dns` left out), or for the race(s) on `--race` (also one still ahead):

- **Windows** (`TAPER_DAYS`, `BASE_DAYS`, `FINAL_DAYS`): `base`, days 63 to 22 before the race
  (six weeks); `taper`, days 21 to 1 (three weeks); `final_week`, days 7 to 1. The race day is
  in none. Each has its totals and `per_week` averages (km, time, load, activities) over the
  days that have passed (`days`, `complete`: false for a race ahead).
- **Drop** (`taper_drop`, `final_week_drop`): how far the weekly average lies below the base,
  in percent of the base, for km, time and load; negative when it lies above. Null without a
  base.
- **Result** from `coach races result`: `time`, `time_s`, `source` (official, reported or
  watch), `place`, `note`; plus `priority`, `status`, `goal` and the race distance.

For reading the numbers: a meta-analysis of tapers in trained athletes found the best
performance after about two weeks in which volume was cut by 41-60 % while intensity and
frequency were kept (Bosquet et al. 2007). A comparison across one athlete's races is confounded
by everything else that differed (course, weather, form, the race's priority).

## Sources

- Bosquet L, Montpetit J, Arvisais D, Mujika I (2007). Effects of tapering on performance: a
  meta-analysis. *Med Sci Sports Exerc* 39(8): 1358-1365.
- Foster C (1998). Monitoring training in athletes with reference to overtraining syndrome.
  *Med Sci Sports Exerc* 30(7): 1164-1168.
- Gabbett TJ (2016). The training-injury prevention paradox: should athletes be training
  smarter and harder? *Br J Sports Med* 50(5): 273-280.
- Hulin BT, Gabbett TJ, et al. (2014). Spikes in acute workload are associated with increased
  injury risk in elite cricket fast bowlers. *Br J Sports Med* 48(8): 708-712.
- Impellizzeri FM, Tenan MS, Kempton T, Novak A, Coutts AJ (2020). Acute:chronic workload
  ratio: conceptual issues and fundamental pitfalls. *Int J Sports Physiol Perform* 15(6):
  907-913.
- Lolli L, Batterham AM, et al. (2019). Mathematical coupling causes spurious correlation
  within the conventional acute-to-chronic workload ratio calculations. *Br J Sports Med*
  53(15): 921-922.
- Seiler KS, Kjerland GØ (2006). Quantifying training intensity distribution in elite
  endurance athletes: is there evidence for an "optimal" distribution? *Scand J Med Sci
  Sports* 16(1): 49-56.
- Seiler S (2010). What is best practice for training intensity and duration distribution in
  endurance athletes? *Int J Sports Physiol Perform* 5(3): 276-291.
- Stöggl TL, Sperlich B (2015). The training intensity distribution among well-trained and
  elite endurance athletes. *Front Physiol* 6: 295.
- Treff G, Winkert K, Sareban M, Steinacker JM, Sperlich B (2019). The Polarization-Index: a
  simple calculation to distinguish polarized from non-polarized training intensity
  distributions. *Front Physiol* 10: 707.
- Williams S, West S, Cross MJ, Stokes KA (2017). Better way to determine the acute:chronic
  workload ratio? *Br J Sports Med* 51(3): 209-210.

# Fitness and performance evaluations

Markers of fitness over months and performance on comparable ground: best efforts and records,
a race-time prediction, the athlete's own curves (efficiency over time, against temperature and
against gradient), Garmin's VO2max by month, suggested thresholds with their evidence, the
review of a race; runs on the same course compared section by section, the gradients of courses
(a race course from a GPX file against training runs), and the history of fixed segments and
climbs. The commands live in `thresy.analysis.commands.fitness`; `coach analysis catalog --group
fitness` lists them with the questions they answer.

Conventions shared by every command (selecting an activity, output, plots, times) and the
catalog of all evaluations: [docs/analysis.md](../analysis.md).

Throughout this file a **season** is a calendar year, and **EF** (efficiency factor) is speed
per heartbeat for runs (metres per minute / bpm = metres per beat, the grade-adjusted speed
where Garmin has it) and power per heartbeat for rides (W / bpm).

## `bests`

```sh
coach analysis bests                              # runs: the season so far, last season, all time
coach analysis bests --sport ride --since 2030-04-01
coach analysis bests --activity last --distances 400,1k,3k
```

Best efforts from Garmin's activity summaries (`activities.raw`), one SQL query per window:

- runs: `fastestSplit_<m>`, the fastest time inside any run over 1000, 1609 (a mile), 5000,
  10000, 21098 and 42195 m;
- rides: `maxAvgPower_<s>`, the best average power over 1 s to 5 h.

The keys are parsed generically (`<prefix>_<number>`), so a distance or duration Garmin adds
is listed without a code change. Other families have no such keys and are refused.

**Windows.** The *period* runs from `--since` (default 1 January: the season so far) to today;
*last season* is the calendar year before the one `--since` falls in; *all time* is everything
up to today. For each distance or duration: the best of each window with its activity and date,
`vs_last_season_s` / `vs_all_time_s` (period best minus the other, in seconds: negative is
faster; for power `_w`, positive is stronger) and the same in percent of the other value,
`n_period` and `n_all_time` (activities that have the key), and `period_is_all_time_best`.

**One activity** (`--activity`, an id, a date or `last`):

- `summary_bests`: each of its own summary bests with its rank among the period's activities
  (`rank_period` of `n_period`, 1 = the best) and its `own_history` over all activities up to
  today (median, 10th and 90th percentile, rank);
- `record_bests`, from its per-second records (none without a FIT file). Runs: the fastest
  timer time over each of `--distances` (default 400 m, 1 km, 1 mile, 3, 5 and 10 km, half and
  marathon, up to the run's length). For every sample as a start, the time until the distance
  has grown by d, the end interpolated between samples; the minimum over all starts, with the
  km where it starts and the mean heart rate over it. A watch pause does not count; a stop with
  the timer running does. Rides: the best average power over each of `--durations` (default 5
  s, 30 s, 1, 5, 10, 20 min, 1 h): power integrated over timer time (a sample's power holds to
  the next sample, missing power counts as 0 like coasting), the largest mean over any window
  of that length; needs power in at least half the samples.

Garmin computes its splits from its own data, so a best from the records can differ from the
summary value of the same activity by a second or two.

## `records`

```sh
coach analysis records
coach analysis records --sport ride --json
```

One table per sport. Runs, per distance (1 km, mile, 5 km, 10 km, half, marathon): Garmin's
personal record (`personal_records`, with its date), the best in the activity summaries over
all time, this season's and last season's best (from [`bests`](#bests)), and
`pr_vs_all_time_s` (Garmin's record minus the best in the data). Garmin's records are matched
to a distance by their label (`1k`, `1mi`, `5k`, `10k`, `half_marathon`, `marathon`; the old
bot's computed records, source `computed`, by the same words or `hm`); a second record for a
distance is listed under `other_prs`. Rides: the best average powers (Garmin's ride records
have no distance label to match). Records that are no distance (longest run or ride in metres,
step counts, record types without a known label) are listed apart under `other_records` with
their unit; a longest run shows only for runs, a longest ride only for rides.

Garmin keeps records from before the synced history and computes them its own way, so its
record can be faster than every best in the data.

## `predict`

```sh
coach analysis predict half
coach analysis predict 10k --course inbox/2030-05-02/race.gpx --temp 18 --date 2030-05-10
coach analysis predict marathon --course 123456@0-42.2 --json
```

A finishing time over a distance (`5k`, `10km`, `21.1`, `half`, `marathon`, `1mi`, `3000m`; a
bare number up to 100 is km) as a range, from the athlete's own maximal efforts. Runs only.

**Candidates** come from the 365 days before the race day (`--date`, default today); nothing
from the race day itself is used, so a prediction for a past race uses what was known before it:

- race results in `races` (status `done`, with a time and a distance): the official or reported
  time when there is one, else the watch time; the race's distance, else the watch's;
- Garmin's best splits over 5 km, 10 km, half and marathon (`fastestSplit_<m>`), the best of
  each in the window among the activities that are not race candidates (a 5 km split inside a
  10 km race is no 5 km race).

**Terrain.** A candidate with per-second data is put onto flat ground: its time divided by the
cost factor of its course (below) over the whole race, or over the stretch where the best was run
(found again in the records with the rolling best of [`bests`](#bests)). One without records
keeps its time (`terrain_factor` null; the output says so) and counts as road. `--no-terrain`
skips this.

**Which candidates count.** Every candidate left out is listed with its reason (`used: false`,
`reason`; in the text, `left out:` lines):

1. *Like with like.* The cost model was measured on a treadmill: on technical ground, mud and
   long descents a race costs much more than it says, so a trail result does not translate to
   the road nor a road result to the trail. A trail type (`trail_running`, `ultra_run`,
   `obstacle_run`) or a course with a cost factor above 1.05 (`ROAD_MAX_COST`; about +2 %
   throughout, or long climbs) counts only when `--course` is itself such a course. For such a
   course the road results are left out when there are trail or hilly ones; without any, the
   road results are used with a note that the answer is likely too fast.
2. *Races always count; bests only when maximal.* A race marked done was a maximal effort on its
   day, also when it is slower than an earlier one: form changes, and the recency weights follow
   it. A best inside a training run may be far from all-out, so only bests are tested. Every
   candidate is carried to the target distance D with Riegel's 1.06,
   `flat time · (D / d)^1.06` (`equivalent_s`). A best is compared with the fastest equivalent
   among the races within 90 days of it (`RACE_SPAN_DAYS`: the form of that time); without a race
   in that span, with the fastest of all candidates (`reference` names it, `vs_envelope_pct` is
   the difference). It counts when it is within 3 % (`ENVELOPE_PCT`), widened by
   `(longer / shorter distance)^0.03` (`EXPONENT_SLACK`) between the two: individual exponents
   differ from 1.06, and most runners lose a little more than 1.06 over longer distances, so a
   half at full effort looks slightly slower than the 1.06 equivalent of a 10 km (allowed: 5.3 %
   between 10 km and half, 7.5 % between 10 km and marathon). The other bests are left out as
   sub-maximal. When the newest race that counts is more than 180 days old, or no race counts, a
   note says so: the answer then assumes the athlete is as fit as then.

**Weights**, for the inputs that count: `weight = base · 0.5 ^ (age in days / 90)`: a result
loses half its weight every 90 days; `base` is 1 for a race and 0.5 for a best.
`weight_share_pct` is each input's share of the total.

**Fit.** Riegel's model t = a · d^b (Riegel 1981, *Athletic records and human endurance*,
American Scientist 69:285-290) by weighted least squares on log t = log a + b · log d. b is
fitted when the inputs span distances by a factor of at least 1.5 and the slope lies between
1.02 and 1.15; otherwise b = 1.06 (Riegel's value) and only a is fitted, and `exponent.reason`
says why.

**Prediction.** On the flat `flat_time_s = a · D^b`, the weighted mean (in log time) of what each
input predicts with that b; times the course's cost factor (`--course`); times the heat factor
(`--temp`). Each input shows the time it predicts on its own (`predicted_s`: its flat time ·
(D / d)^b · course · heat) and its `residual_pct` against the fit.

**Range** (`low_s`, `high_s`, `range_pct`) in log time is the square root of the sum of squares
of two parts:

- the weighted spread of what the inputs predict for D: their weighted standard deviation around
  the prediction (`scatter_pct`);
- the exponent's uncertainty, `0.02 · |log D − x̄|` with x̄ the inputs' weighted mean log
  distance (`exponent.uncertainty_pct`; 0.02 is this command's assumption for how far an
  individual's exponent strays from the fit);

and at least ±2 % (`MIN_RANGE_PCT`), the scatter of one race day to the next. With consistent
inputs near D it is a few per cent; it widens with scattered inputs and with distance from them.
A note says when D is more than 1.5 times the longest input.

**Known limit: a change of form bends the exponent.** The fit reads all inputs as one athlete
in one form; the weights favour recent results but do not take the change out. When the inputs
span months in which the athlete's form changed, the fitted exponent b partly absorbs that
change. Older, shorter and faster efforts (a 5 km and a 10 km from a fitter spell) against a
recent, longer and slower race (a half run in lesser form) look like an athlete who slows
unusually much with distance, and push b up: the recent race is then carried down to shorter
distances with too steep an exponent, and the prediction leans fast (for a distance far beyond
the inputs it leans slow instead). The inputs' `residual_pct` shows the pattern: the old short
efforts fast, the recent long race slow. A fitted b near the top of its range, from inputs of
different spells of form, is a reason to set the prediction beside the newest race's own
`equivalent_s` (carried with Riegel's 1.06) before trusting it. The method stays as it is: which
part of a slower result is form and which is distance cannot be told from the times alone.

**Course.** `--course` is an activity or a GPX file, cut to a stretch with `@FROM-TO` as in
[`grades`](#grades); its elevation is smoothed the same way. It is cut into 100 m pieces and its
`cost_factor = Σ length · C(grade) / (Σ length · C(0))` with Minetti's energy cost of running
(Minetti et al. 2002, J Appl Physiol 93:1039-1046):
`C(i) = 155.4 i⁵ − 30.4 i⁴ − 43.3 i³ + 46.3 i² + 19.5 i + 3.6` J/kg/m for a gradient i (a
fraction, clipped to ±0.45). At the same rate of energy use time scales with the cost, so 1.03
means 3 % more time than on the flat. Ups and downs do not cancel: a rolling loop costs more than
the flat. The model was measured on a treadmill; runners seldom gain on long or steep descents as
much as it credits, so a course with a large net descent is predicted on the fast side. A note
says when the course's length differs from D by more than 5 %.

**Temperature.** `--temp C` (the expected air temperature) adds 0.4 % per °C above 10 °C
(`HEAT_PCT_PER_C`, `HEAT_REF_C`). This approximates the slowing of recreational marathoners in
Ely, Cheuvront, Roberts and Montain (2007), *Impact of weather on marathon-running performance*,
Med Sci Sports Exerc 39(3):487-493, where finishing times rose steadily as the WBGT rose above
5-10 °C, more for slower runners than for the winners. WBGT is not the air temperature, and the
inputs are not corrected for the temperature they were run in (the watch's temperature reads
high, see [`heat`](#heat)): from summer inputs a cool race comes out on the slow side. The
athlete's own heat curve from `heat` shows how much warmth costs them in easy running.

**Garmin's own prediction.** For 5 km, 10 km, half and marathon (within 0.5 %), `garmin_prediction`
holds Garmin's newest race prediction dated before the race day (from the
[`garmin_race_predictions`](../garmin-views.md#garmin_race_predictions) view): its `date`,
`time_s`, and `vs_flat_time_s` and `vs_flat_time_pct` against thresy's flat-course time. The
text shows it on its own line, "Garmin's estimate, not part of the fit": it comes from Garmin's
own model (from VO2max and recent training, not from race results) and is never an input or a
weight of the prediction above. Null for other distances or when none is stored; also shown when
thresy has no prediction.

## `efficiency`

```sh
coach analysis efficiency                       # runs, the last 12 months
coach analysis efficiency --sport ride --months 24
coach analysis efficiency --heat-adjust
```

Is the athlete getting fitter? The efficiency factor of steady aerobic sessions by month, from
the activity summaries (one row per activity, no per-second data).

**EF.** Runs: speed in metres per minute / average heart rate = metres per beat, with Garmin's
grade-adjusted speed (`avg_gap_speed_mps`) where the summary has it, else the average speed
(`speed_source`: `gap` or `avg`). Rides: normalized power (else average power) / average heart
rate in W per bpm (`power_source`: `np` or `avg`); rides without power are left out, because
speed on a bike depends on wind, drafting and the road.

**Steady aerobic** (`filter`; what was left out is counted by reason):

- at least 20 min of moving time;
- average heart rate at most 90 % of the LTHR in force today (zones 1-2 of the `pct_lthr`
  model); without an LTHR at most 80 % of the maximum heart rate in force (stored, or observed
  from the data, see [Thresholds and zones](../analysis.md#thresholds-and-zones)); without
  either no cap, and `rule` says so;
- at most 10 % of the time in Garmin's heart-rate zones 4 and 5 (`hrTimeInZone_4` + `_5` over
  all five), when the summary has zone times: an interval session can have a low average;
- runs on a treadmill or indoors (`treadmill_running`, `indoor_running`, `virtual_run`) are left
  out: their speed is estimated.

**By month** (`months`): for every calendar month of the window (the current one last) the
number of steady sessions, the median EF (`ef_median`), heart rate and pace or power.

**Trend**: the Theil-Sen slope of EF against the date over all steady sessions (the median of
the slopes between every pair of sessions, so a few sessions with a wrong heart rate do not move
it), per month (`slope_per_month`) and in % of the median EF (`slope_pct_per_month`);
`improving` from +0.5 % per month, `declining` from −0.5 %, else `flat`. It needs 6 sessions
over at least two months.

**Own history**: `latest_month` holds the newest month's median against the medians of the
earlier months, `last_session` the newest session's EF against every steady session of the
window (`own_history`: rank 1 is the highest EF).

**Heat** (`--heat-adjust`): every EF is first moved to the median temperature of the sessions
with the athlete's own curve from [`heat`](#heat): `EF · curve(reference) / curve(its
temperature)`, the curve interpolated between the centres of its bins with at least 3 sessions.
Sessions without a temperature keep their EF; with fewer than two such bins nothing is adjusted.
Monthly medians and the trend then use the adjusted EF (`ef_adjusted`). The temperature is the
one of `heat` (`--temp-source`, and Garmin's activity weather when the watch recorded none);
`heat.temp_used` and the text say which.

EF compares like with like only roughly: wind, surface, shoes, sleep and the time since the last
hard session all move it. Read the trend over months, not the step from one session to the
next.

## `heat`

```sh
coach analysis heat
coach analysis heat --months 36 --temp-source records --json
```

How much warmth costs the athlete: the EF of the steady sessions of [`efficiency`](#efficiency)
(same EF, same filter) against temperature, over the last `--months` (default 24).

**Temperature** comes from the watch, or from Garmin's activity weather:

- `--temp-source summary` (default): Garmin's `minTemperature` of the activity summary;
- `--temp-source records`: the median of the per-second `temp_c` of the activity, computed in
  the database (one number per activity);
- `--temp-source weather`: the air temperature of Garmin's activity weather, a weather station
  near the start at about the start time ([`garmin_weather`](../garmin-views.md#garmin_weather),
  `temp_c`; readings outside −50 to 60 °C are dropped).

A watch on the wrist is warmed by the skin and often covered by a sleeve: it reads above the
air, by several degrees, most in the cold and when standing, least in a breeze or at speed. The
lowest reading of a session is the one closest to the air, so it is the default; the median of
the records sits higher. The bins are in watch degrees: compare them with each other, not with a
weather report. An external sensor (a Garmin Tempe), where it was paired, reads the air.

Many watches record no temperature at all: no `minTemperature` in the summary, no `temp_c` in the
records. Then the air temperature of Garmin's activity weather is used for every session instead,
and the output says so: `temp_used` is `weather` (`temp_source` stays what was asked), and the
text reads "(air, Garmin's activity weather: the watch recorded none)". The station's air is
cooler than the watch reads and misses the run's own sun, shade and the warming over a long
session, so the bins are then in air degrees; watch and air degrees are never mixed in one curve
(when some sessions have a watch temperature, only those count). When neither exists there is no
curve, `temp_used` is null, and `no_temperature` says which source is empty, whether another has
data (`in_summary`, `in_records`, `in_weather`; then try that `--temp-source`), and the way
forward: the activity feed `weather`, which the sync stores for new activities, and `coach sync
backfill --since DATE --activity-feeds` for older ones. `efficiency --heat-adjust` uses the same
temperature, says which in its `heat.text` (`temp_used` in JSON), and gives the same reason when
it cannot adjust.

**Bins** of 5 °C (`[10, 15)` …): per bin the number of sessions, the median EF and heart rate,
and the pace at the athlete's common heart rate (the median heart rate of all sessions with a
temperature: `pace = 60000 / (EF · HR)` s/km), for rides the power at it (`EF · HR`). The
**best bin** has the highest median EF among the bins with at least 3 sessions; `ef_vs_best_pct`
compares each bin with it. The **warm slope** is the Theil-Sen slope of EF against temperature
over the sessions from the best bin's lower edge up, in % of the best bin's median per °C (needs
6 sessions spanning at least 5 °C): what each degree above the athlete's best temperature costs
at easy effort. A race costs more than that, because the heart rate climbs to its ceiling sooner.

## `terrain`

```sh
coach analysis terrain                          # the last 3 months, at most 30 runs
coach analysis terrain --months 6 --limit 60 --hr 135-150
```

The athlete's own pace against gradient (a personal grade-adjusted pace) from the per-second
records of recent runs, compared with the published model. Records are read one run at a time:
the newest runs with records of the last `--months`, at most `--limit`; treadmill and indoor
runs are left out.

**Pieces.** Each run is cut into 100 m pieces with the altitude smoothed as in
[`grades`](#grades). A piece counts when it starts after the first 10 minutes of timer time (the
heart rate still rising), has no more than 2 s stopped and no watch pause in it, a speed between
1.5 and 7 m/s, a gradient within ±16 % (plus half a class) and a mean heart rate inside `--hr
LO-HI`; the default band is 70-80 % of the maximum heart rate in force (`hr_band.basis` names
it). At about the same heart rate the effort is about the same, so the pace per gradient is the
athlete's own cost of the slope.

**Classes** 2 % wide centred on 0, ±2, ±4 … (the class 0 runs from −1 to +1 %; +1 % belongs to
the class above, −1 % to the one below, as in `grades`). Per class: pieces, activities, median
pace and heart rate, `own_relative` (its pace / the pace of the class 0, needs 5 pieces in both),
`minetti_relative` (the published cost at the class centre / the flat cost) and
`own_vs_minetti_pct` (positive: slower than the model).

**The model**: Minetti, Moia, Roi, Susta and Ferretti (2002), *Energy cost of walking and
running at extreme uphill and downhill slopes*, J Appl Physiol 93:1039-1046:
`C(i) = 155.4 i⁵ − 30.4 i⁴ − 43.3 i³ + 46.3 i² + 19.5 i + 3.6` J/kg/m for a gradient i (a
fraction, measured from −0.45 to +0.45), so at the same rate of energy use the pace on a slope
is C(i) / C(0) times the flat pace: +11 % at +2 %, +24 % at +4 %, −10 % at −2 %, the cheapest
slope near −20 % at half the flat cost. Most runners are slower downhill than the model says
(braking, footing, caution), and that is what the comparison shows.

Heart rate lags the effort by 20-30 s, about one piece, so the pieces right after a change of
gradient are read at the heart rate of the one before; the medians over many pieces keep this
small. Altitude from the watch's barometer drifts with the weather, which blurs long gentle
gradients more than short steep ones.

## `fitness`

```sh
coach analysis fitness                     # runs, the last 12 months
coach analysis fitness --sport ride --months 24 --json
```

The fitness markers of one sport side by side, per calendar month (the current one last), all
aggregated in SQL or from summary columns:

- **VO2max**: Garmin's estimate stored with each activity (`activities.vo2max`, the summary's
  `vO2MaxValue`): the month's median (`vo2max_median`), its newest value (`vo2max_last`) and how
  many activities had one. `vo2max` compares the first month's median with the newest value and
  puts the newest among all of the sport's values ever (`own_history`). Garmin estimates it from
  pace or power against heart rate, so heat, hills and a wrong heart rate move it like they move
  the EF.
- **EF**: the median efficiency factor of the month's steady aerobic sessions, exactly as
  [`efficiency`](#efficiency) defines them, and its Theil-Sen trend (`ef_trend`).
- **Bests**: the month's best of Garmin's summary bests (`bests`, as in [`bests`](#bests)) for
  1 km, 5 km, 10 km and half (runs) or 1, 5, 20 and 60 min of power (rides); the text shows 5 and
  10 km (5 and 20 min). A month's best depends on whether a hard effort happened that month: a
  month of base training has a slow "best" and a race month a fast one. So the bests get no
  first-to-latest trend (it would mostly compare a race month with a base month); compare the
  best months (`bests_note` says so), or use [`bests`](#bests) for the season against the last.
- **Garmin's daily scores** (Garmin's own estimates, from the views of
  [garmin-views.md](../garmin-views.md)): per month the newest of `vo2max_precise` (Garmin's
  daily VO2max with one decimal from max metrics, [`garmin_vo2max`](../garmin-views.md#garmin_vo2max);
  for rides the cycling value), `endurance_score` and, for runs, `hill_score`
  ([`garmin_scores`](../garmin-views.md#garmin_scores)); null when Garmin has none that month.
  The text adds the columns `precise`, `endurance` and `hill` only when some month has a value,
  so the table is unchanged without these feeds.

## `garmin-status`

```sh
coach analysis garmin-status               # today, changes over 28 days
coach analysis garmin-status --days 90 --date 2030-05-02 --json
```

Garmin's own numbers in one place, as Garmin computed them, each with its date, from the views
of [garmin-views.md](../garmin-views.md). Every line ends "· Garmin's estimate": these come from
Garmin's own models, and thresy neither checks nor mixes them into its own evaluations. For each,
the newest value on or before `--date` (default today) and, for the change, the newest on or
before the day `--days` (default 28) before it (`then`):

| key | what | view |
| --- | --- | --- |
| `training_status` | Garmin's training status (`status`, a code such as `PRODUCTIVE`; `status_code`; `feedback`; `since`; `paused`), and `days_by_status`: the days per status in the window | `garmin_training_status` |
| `load` | ACWR with Garmin's `acwr_status`, acute and chronic load, Garmin's range of the chronic load, and `then` | `garmin_training_status` |
| `load_balance` | Garmin's 4-week load in aerobic low, aerobic high and anaerobic, each `below`, `within` or `above` Garmin's target range, and Garmin's feedback | `garmin_training_status` |
| `readiness` | the newest training readiness score and level in the window, and the window's median, lowest and highest score | `garmin_training_readiness` |
| `vo2max` | `run` and `ride`: Garmin's daily VO2max (one decimal), `then` and `change` | `garmin_vo2max` |
| `scores` | `endurance_score` and `hill_score`, `then` and `change` | `garmin_scores` |
| `race_predictions` | 5 km, 10 km, half and marathon in seconds, `then_s` and `change_s` | `garmin_race_predictions` |
| `thresholds` | lactate threshold heart rate and speed (with `pace_s_per_km`), running and cycling FTP, each `{date, value}` | `garmin_thresholds` |

A section with nothing stored is null and listed in `missing` (the text names them at the end).
Garmin's codes stay codes in JSON; the text writes them as words. The lactate threshold speed is
read as Garmin sends it in units of 10 m/s (see the view). The morning view of Garmin's
readiness with its factors is in [`readiness`](recovery.md#readiness), Garmin's prediction for one
race beside thresy's in [`predict`](#predict).

## `thresholds-estimate`

```sh
coach analysis thresholds-estimate                     # every sport with evidence, last 365 days
coach analysis thresholds-estimate --sport run --activity 123456789   # plus a time trial
```

Suggested thresholds with their evidence, the value in force (`current`, from
[Thresholds and zones](../analysis.md#thresholds-and-zones), stored values only) and the command
that would store each one with `--source estimate`. **Nothing is stored**: the coach shows the
evidence and the athlete (or the coach, when asked) runs the command.

**Efforts** (runs) in the window (`--days`, default 365, up to today): the races in `races` with
status `done` and a linked run, the runs Garmin marks as a race (`eventType.typeKey` = `race` in
the summary) and every `--activity` (a time trial). Each is read on its own; `efforts` lists
them with notes on what each could not give.

- **LTHR**, by one of two methods (`method`, `confidence` in the JSON):
  - `friel_last_20min`: the mean heart rate over the last 20 minutes of timer time of an effort
    that lasted 30 to 60 minutes by its records. Friel's field test is a 30-minute solo time
    trial with the average of its last 20 minutes; a race of 30 to 60 minutes is run at or a
    little above threshold, so its last 20 minutes give about the same.
  - `race_from_min10`, lower confidence, used only when no effort gives the first: for a race
    of 60 to 100 minutes (a half marathon for most runners), the mean heart rate from minute 10
    to the end (before minute 10 the heart rate is still rising). The threshold is about the
    intensity one can race for an hour (Daniels, *Daniels' Running Formula*: threshold pace is
    about the pace one can race for 60 minutes), so a race of 60 to 100 minutes is run at or a
    little below it, and its mean heart rate is typically at or a few beats below the LTHR: a
    lower estimate. The note in the printed command says so.

  The heart rate is checked first ([`sensor`](session.md#sensor)): an effort whose verdict is
  `unreliable` or `none` gives no value. The suggestion is the median over the efforts of the
  method used, rounded, valid from the newest one; `evidence` lists every effort with its value
  and method, `used` marking those in the median.
- **Threshold pace** (the pace one could hold for about an hour, as `threshold_pace_s_per_km` is
  defined): every maximal effort of 20 to 100 minutes: the efforts above, with the official time
  where the race has one, and the bests (`bests`) that [`predict`](#predict) keeps as maximal
  (within its envelope of the window's races and bests). Each is put on flat ground with the cost
  factor of its course where it has records, and carried to one hour with Riegel's exponent
  1.06: the distance for 3600 s is `d · (3600 / t)^(1/1.06)`. Trail results and courses with a
  cost factor above 1.05 give none (the cost model underestimates them, as in `predict`). The
  suggestion is the newest of these efforts (the faster of two on the same day), valid from its
  date, because a threshold should reflect current form; when it is more than 90 days old a note
  says so. The fastest of the window is shown as context (`fastest`, "fastest in the window").
- **FTP** (rides): 95 % of the best 20-minute power in the window, Coggan's 20-minute test,
  from the rides' per-second power (rides without power records count with Garmin's
  `maxAvgPower_1200`); never below the best hour (Allen & Coggan define FTP as the power held
  for about an hour): when the best 60 minutes reach 95 % of the best 20, the suggestion is the
  best hour (`best_60min`); without a 20-minute best, critical power from the 3 to 20 min bests
  (Monod & Scherrer). The confidence is `low` when the best 20 minutes look not all-out (short
  of what the shorter bests predict, a curve flat from 20 to 30 min, or an hour that close:
  this project's own plausibility checks), and for the critical-power value; the critical
  power is shown as the alternative, and Garmin's own cycling FTP beside it (`garmin_ftp`,
  "Garmin's estimate", never mixed in). The same function as
  [`power-curve`](sport.md#power-curve), which describes it.
- **CSS** (swims), critical swim speed (Wakayoshi et al. 1992, as swim coaches use it): from the
  fastest 200 m and 400 m of continuous freestyle in the pool swims of the window, read from
  `activity_lengths` (consecutive active lengths of freestyle or unknown stroke; a rest or
  another stroke ends a run; the pool length must divide the distance):
  `CSS per 100 m = (T400 - T200) / 2`. `same_session` says whether both came from one swim;
  bests from two different days are less sound than a test of both in one session
  (`confidence` `lower`), and a pair that does not look like two maximal efforts is `low`. The
  same function as [`css`](sport.md#css), which also takes a test.

`change` is the suggestion minus the value in force. A suggestion is evidence, not a verdict:
one race on a hot day, a course with a long climb or a heart-rate strap that slipped all move it.

## `race-review`

```sh
coach analysis race-review 2030-05-01          # the race on that date
coach analysis race-review 123456789 --json    # or the run's activity id
```

A race looked at afterwards, runs only. The race's records are read once; earlier races' one at a
time.

**Which race.** A date picks the race in `races` on that day (one with a linked run first) and
its run; without a linked run the run Garmin marks as a race (`eventType.typeKey` = `race`), else
the longest run that day. An activity id picks that run and the race linked to it, if any. The
time is the official (or reported) time where `coach races result` stored one, else the watch's
timer time (`time_source`); the distance is the race's `distance_km`, else the watch's.

**Pacing** (`pacing`). 1 km splits from the records, each with the cost factor of its terrain
(Minetti 2002, as in [`terrain`](#terrain) and [`predict`](#predict)). Where the official time
differs from the watch, the splits are scaled to it. Per split:

- `vs_even_s`: against even pace (the race time spread evenly over the distance);
- `vs_even_effort_s`: against even *effort*, the race time spread in proportion to distance times
  cost factor, so a split up a hill is allowed its extra seconds and a split down one is
  expected to be faster;
- `flat_pace_s_per_km`: the pace divided by the cost factor, what the effort would have been
  worth on the flat.

`flat_pace_cv_pct` is the coefficient of variation of the flat pace over the full splits (the
evenness of the effort), `fastest` and `slowest` the splits with the fastest and slowest flat
pace. The halves by distance get the same flat pace; the second half more than 2 % slower is a
`positive split`, more than 2 % faster a `negative split`, else `even` (`verdict`).

**Heart rate** (`heart_rate`), checked first ([`sensor`](session.md#sensor)): with `unreliable`
or no heart rate only the verdict is given. Else average and maximum, against the LTHR and the
maximum heart rate in force on race day, the mean of the last 20 minutes for races of 30 to
60 minutes (Friel's LTHR window, see [`thresholds-estimate`](#thresholds-estimate)), drift and
decoupling as in `coach analysis activity`.

**Prediction** (`prediction`): [`predict`](#predict) as it would have answered the day before:
inputs up to the day before the race, this race's own course, and the watch's lowest temperature
(it reads above the air, see [`heat`](#heat), so the heat allowance is if anything too large).
`result_vs_prediction_s` and `_pct` (positive: slower than predicted) and `within_range`.

**Earlier races** (`comparable`): races with status `done` before this one within 10 % of its
distance, the newest 10, with time, pace, the course cost factor of their run (from its records)
and the flat pace it implies. `own_history` places this race's pace among them,
`own_history_flat` its flat pace among theirs: a slower time on a hillier course can be the
better run.

**Recovery** (`recovery`): the nights after the race (wake dates from the next day, up to ten
nights or today) with overnight HRV and the lower edge of Garmin's balanced range of the same
night. `nights_below` counts the nights with data below the range before the first night back in
it (`back_on`). One to three nights below is common after a hard race; longer after a best
effort, a marathon, or with illness.

## `route find` and `route compare`

```sh
coach analysis route find 123456              # earlier runs on the same course
coach analysis route compare 111111 123456 --plot
```

`route find` scores other activities whose track lies near the reference: `coverage` is the
share of the reference track (sampled every 5 s) within about 40 m of the other track, and
`on_course` the share of the other track that lies on the reference (low when the other run is
much longer). Default minimum coverage 0.8.

`route compare A B` treats A's GPS track as the course. Each sample of B is projected onto the
nearest point of A's track within 40 m, searching only 100 m behind to 400 m ahead of B's
progress so far, so out-and-back courses and loops are followed in order; progress never
decreases. For each course distance x, the elapsed time at which each run first reached x gives
`time(x)`; the comparison covers the common part of the course and measures both times from
its start. `delta = time_B − time_A` (positive: B is behind). Stops are included because they
cost time; a stop counts in the section that starts where it happened. The output gives the
totals, heart rate and stopped time of both, a per-section table (`--step-m`, default 1 km)
with the course's ascent, both times, the difference and the cumulative difference, the climbs
on the course (from A's altitude) with both times, and the sections where B lost the most.

## `grades`

```sh
coach analysis grades out/race.gpx 123456 last           # a race course against two runs
coach analysis grades 123456@3-20.1 inbox/2030-03-04/route.gpx --labels Race,Planned --plot
coach analysis grades race.gpx 2030-05-01 --share --plot --json
```

How hilly is a course, and how does it climb? It answers questions such as "is the race course
hillier than my long-run loop?" or "which of my courses is most like the race?" from the
gradient of every 100 m piece, for one to four courses side by side. A course is an activity
(an id, a date or `last`, as everywhere) or a GPX file: a route from `coach route`, a file the
athlete sent, a race course from the organiser. `@FROM-TO` (km) cuts a course to a stretch;
either end may be left out (`last@5-`). The first course is the reference: every later one is
compared with it.

**Method.** Each course is cut into pieces of `--bin-m` (default 100 m) from the start of its
stretch; a last piece shorter than half a piece is dropped. The altitude at a piece's edge is
the altitude where the distance first reaches that edge, so standing still and watch pauses
create no piece and no gradient. Gradient = altitude change over the piece / its length, rounded
to 0.1 % before it is classed, so a piece shown as 5.0 % counts as steep.

- **Activities** use the watch's distance and its altitude smoothed like everywhere in the
  analysis (centred mean over 15 samples, about 45 m at running pace).
- **GPX files** have positions and elevation but no per-second samples. The distance is the
  path length along the positions (repeated points dropped). The elevation is resampled every
  10 m along that distance and smoothed with a centred mean over 70 m, narrowing near both
  ends so the window stays centred (a straight slope stays straight to the last point). Points
  in a file are spaced by distance, often unevenly (a router puts few points on a straight
  road), so the smoothing works on distance, not on point counts. A route's elevation usually
  comes from a terrain model sampled every 30 m or so, which arrives as small steps and spikes
  at bridges and embankments; 70 m removes those without flattening a 100 m ramp much, is about
  the distance the watch's 15 s cover, and is the window `coach route` uses for its ascent, so
  both commands see a file the same way. A file without elevation is refused; points without
  elevation inside a file are interpolated and counted in the output.

The output names each course's elevation source. When both kinds are compared it adds a note:
watch altitude (barometric, smooth, drifting with the weather) and a terrain model (misses
short ramps, steps at bridges) differ in detail, so compare the bands and classes, not single
pieces, and expect a few percent of difference in ascent from that alone.

**Numbers per course.**

- Ascent and descent summed over the pieces. Ups and downs inside one piece cancel, so this is
  lower than the watch's own total, which an activity also shows (Garmin's figure for the whole
  activity, even when a stretch was asked for). Ascent per km is the sum over the length.
- Five **bands**, in km and in % of the course's length (courses differ in length): steep
  down (≤ −`--steep-pct`), gentle down, flat (below `--flat-pct` either way), gentle up, steep
  up (≥ `--steep-pct`); defaults 1 % and 5 %. Uphill km = gentle up + steep up.
- **Classes** `--class-pct` wide (default 2 %), centred on 0, ±2, ±4 …: the class around 0 is
  −1 to +1, the flat band. A gradient of exactly +1 % belongs to the class above, −1 % to the
  one below, symmetrically. The outermost classes collect everything beyond `--class-limit`
  minus half a class (with the defaults: from 9 % either way). The text leaves out empty outer
  classes; JSON has all of them.
- The **steepest piece** up and down with its km.
- **Climbs.** The altitude at the piece edges is cut at its turning points with the zigzag of
  `activity` (`thresy.analysis.activity.turning_points`), but with 5 m instead of 10 m: a climb
  ends once the altitude has fallen 5 m below its top, so a short dip does not split a long
  climb while the small rollers this command should tell apart stay separate. Pieces below the
  flat limit at either end are trimmed off. A climb counts with at least `--min-climb-m`
  (default 10 m) gain and an average gradient of at least the flat limit. Listed: km from and
  to, length, gain, average gradient and steepest piece; the text shows the `--climbs`
  (default 5) largest by gain, in course order; `climbs_found` counts all.
- **Steep stretches**: runs of consecutive steep pieces, up and down, with km, length, average
  and steepest piece. Those shorter than 500 m are the **short steep ramps**.

**Likeness of two courses** is the overlap of their distributions of distance over the classes,
each as a share of its own length: the sum over the classes of the smaller of the two shares,
0 to 100 %. 100 % means the same mix of gradients (not the same order along the course); 0 %
means no class holds distance of both, as between a course that only climbs and one that only
descends. It depends on the class width: with narrow classes, two courses at 2.9 % and 3.1 %
can fall into different classes.

**Words.** Ahead of the numbers, one line per course and one per later course against the
first, built with fixed thresholds (also in `--help` and in `thresy.analysis.grades`):

- hilliness from ascent per km over the pieces: `flat` below 5 m, `gently rolling` from 5,
  `hilly` from 12, `very hilly` from 25 (the words and limits of `coach route`, which computes
  its ascent with a dead band instead, so a course near a limit can get the next lower word
  here);
- the uphill km: `all of it gentle`, `mostly gentle` when under 25 % of them are steep,
  `partly steep` from 25 %, `mostly steep` from 50 %, `all of it steep`, with both km;
- the short steep ramps, never as a bare count: their number together with the km they add up
  to, their average gradient (the gain of all of them over their total length) and the range
  of the single ramps' gradients, then their positions (`9 short steep ramps (each under
  0.5 km): 1.3 km in all at 5.7 % on average (5.5 to 6.0 % each), at km …`). A count alone
  misleads: many single steep pieces can outnumber a few long, steeper ramps that amount to
  more steep running. Longer steep stretches get km, length and gradient;
- the climbs: `mostly long` when climbs of 1 km or more hold at least half of all the climbs'
  gain, `mostly short` when climbs under 0.5 km do, otherwise `of mixed length`; `steep` when
  those climbs average the steep limit or more, else `gentle`;
- against the first course: `more` or `less climbing per km` when the larger value is at least
  1.25 times the smaller and 2 m/km more, otherwise `about as much`; steep uphill in km
  (`more` or `less` from 0.2 km) and as a share of the distance (from 2 points): one word when
  both agree (`less steep uphill (2.0 vs 3.0 km, 10 vs 14 % of the distance)`), both when they
  do not, as for a short course with less steep running in total but more of its distance
  steep (`less steep uphill in total (0.6 vs 1.0 km) but more as a share of the distance (20
  vs 10 %)`); then the short steep ramps of both as km and average gradient (`in short steep
  ramps 1.3 km at 5.7 % vs 2.4 km at 9.0 %`), not their number; the likeness, `very alike`
  from 85 %, `alike` from 70 %, `partly alike` from 50 %, else `different`.

JSON has everything, including the gradient of every piece (`piece_from_km`,
`piece_grade_pct`) and the likeness of every pair.

The plot shows one panel per course with a bar per piece (gradient along the course km; every
panel the same gradient range and the same km per inch; steep gradients shaded), and below them
the distance per class, the courses side by side in the same colours. `--share` shows that
panel in % of each course's length, which compares courses of different length fairly.

The functions work on distance and altitude arrays (`grades.cut`, `grades.measure`,
`grades.compare`), so other code can measure a course it has in hand, such as a planned route.

## `segments`

```sh
coach analysis segments import private/segments.toml
coach analysis segments list
coach analysis segments history hill --plot
coach analysis segments history hill --hr-band 145-155 --since 2030-01-01
coach analysis segments match --last
```

A segment is a start and an end point; definitions belong to the athlete and live in the
database, loaded from a file kept out of git. TOML:

```toml
[[segments]]
key = "hill"                 # used on the command line
name = "Hill from the bridge"
start = [10.0001, 20.0001]   # lat, lon (made-up example)
end = [10.0101, 20.0021]
tol_m = 30                   # how close a track must pass the points (default 30)
dist_min_m = 800             # accepted effort distance, exclusive (optional)
dist_max_m = 1200
max_s = 1800                 # end must be reached within this time (default 1800)
uphill = true                # must end higher than it starts (default true)
```

JSON works as well (a list of such objects, or `{"segments": [...]}`). Re-importing a changed
definition clears that segment's cached efforts.

Matching is the old bot's matcher applied to database records: an effort starts at the last
sample within `tol_m` of the start point before the first sample within `tol_m` of the end
point, reached within `max_s`; it counts when its distance lies strictly between the limits,
it lasts more than 30 s and, for uphill segments, ends higher than it starts. Distances to the
points use an equirectangular approximation; durations are wall-clock time.

`history` lists every effort with date, time, distance, net gain, pace, average and maximum
heart rate, heart rate over the last 60 s, metres per heartbeat (distance / (average HR ×
minutes)) and **pace at heart rate**: a line pace = a + b · HR is fitted over all efforts
(needs at least 5 efforts spanning 8 bpm, and b < 0), and each effort's pace is moved along
that slope to a common heart rate (`--at-hr`, default the median). This answers "am I faster
at the same heart rate than last year?" when efforts were run at different intensities; a
heart-rate band (`--hr-band`) is the fit-free alternative. Also the best effort and a per-year
summary. The plot shows segment time over date (colour = average heart rate) and average heart
rate against pace, coloured by year.

Efforts are cached in `segment_efforts`. Candidates are found with one bounding-box query
(activities with records near both points); activities with cached efforts are not scanned
again unless `--refresh` is given (`--no-cache` neither reads nor writes the cache). On a
read-only connection the efforts are computed and the output says `cache read-only`.

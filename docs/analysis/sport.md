# Sport-specific evaluations

Evaluations that only make sense for one sport family: power, climbing and cadence on the bike,
lengths, strokes and critical swim speed in the pool, finger strength on the hangboard. They live in
`thresy.analysis.commands.sport`, registered with `group="sport"` and the family they cover;
`coach analysis catalog --group sport` lists them with the questions they answer. The
evaluations of the other groups state in the catalog which families they support
(`coach analysis catalog --sport swim`).

Conventions shared by every command (selecting an activity, output, plots, times) and the
catalog of all evaluations: [docs/analysis.md](../analysis.md).

Units follow `thresy.sports`: power in W, ride speed in km/h, swim pace per 100 m
(`pace_s_per_100m`), cadence and stroke rate per minute (`_rpm`). Every command says so and exits
0 when the data it needs is missing (no ride with records, no power, no cadence, no pool
lengths); a bad option exits 2, and so does an activity of another sport (`swim 123` for a ride).

**Selecting a ride or a swim.** The commands that read one activity take an id, `last`, or a
date (`YYYY-MM-DD`: that day's longest of the sport). Without one they take the newest ride with
per-second data (`ride-climbs`, `cadence`) or the newest pool swim with lengths (`swim`).

**Indoor or outdoor** (`thresy.analysis.ride_common`): a ride is indoor when its Garmin type is
`indoor_cycling`, `virtual_ride` or `indoor_hand_cycling`, or when it has per-second data
without a single GPS position (a trainer or rollers recorded as an ordinary ride). An outdoor
ride recorded with GPS switched off therefore counts as indoor.

**Weight.** W/kg uses the `weight_kg` stored with `coach athlete thresholds set weight_kg 72
--from 2030-01-01` that is in force on the day of the effort; without one, Garmin's weigh-in
nearest to that day within 30 days ([`body_weight`](../garmin-views.md#body_weight)), named as
such ("weight 72 kg (Garmin weigh-in 2030-06-01)", `source` `garmin_weigh_in` with its `date`).
The stored value wins. Without either the W/kg values are left out (`w_per_kg` is null).

## `power-curve`

```sh
coach analysis power-curve                         # the last 90 days
coach analysis power-curve --days 365 --compare-last-season
coach analysis power-curve --since 2030-04-01 --until 2030-06-30
```

**Mean-maximal power** (MMP): for 5 s, 15 s, 30 s, 1, 2, 5, 10, 20, 30 and 60 min, the highest
average power any ride of the period held for that long, with its ride, date, `setting`
(indoor or outdoor) and W/kg; in JSON also the best indoors and the best outdoors apart
(`indoor_best`, `outdoor_best`). Inside one ride it is the rolling best of
[`bests --activity`](fitness.md#bests): power integrated over timer time (a sample's power holds
until the next sample; a gap of more than 10 s is a watch pause and counts as no time; missing
power counts as 0, as coasting does), the largest mean over any window of the duration. Of equal
bests the earlier ride wins.

A ride counts from its records when at least half of its samples have power. A ride without such
records (imported from summaries only) counts with Garmin's own bests from its summary
(`maxAvgPower_<s>`) at the durations Garmin reports; `source` (`records` or `garmin`) says which,
and `rides_by_source` counts them.

`--compare-last-season` adds the same dates a year earlier (`last_season` per duration, with
`vs_last_season_w` and `vs_last_season_pct`, and that period's FTP estimate).

**Critical power** (Monod & Scherrer 1965; for cycling Moritani et al. 1981): the work a maximal
effort can do grows linearly with its duration, `W = W' + CP · t`. A least-squares line through
the bests of 3, 5, 7, 10, 15 and 20 min as work against time gives CP (the slope, W) and W'
(the intercept, kJ), with `r2`; it needs 3 of them. A W' of zero or less means the bests do not
fall with duration as maximal efforts do (one steady ride set them all): then there is no CP.

**FTP estimate** (`ftp`), the same function as
[`thresholds-estimate --sport ride`](fitness.md#thresholds-estimate), so the two always agree for
the same window. Allen & Coggan (*Training and Racing with a Power Meter*) define FTP as the
highest power a rider can hold for about an hour; the 20-minute test estimates it.

- `coggan_95pct_20min`: 95 % of the best 20-minute power (Allen & Coggan's 20-minute test). It
  needs a maximal effort of 20 minutes or more, so the confidence is `normal` only when the best
  20 minutes look all-out. It is `low` (the FTP is then too low; a 20-minute test settles it)
  when
  - the best 20 minutes fall below 90 % of the 20-minute power that CP and W' fitted to the 3
    to 15 min bests predict (`max_effort_check`), or
  - the curve is flat from 20 to 30 minutes: the best 30 minutes are within 2 % of the best 20
    (`curve_check.flat_20_30`), or
  - the best hour comes close, as below (`curve_check.hour_above_coggan`).

  With fewer than three shorter bests and a falling curve the confidence stays `normal`.
- `best_60min`: **never below the best hour.** A power ridden for an hour is a lower bound of
  the FTP. When the best 60 minutes are at least 95 % of the best 20 (so at least what 95 % of
  the 20 minutes gives), the 20 minutes were not all-out: the estimate is the best hour itself
  ("the best hour, at least"), confidence `low`, and the true FTP is probably higher.
- `critical_power`: without a 20-minute best, CP from the 3 to 20 min bests, confidence `low`
  (the model is extrapolated; a 20-minute test settles it).
- `critical_power` (the fit of all 3 to 20 min bests) is always shown next to it as the
  alternative; CP tends to lie a little above the FTP.

The 90 %, 2 % and 95 % limits are this project's own plausibility checks, not published rules.
`curve_check` gives the 30- and 60-minute bests and their shares of the best 20.

The value in force (`current`) and the command that would store the estimate (`command`, with
`--source estimate`) come with it. **Nothing is stored.**

**Garmin's FTP** (`garmin_ftp`, null when none): Garmin's own cycling FTP from
[`garmin_thresholds`](../garmin-views.md#garmin_thresholds), the newest dated on or before the
period's last day, with its `date`, `stale` (Garmin's own flag) and `vs_estimate_pct` (against
thresy's estimate). It is Garmin's estimate by its own model, shown beside thresy's and never
mixed into it, as [`predict`](fitness.md#predict) shows Garmin's prediction.

## `ride-climbs`

```sh
coach analysis ride-climbs                          # the last ride with records
coach analysis ride-climbs 123456789 --min-gain 50
```

The climbs of one ride, found as [`activity`](session.md#activity) finds them: the smoothed
altitude cut at its turning points, at least `--min-gain` metres of net gain (default 25) at an
average grade of 2 % or more. Per climb: start and end km, distance, gain, grade, timer time,
km/h, and

- **VAM** (*velocità ascensionale media*, the climbing rate Michele Ferrari made common among
  cyclists): gain / timer time in metres per hour;
- **average power** over the climb's moving samples (coasting counts as 0, missing samples are
  left out; none when fewer than half have power), **W/kg** with the weight in force on the day,
  and the share of the FTP in force (`ftp_pct`) when one is stored;
- average and maximum heart rate, and the average cadence while pedalling.

Without altitude there are no climbs; without power the climbs keep VAM and heart rate (a note
says so).

## `cadence`

```sh
coach analysis cadence                              # the last ride with records
coach analysis cadence 123456789
coach analysis cadence --days 28                    # every ride of the last 28 days
```

Pedalling cadence of one ride, or of every ride with records in a period (`--days`, or `--since`
and `--until`; not both an activity and a period). From the per-second records, each standing
for the timer time to the next one (0 at a pause), summed in SQL:

- **pedalling**: samples with a cadence above 0 rpm; **coasting**: samples without cadence while
  moving at 1 m/s or faster (on a trainer without speed nothing is coasting). A ride without a
  single cadence above 0 has no cadence sensor and is left out (`rides_without_cadence`);
- **bands**: the pedalling time below 60, 60-69, 70-79, 80-89, 90-99, 100-109 and 110 rpm or
  more, with its share, the time-weighted mean and the band holding the median;
- **cadence against power** (`by_power`): the pedalling samples with power in the power zones of
  the FTP in force on the ride's day (on the period's last day), Coggan's seven (`power_model`
  `pct_ftp`, see [Thresholds and zones](../analysis.md#thresholds-and-zones)), else in bands of
  50 W (`watts`); per zone the time and the mean cadence. Riders usually pedal faster as power
  rises; a cadence that stays low at high power means grinding.

`ride_list` gives each ride's mean cadence and coasting share.

## `indoor-outdoor`

```sh
coach analysis indoor-outdoor                       # the last 365 days
coach analysis indoor-outdoor --since 2029-10-01
```

Power per heartbeat (W per bpm) of steady rides indoors against outdoors. The rides and the
value are those of [`efficiency --sport ride`](fitness.md#efficiency): steady aerobic rides of 20
minutes or more, average heart rate under the cap (from the LTHR or the maximum heart rate in
force), at most 10 % of the time in Garmin's zones 4 and 5; the value is the normalized power
where Garmin has it (else the average power) over the average heart rate, from the summaries.

Per side: the number of rides `n`, the median W per bpm with its 10-90 % range, and the median
power and heart rate, so a difference that comes from riding harder on one side shows.
`indoor_vs_outdoor_pct` is the indoor median against the outdoor one; with fewer than three
rides on a side it is still given but `few` is true. Indoors the heart rate usually runs a few
beats higher at the same power (no airflow cools the rider), so a lower value indoors is common
and no loss of form.

## `swim`

```sh
coach analysis swim                                 # the last pool swim with lengths
coach analysis swim 123456789
```

One pool swim from its lengths (`activity_lengths`: each length from the FIT file, `active` or
`idle`, with stroke, stroke count and timer time); per-second records are not used.

- **Per length**: stroke, time, pace per 100 m (time / pool length · 100), strokes, **SWOLF**
  (the length's time in seconds plus its strokes, as Garmin counts it; none without a stroke
  count) and the stroke rate in strokes per minute (the file's, else strokes / time · 60). An
  `idle` length is a rest.
- **Sets**: consecutive active lengths between rests, with their lengths, distance, time, pace,
  stroke (`mixed` when it changes), mean SWOLF, strokes and stroke rate, and the rest after them.
- **Totals**: distance, swim and rest time, pace, SWOLF and stroke rate, and the same per stroke
  (`by_stroke`); Garmin's own average SWOLF for comparison (`garmin_avg_swolf`).
- **Drift**: the active lengths of the session's main stroke (the one with the most lengths) in
  order, split into a first and a second half; the median pace and SWOLF of each half and the
  change (positive: slower, or a higher SWOLF). It needs 4 lengths. Sets of different intent
  (an easy warm-up, a hard main set) move it as much as fatigue does, so read it with the sets.

The pool length is the summary's, else the median of speed · time over the active lengths. An
open-water swim has no lengths: [`activity`](session.md#activity) covers it.

## `swim-trend`

```sh
coach analysis swim-trend                           # freestyle, the last 365 days
coach analysis swim-trend --stroke backstroke --days 730
```

Pace, SWOLF, strokes per length and stroke rate of **steady sets** of one stroke over months.
A steady set is a run of consecutive active lengths of the stroke (for freestyle, lengths
without a stroke count with it; a rest or another stroke ends the run) of at least 4 lengths and
100 m, whose length times vary by at most 10 % (coefficient of variation): swum through at an
even pace, not drills or sprints with easy lengths between. Per set: pace per 100 m, SWOLF,
strokes per length, distance per stroke (`dps_m`, pool length / strokes) and stroke rate.

SWOLF and stroke counts depend on the pool length, so the months and the trend use the pool
length with the most sets (`pool_length_m`); sets in other pools are counted in `pools`.

- **months**: the medians of each month's sets;
- **trend**: the Theil-Sen slope of each measure against the date (robust to single odd sets),
  per month and as a percent of the median; it needs 6 sets over at least two months. Pace and
  SWOLF are better when lower; under 0.5 % per month is `flat`;
- **latest**: the newest set against every set of the period (rank and percentile).

## `css`

```sh
coach analysis css                                  # from the bests of the last 365 days
coach analysis css --test400 123456789 --test200 123456789
coach analysis css --t400 6:40 --t200 3:10
```

**Critical swim speed**: critical speed is the slope of the line of distance against time of
maximal efforts, the swimming form of critical power (Wakayoshi et al. 1992). With a 400 m and a
200 m, as swim coaches test it: `CSS = (400 - 200) / (T400 - T200)` in m/s, or as a pace
`(T400 - T200) / 2` per 100 m.

The two times come from

- a **test**: `--t400` and `--t200` (m:ss or seconds), or `--test400 ID` and `--test200 ID`
  (the fastest continuous 400 m and 200 m of freestyle in that swim's lengths; one swim may hold
  both). A time and a swim can be mixed; each distance needs exactly one of the two;
- otherwise the **bests**: the fastest continuous 400 m and 200 m freestyle in the pool swims of
  the window (`--days`, default 365), as
  [`thresholds-estimate --sport swim`](fitness.md#thresholds-estimate) finds them (the same
  function). A continuous effort is consecutive active lengths of freestyle or unknown stroke; a
  rest or another stroke ends it; the pool length must divide the distance.

**Confidence**: `normal` for a test and for bests from one session; `lower` for bests from two
sessions (a test of both on one day is sounder); `low` when the pair does not look like two
maximal efforts: the 400 m took no more than twice the 200 m (the 200 m was not faster per
100 m, so the CSS comes out too fast), the 400 m took more than 2.4 times the 200 m (was the
400 m all-out?), or the 200 m lies inside the 400 m of the same swim. The ratio limits are this
project's plausibility check, not a published rule; most swimmers' 400 m takes about 2.05 to 2.2
times their 200 m.

The result (`css`) has the shape of a `thresholds-estimate` suggestion: value, text, evidence,
the value in force and the command that would store it (`--source manual` for a test,
`--source estimate` for the bests). **Nothing is stored.**

## `finger-strength`

```sh
coach analysis finger-strength                       # tests, calibration, 12 weeks of volume
coach analysis finger-strength --weeks 8 --scale v
```

The athlete's finger strength over time, from the hangs logged with `coach hangboard test` and
`coach hangboard log` (table `hangboard_sets`; the model, the tests and the calibration are
defined in [docs/hangboard.md](../hangboard.md)). Nothing derived is stored: every number is
computed from the logged hangs each time.

- **Tests.** Every reference test (a `test` row on one of its board's test grips: four
  fingers, half crimp or open hand, the test's hands) with its raw result (seconds, added
  weight or assistance, body weight), the total load in % of body weight, **S20** (the
  two-arm 10 s maximum on a 20 mm edge, half crimp, % of body weight) and the grade it
  suggests in `--scale` (font, v, french, uiaa or yds; approximate, about ±3 grades). On a day
  with several tests the best counts (`counts`), and only it carries the change against the
  previous test day (`change_previous_pct`, in points of S20) and the first
  (`change_first_pct`).
- **Latest.** The newest test day's S20, its grade with the fit's residual SD in IRCRA steps
  (`grade_sd_ircra`), and its change against the previous and the first test.
- **Retest.** Days since the last test; a retest is `due` once the last test is more than
  `s20_max_age_days` (42) old, the age beyond which `coach hangboard plan` refuses to plan.
- **Calibration.** Per board, grip and hands: the model's load factor (`prior`), the
  athlete's `personal` factor, the number of `efforts` behind it, their mean (`observed`) and
  the efforts with no test within 42 days (`without_test`, not used). Only `test` efforts on
  other grips and `max` efforts that are not repeaters calibrate; see
  [docs/hangboard.md](../hangboard.md#calibration).
- **Volume.** Per week (Monday first) of the last `--weeks` (default 12): sessions (logged
  sessions or activities with hangs), sets, hangs and time under tension (every hang's
  seconds), plus the tests among them.
- **Plan.** The planned hangboard workouts (kind `hangboard`) from the first week shown on,
  future ones included: `done` (status done, or hangs logged with `--planned`), `skipped`,
  `missed` (their day has passed and they are neither) and `to_come`.

Without any logged hang it says so and exits 0.

## Sources

- Allen H, Coggan A. *Training and Racing with a Power Meter*. VeloPress (2nd ed. 2010): FTP
  from 95 % of a 20-minute test; the power zones.
- Monod H, Scherrer J. The work capacity of a synergic muscular group. *Ergonomics*
  1965;8:329-338: the critical-power model.
- Moritani T, Nagata A, deVries HA, Muro M. Critical power as a measure of physical work
  capacity and anaerobic threshold. *Ergonomics* 1981;24:339-350: critical power in cycling.
- Wakayoshi K, Yoshida T, Udo M, et al. A simple method for determining critical speed as
  swimming fatigue threshold in competitive swimming. *Int J Sports Med* 1992;13:367-371; and
  Wakayoshi K, Ikuta K, Yoshida T, et al. Determination and validity of critical velocity as an
  index of swimming performance in the competitive swimmer. *Eur J Appl Physiol* 1992;64:153-157:
  critical swim speed.
- Ferrari M: VAM (*velocità ascensionale media*), the climbing rate in metres per hour.
- Finger strength, S20, the grades and the calibration: the sources in
  [docs/hangboard.md](../hangboard.md#sources).

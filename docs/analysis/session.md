# Session evaluations

One session in detail, or sessions of the same kind compared: how a run went (splits, halves,
heart-rate drift, climbs, stops), its laps, its course minute by minute, chosen stretches and
steady blocks, time in zones and load, the reps of an interval session, how reps of the same
kind developed over months, comparable sessions side by side, and whether the heart rate of an
activity can be trusted. The commands live in `thresy.analysis.commands.session`;
`coach analysis catalog --group session` lists them with the questions they answer.

Every evaluation here is sport-aware: the activity's family (`activities.sport`) decides
whether speed is shown as pace per km (runs, walks), km/h (rides, skiing, paddling), pace per
100 m (swims) or per 500 m (rowing), with the JSON key `output.speed_fields` gives
(`pace_s_per_km`, `speed_kmh`, `pace_s_per_100m`, `pace_s_per_500m`, plus `speed_text` and
`speed_mps`), and whether cadence is in steps per minute (`cadence_spm`) or revolutions or
strokes per minute (`cadence_rpm`: rides, swims, rowing, paddling, from
`activity_records.cadence_rpm`).

## Stretches and positions

Several commands aggregate a stretch of an activity (a lap, a bin, a chosen range, a half of
a block) the same way (`thresy.analysis.session_common.Track.span`), from its first to its last
sample:

- **time** is timer time between the two samples, **distance** the distance between them, and
  speed (pace) is distance / timer time, so standing still inside the stretch slows it;
- **heart rate**, **breathing rate**, **temperature** and **altitude** are means over the
  samples, maximum heart rate their maximum;
- **cadence** and **power** are means over the samples at 1 m/s or faster (over every sample
  when the activity has no speed at all, as on a trainer); cadence leaves zeros out, power keeps
  them (coasting);
- **ascent** and **descent** come from the altitude smoothed over 15 samples with a 1 m dead
  band, as in [`activity`](#activity);
- **stopped** is the paused and standing time inside.

Positions in an activity (`--from`/`--to` of `timeline`, the ranges of `stretch` and `drift`)
are written in one of three forms, told apart by their colons:

| form | example | meaning |
| --- | --- | --- |
| `HH:MM:SS` (two colons) | `10:05:00` | local clock time, in the activity's own time zone; past midnight counts as the next day |
| `m:ss` (one colon) | `12:30`, `75:00` | timer time since the start (watch pauses excluded); minutes may exceed 59, so 1 h 15 min is `75:00` |
| a number, `km` optional | `3.2`, `3.2km` | distance in km |

A position is the first moment the activity reaches it. A range `ID@FROM-TO` names the
activity (an id, `last` or a date) and two positions; it runs from the first sample at or after
FROM to the last sample at or before TO. A position the activity does not reach is an error that
names the activity's own range.

Conventions shared by every command (selecting an activity, output, plots, times) and the
catalog of all evaluations: [docs/analysis.md](../analysis.md).

## `activity`

```sh
coach analysis activity                      # the last run
coach analysis activity 2030-05-01 --plot
coach analysis activity 123456 --split-m 500 --min-climb-m 15 --descents --json
```

- **Splits** every `--split-m` metres (default 1000 for a run; other sports below). Time is
  timer time between the moments the distance was first reached (so splits add up to the
  total), pace from that time, average and maximum heart rate, ascent and descent, cadence, and
  time stopped inside the split (standing or paused).
- **Ascent and descent** use the altitude smoothed with a centred mean over 15 samples and a
  1 m dead band: a change counts once the altitude has moved 1 m from the last counted point.
  On barometric data this lands within a few metres of Garmin's own figure.
- **Halves** split the run at half the distance and compare pace, heart rate and ascent.
- **Heart-rate drift.** The first 10 minutes of timer time are skipped (warm-up); the moving
  samples after that are split into two halves of equal timer time. For each half: mean heart
  rate, pace (distance / timer time) and the efficiency factor EF = speed in m/min divided by
  heart rate (metres per beat). `drift_bpm` = HR(second) − HR(first); `decoupling_pct`
  = (EF₁ − EF₂) / EF₁ × 100 (Pa:HR). Below about 5 % the pace was held without the heart rate
  creeping up. Needs at least 20 minutes after the skipped warm-up.
- **Climbs** come from the smoothed altitude cut at its turning points (a zigzag with 10 m
  hysteresis: a climb ends once the altitude has fallen 10 m below its highest point). A climb
  starts at the last sample within 0.5 m of its lowest point (so a flat approach is not part
  of it) and ends at the first sample of its top. Listed are climbs with at least
  `--min-climb-m` (default 25 m) net gain and 2 % average grade, with distance, gain, grade,
  time, pace, VAM (metres climbed per hour), heart rate and power. `--descents` adds descents.
- **Stops**: total paused time (gaps between records) and standing time; stops of 20 s or more
  are listed with their position and local time.

The plot shows pace, heart rate, altitude and cadence over distance with the climbs shaded.

**Other sports** (an id of another sport, or `--all-types`). A run's output is exactly the one
above. Other families get the same sections with additions, and `sport` in the JSON:

- the split length defaults by sport: 1 km for runs, walks, skiing and paddling, 5 km for rides,
  500 m for rowing; `--split-m` overrides it;

- every family with a speed: `speed_text` and the sport's speed key (`speed_kmh` for rides,
  skiing and paddling, `pace_s_per_500m` for rowing) in the totals, splits, halves and climbs;
  the text shows speed instead of pace;
- rides, rowing and paddling: `cadence_rpm` instead of `cadence_spm` in the totals and splits
  (mean of the moving samples above 0 rpm);
- power, where the records or Garmin's summary have it: `power` with `avg_power_w`, `np_w`
  (Garmin's `norm_power_w`, else Coggan's NP from the records, see [`effort`](#effort);
  `np_source`), `intensity_factor` and `tss` (Garmin's when the summary has them, else from a
  stored `ftp_w` for the sport; `if_tss_source` says `garmin` or `ftp`), `ftp_w` with its
  source, and `variability_index` = NP / average power; the drift adds `pw_hr_pct`, Pw:HR over
  the same halves (EF = mean power / mean heart rate);
- walks and hikes: `vertical` with `ascent_m_per_h` and `descent_m_per_h` over the moving time,
  and `vertical_m_per_h` (ascent per hour of the split's timer time) per split. The drift keeps
  the heart rate of the two halves (`drift_bpm`) but leaves out Pa:HR and Pw:HR
  (`decoupling_pct` is null, `decoupling_note` says why): on a hike the terrain sets the pace,
  not the effort, so a pace-to-heart-rate ratio measures the mountain;
- swims: no splits yet (a later package analyses lengths); `swim` holds the summary (distance,
  time, moving time), the pace per 100 m over the active lengths (active lengths × pool length /
  their time; from distance / moving time without lengths, `pace_basis` says which), the pool
  length, the count of `lengths` (`active`, `rest`, by stroke) with Garmin's `active_lengths`
  beside it, SWOLF, stroke rate, strokes per length and heart rate. A swim given by id needs no
  per-second data.

The plot follows the family, over distance: pace per km for walks and hikes, km/h for rides,
skiing and paddling, pace per 500 m for rowing (no speed panel for sports shown by time only),
then heart rate, power where the records have it, altitude, and cadence in steps or in
revolutions and strokes per minute. Swims have no plot: with `--plot`, `plot` is null and
`plot_note` (also in the text) says that the summary has the lengths.

## `laps`

```sh
coach analysis laps 123456
coach analysis laps --last --json
coach analysis laps 2030-05-01 --all-types
```

One row per lap of `activity_laps`, as the watch recorded it:

- `start_local` (from the lap's start), `time_s` (the lap's timer time), `elapsed_s`, `dist_m`,
  speed from distance / timer time (the lap's `avg_speed_mps` when that cannot be computed);
- `avg_hr`, `max_hr`, `power_w` (average), `temp_c` (average) and the cadence
  (`avg_cadence_spm`, or `avg_cadence_rpm` for rides, swims, rowing and paddling) from the lap
  row; where the lap row has no value, from the records inside the lap (see
  [Stretches and positions](#stretches-and-positions));
- `hr_last60`: mean heart rate over the last 60 s of timer time of the lap (the whole lap when
  it is shorter), from the records;
- `ascent_m` and `descent_m` from the records (smoothed altitude, 1 m dead band), with
  Garmin's lap figures as `garmin_ascent_m` and `garmin_descent_m`;
- `resp_rate` (mean breathing rate of the records), `intensity` (`active`, `rest`, `warmup`,
  `cooldown`, `recovery`, `interval`), `wkt_step` (the workout step, when the session followed
  a workout) and `trigger` (what ended the lap: `manual` is the lap button, `distance`/`time`
  auto-lap, `session_end`).

`summary` counts the laps, adds up their time and distance and gives the overall speed, the
number of laps with a workout step and the number ended by the lap button. A lap starts at its
`start_utc` and ends where the next one starts.

## `timeline`

```sh
coach analysis timeline 123456                       # 60 s bins of timer time
coach analysis timeline 123456 --bin 250m            # 250 m bins
coach analysis timeline 123456 --from 10:05:00 --to 10:35:00 --bin 30s
coach analysis timeline 123456 --from 3.2 --to 8 --by distance --bin 1km
```

The activity (or the part from `--from` to `--to`, see
[Stretches and positions](#stretches-and-positions)) cut into bins of `--bin` timer time or
distance, from the start of the part; the last bin ends at the end of the part and may be
shorter. `--bin` takes `60s`, `90` (seconds), `2min`, `250m` or `1km`; without `--by` its unit
decides (a plain number is seconds), and a unit that contradicts `--by` is refused. Defaults:
60 s, or 250 m with `--by distance`. At most 600 bins.

Per bin (`bins`): `start_local`, `timer_start_s`, `start_km`, `from_start_s` and
`from_start_km` (since the start of the part), time, distance, speed, `avg_hr`, `max_hr`,
cadence, `power_w`, `alt_m` (mean altitude), `ascent_m`, `descent_m`, `temp_c` and `resp_rate`
(breathing rate), aggregated as in [Stretches and positions](#stretches-and-positions).
`part` describes the chosen part.

## `stretch`

```sh
coach analysis stretch 123456@3.2-5.0 123999@3.2-5.0
coach analysis stretch 123456@10:05:00-10:25:00 123456@10:40:00-11:00:00
coach analysis stretch last@5:00-25:00 --json
```

Chosen stretches side by side, from one activity or several (at most 12). Each RANGE is
`ID@FROM-TO` as in [Stretches and positions](#stretches-and-positions). Per stretch
(`stretches`): the range, activity, date, sport, local start and end, km from and to, timer
time, elapsed time, distance, speed, average and maximum heart rate, power, cadence, ascent and
descent, breathing rate, temperature and stopped time. The text prints one column per stretch.
Records are read one activity at a time.

## `drift`

```sh
coach analysis drift 123456@10:05:00-10:45:00
coach analysis drift 123456@10:05:00-10:45:00 123999@09:40:00-10:20:00 --plot
coach analysis drift 123456@2-10 --skip-s 300
```

Did heart rate and breathing drift within a steady effort? A BLOCK is `ID@FROM-TO`, usually a
local clock range (km and timer forms work too); blocks may come from different activities, such
as the same course repeated (at most 8). [`activity`](#activity) reports decoupling over a whole
run after a 10-minute warm-up; `drift` is for chosen blocks.

- **Samples.** Paused gaps and standing samples (below 0.5 m/s) are left out of every number,
  so a stop at a crossing neither lowers the heart rate nor slows the pace. Each kept sample
  stands for the time and distance to the next sample; speed is their sum of distance / sum of
  time (moving speed). Without any speed in the activity every sample counts.
- **Whole block** (`whole`): moving time, distance, speed, mean heart rate, breathing rate and
  power, ascent, and the efficiency factors.
- **Halves.** The first `--skip-s` seconds of timer time (default 120: the heart rate is still
  rising after a change of effort) are skipped and the rest is split at its timer midpoint into
  `first` and `second`. Each half needs 60 s of moving time.
- **Change** (`change`, second minus first): `hr_bpm`, `resp_rate` (breaths per minute),
  `power_w`, and `pace_change_s_per_km` (or `speed_change_kmh`, `pace_change_s_per_100m`,
  `pace_change_s_per_500m` as the sport shows speed). A positive pace change is slower.
- **Decoupling.** EF = speed in m/min / heart rate (`ef_pace`, Pa:HR) or mean power / heart rate
  (`ef_power`, Pw:HR); decoupling = (EF₁ − EF₂) / EF₁ × 100 (`pa_hr_pct`, `pw_hr_pct`). Power
  counts for a half when at least 80 % of its kept samples have a value. `decoupling_pct` is
  Pw:HR where both halves have power, else Pa:HR (`decoupling_basis`). Friel reads under 5 % as
  aerobically stable (Joe Friel, *The Cyclist's Training Bible* and his posts on aerobic
  decoupling). Hills distort Pa:HR (compare the ascent of the halves); Pw:HR is not distorted by
  them.
- **Sensor** (`sensor`): the [`sensor`](#sensor) check runs on the whole activity; reported are
  its `verdict`, the `flagged_in_block_s` (high-confidence cadence locks, spikes and surges
  inside the block) and the `events` that touch the block (kind, `t_start`, `t_end` in seconds
  since the first record). A sensor surge looks exactly like drift.

The plot shows heart rate and breathing rate (centred 30-sample mean, standing samples left
out) over timer minutes from each block's start, one line per block, with the skipped start
shaded.

## `zones`

```sh
coach analysis zones 123456
coach analysis zones --last --hr-model pct_lthr --json
coach analysis zones --days 28                    # Garmin's zones from the summaries
coach analysis zones --days 28 --sport run --own --limit 30
```

**One activity.** The zones in force on the activity's date for its sport
(`zones_in_force`, [Thresholds and zones](../analysis.md#thresholds-and-zones)) and the time in
each (`time_in_zones`): `hr`, `power` and `pace`, each with its `zones` (bounds, `time_s`,
`share` of the time with a value), `total_s`, `missing_s`, `model`, `source`, `basis` (the
thresholds the bounds rest on, with their sources: a stored value, or an `observed` fallback
for maximum and resting heart rate) and a one-line `text`. Each sample stands for the timer time
to the next sample (nothing across a pause).

- Heart-rate zones for every activity with heart rate; `--hr-model` picks the model
  (`pct_max_hr` by default, `pct_lthr`, `hrr`).
- Power zones where the records have power and an `ftp_w` is stored for the sport; zeros
  (coasting) count in Z1.
- Pace zones for runs and walks with a stored `threshold_pace_s_per_km`, from the per-second
  speed; standing samples count as missing.

`missing` says why a kind has no zones. Heart-rate zones are only as good as the sensor: check
[`sensor`](#sensor) first.

**A period** (`--days N`, the days up to today; `--sport` families separated by commas or
`all`, default every sport, as for every period: [conventions](../analysis.md)). `sport` in the
JSON is `"all"` or the list of families. By default Garmin's own time in zones from the summaries,
`hrTimeInZone_<n>` and `powerTimeInZone_<n>` in `activities.raw`, summed in SQL (`source:
"garmin"`). These are Garmin's zones as set on the watch or in Garmin Connect, not the
thresholds here, and they only exist for activities whose summary has them (`activities` per
kind says how many). `--own` computes the own zones instead, activity by activity, with the
zones in force on each activity's date, for the newest `--limit` (default 20) activities with
per-second data (`considered` counts all of them); `zone_sets` lists the zone sets used and how
many activities each covers, so a change of thresholds inside the period shows.

## `effort`

```sh
coach analysis effort 123456
coach analysis effort --last --sex f --json
coach analysis effort --days 7 --sport run
```

How hard a session was, in the measures the coach meets elsewhere:

- **Garmin** (`garmin`): `training_load` (Garmin's EPOC-based training load), `aerobic_te`,
  `anaerobic_te`, and for power `tss`, `intensity_factor`, `norm_power_w` from Garmin's summary
  where present. `own_history.training_load` ranks the load against the same sport's sessions
  of the 365 days before (rank 1 = the highest).
- **Banister TRIMP** (`trimp`): with the heart-rate reserve fraction
  x = (HR − resting) / (max − resting), clipped to 0…1, TRIMP = Σ minutes × x × a × e^(b·x),
  with a = 0.64, b = 1.92 for men and a = 0.86, b = 1.67 for women (`--sex`, default the
  setting `COACH_ATHLETE_SEX`, else `m`; the data do not record the athlete's sex). From the per-second heart rate when the activity
  has records (`method: "samples"`, each sample standing for the timer time to the next), else
  from the average heart rate and the moving time (`method: "average_hr"`, Banister's original
  form). Resting and maximum heart rate are the values in force on the day for the sport; an
  observed fallback is labelled `observed` with its basis. Sources: Banister, E. W. (1991),
  "Modeling elite athletic performance", in *Physiological Testing of the High-Performance
  Athlete*, Human Kinetics; Morton, Fitz-Clarke & Banister (1990), *J Appl Physiol* 69:1171.
- **hrTSS** (`hr_tss`): TRIMP normalised to one hour at the lactate threshold heart rate,
  hrTSS = TRIMP / (60 × x_LT × a × e^(b·x_LT)) × 100 with x_LT the reserve fraction of LTHR,
  so an hour at LTHR scores 100, as an hour at FTP does in TSS. This follows the idea of
  TrainingPeaks' hrTSS; TrainingPeaks does not publish its exact formula, so values differ from
  theirs. Needs a stored `lthr`.
- **Power** (`power`, when the records have power): normalised power NP = (mean of the 30 s
  rolling mean of power, over timer time, to the fourth)^¼; IF = NP / FTP; TSS = timer hours ×
  IF² × 100 (Allen & Coggan, *Training and Racing with a Power Meter*, 2nd ed., 2010). IF and
  TSS need a stored `ftp_w` for the sport (for runs a running FTP); Garmin's own figures stay
  in `garmin`.

**No session RPE.** Session RPE (Foster's sRPE = RPE × minutes) needs the athlete's rating of
the session, and none is stored: `planned_workouts` has no such column, the Garmin summaries
seen so far carry no rating, and chat messages are not data. sRPE is therefore left out.

**A period** (`--days N`, `--sport` as in [`zones`](#zones), default every sport): every session of
the days up to today (`sessions`, oldest first) with Garmin's `training_load`, `tss` and
`intensity_factor`, and TRIMP and hrTSS from the average heart rate and the moving time (no
records are read), with the thresholds in force on each session's date; `threshold_sources`
lists their sources and `totals` adds everything up.

## `compare`

```sh
coach analysis compare 123456 123999
coach analysis compare 123456 123999 124321 --json
```

Sessions side by side, for the same workout or course on different days (2 to 8; records read
one activity at a time). Per session (`sessions`):

- `totals` over the whole activity as in [Stretches and positions](#stretches-and-positions),
  plus `moving_s` (timer time minus standing) and Garmin's elevation gain;
- `gap`: Garmin's grade-adjusted pace (`avg_gap_speed_mps`), where the summary has it;
- `decoupling`: `drift_bpm` and `pa_hr_pct` exactly as [`activity`](#activity) reports them
  (first 10 minutes skipped, two halves of equal timer time), and `pw_hr_pct` over the same
  halves where the records have power;
- `temperature`: the mean of the records (`avg_c`) and Garmin's `min_c` and `max_c`;
- `sensor`: the [`sensor`](#sensor) verdict, flagged seconds and the heart rate without the
  flagged samples.

`mixed_sports` warns when the sessions are of different sports. For a single stretch of each
(a climb, a block), use [`stretch`](#stretch) or [`drift`](#drift).

## `similar`

```sh
coach analysis similar 123456
coach analysis similar --last --same-route --limit 20
coach analysis similar 123456 --dist-tol 0.1 --gain-tol 0.5 --since 2030-01-01
```

Comparable sessions of an activity, found in one SQL query on `activities` (no records): the
same sport family, a distance within `--dist-tol` (default ±15 %) and an ascent per km (Garmin's
elevation gain / distance) within `--gain-tol` (default ±30 %) of the activity's, but never
narrower than ±2 m/km, because on flat courses 30 % of a few metres per km is less than a
barometer's noise. An activity without an elevation gain is matched on distance alone.
`--since` limits the dates; later sessions count too.

`--same-route` keeps only the candidates on the same course, as
[`route find`](fitness.md#route-find-and-route-compare) decides it: at least 80 % of the
activity's track (sampled every 5 s) within about 40 m of the candidate's (`coverage`). Only
the candidates' positions are read, one activity at a time; the activity needs per-second data.

`own_history` ranks the activity among all candidates
([Own history](../analysis.md#own-history)):

- by pace, or speed for rides (`pace_s_per_km`, `speed_kmh`, ...): grade-adjusted
  (`avg_gap_speed_mps`) when the activity has it, then among the candidates that have it too
  (`pace_basis: "grade_adjusted"`); otherwise the average speed (`avg_speed_mps`, else
  distance / moving time);
- by average heart rate (`avg_hr`, rank 1 = the lowest);
- by `ef_m_per_beat`, metres per heartbeat (speed in m/min / average heart rate, rank 1 = the
  highest): pace and heart rate together.

`similar` lists the newest `--limit` (default 10) candidates with distance, ascent per km,
pace, grade-adjusted pace, heart rate and metres per beat; `this` is the activity itself.
Heart rate is not checked for sensor faults here; use [`compare`](#compare) for that.

## `intervals`

```sh
coach analysis intervals --last --plot
coach analysis intervals 123456 --source records --signal power   # hill repeats
```

Repetitions are found in this order (`--source auto`):

1. **Workout laps.** Laps carry a workout step and their intensity names both work
   (`active`/`interval`) and rest (`rest`/`recovery`) steps: work laps are the reps.
2. **Lap presses.** At least three laps were ended with the lap button. The laps ended by a
   press, plus the lap after each press, are split into a fast and a slow group by average power
   (when all of them have power) or speed, using the split with the largest between-group
   variance (two-means). Accepted with at least two work laps, the fast group at least 1.15
   times the slow group, and only pressed laps between the first and the last rep (a few stray
   presses in an auto-lap run do not count). Slow laps before the first and after the last rep
   are warm-up and cool-down.
3. **Records.** The per-second speed (or power with `--signal power`) is smoothed with a
   centred 5 s median and a 5 s mean and split into fast and slow by two-means over the moving
   samples. Accepted when the two groups are clearly separated (Ashman's D ≥ 3 and ratio ≥
   1.15); work is every stretch above the threshold, dips under 10 s are bridged and stretches
   under `--min-work-s` (default 15 s) dropped. The result is rejected when the median break
   between the stretches is shorter than 20 s, or when the reps do not end with a heart rate at
   least 5 bpm above the end of the recoveries (mean of the last 30 s of each rep against the
   last 15 s of the recovery after it): the fast downhills of a hilly easy run look like reps
   by speed but lower the heart rate. Use power for hill repeats: it rises uphill where speed
   falls (but it also flags uphill jogging in a warm-up).

Per rep, from the records inside the rep: timer time, distance, pace, average and maximum heart
rate, heart rate over the **last 30 s**, heart rate at the end (last 5 s), **drop in the first
60 s of recovery** (end value minus the mean of 57–63 s after the rep; it is measured even when
the recovery is shorter, so check `recovery_s`), recovery length (to the next rep), cadence,
**stride length** (speed / cadence, metres per step), breathing rate (mean/max, when the watch
records it) and power. Recoveries get time, distance, pace, average and minimum heart rate. The
summary averages the reps (pace from total time and distance) and gives the change in average
heart rate from the first to the last rep.

The plot shows pace and heart rate of the session with the reps shaded, and the heart rate of
every rep against time since its start (light = first rep, dark = last).

### Hill reps cut at the top

```sh
coach analysis intervals 123456 --top-lap 2
coach analysis intervals 123456 --source records --signal power --top-point 10.00540,20.00000
```

Hill reps are compared by where they end, and lap presses at the top vary by some metres or
seconds; a rep that ran on past the top is longer and slower. With `--top-lap N` (the position
at the end of lap N: the last GPS position at or before it) or `--top-point LAT,LON`, every rep
ends where it comes closest to that point in its second half by distance (equirectangular
distance to each GPS sample; by timer time when the rep has no distance). Only the second half
counts, so a rep that starts near the top (a shorter rep up another side, say) is not cut back
to its start. A rep that went on past the top is cut at its closest point; when that point is
the rep's end, nothing is cut. Each rep then has `top_m` (metres from the point at the new
end), `top_reached` (false when `top_m` is above 30 m: a few metres of GPS error on each day
plus a lap button pressed a few seconds early or late stay within that; the rep went somewhere
else or stopped short) and `cut_s` (timer seconds removed), and the result has `top` (`lap`,
`lat`, `lon`). Everything after the new end (recovery length, the heart-rate drop in the
first 60 s) is measured from it. The same point on two days makes the same climb comparable.
Without these options the output is unchanged.

## `intervals-compare`

```sh
coach analysis intervals-compare --rep-m 1000 --first 4 --plot
coach analysis intervals-compare --rep-s 180 --since 2030-01-01
```

Analyses every run with per-second data in the date range and lists the sessions with at
least `--min-reps` (default 3) reps within `--tolerance` (default 15 %) of the given distance
or duration. Other reps of a session (a final 200 m, say) are ignored. `--first N` averages
only the first N matching reps, so a 4-rep session compares fairly with an 8-rep one. To keep
the scan fast, only runs with workout steps or at least three lap presses, or whose moving
speed varies (coefficient of variation ≥ 0.10), are analysed.

## `sensor`

```sh
coach analysis sensor --last
coach analysis sensor 123456 --plot --json
```

Can the heart rate be trusted?

- **Cadence lock** (the wrist sensor reports the step rate as heart rate). A sample is
  cadence-like when cadence ≥ 100 spm and |HR − cadence| ≤ 3. Stretches where at least 75 %
  of the samples in a centred 120 s window are cadence-like, lasting at least 2 minutes, are
  reported (and extended to the adjacent cadence-like samples). Confidence is `high` when heart
  rate follows cadence (Pearson r ≥ 0.6), matches it tightly (mean |HR − cadence| ≤ 1.5) or
  jumps by ≥ 20 bpm within 15 s at an edge; otherwise `possible` (a hard effort can bring the
  two together by coincidence).
- **Jumps**: a change of ≥ 20 bpm between samples at most 3 s apart.
- **Spikes**: ≥ 20 bpm above the centred 61 s median for at most 30 s (a false maximum).
- **Dropouts**: no heart rate for ≥ 30 s while moving.
- **Level shifts**: the median heart rate of the 30 samples just after a moment differs by
  ≥ 30 bpm from the 30 samples just before it (10 samples on either side left out; only
  samples with heart rate count, so a dropout of up to 5 minutes in between is bridged), while
  the effort (median power, else speed) of the two windows differs by at most 10 %, the effort
  over the surrounding 240 samples is steady (coefficient of variation ≤ 0.2), and the watch
  was neither paused nor standing in between. A heart cannot move that far within a minute or
  two at the same effort, so one side is wrong: typically a wrist sensor that read the step rate
  and then recovered, or the other way round. For both sides the share of samples within 5 bpm
  of the cadence over 10 minutes is given; a side near 1 is the one reading the step rate. The
  first 5 minutes are not checked. The same comparison runs a second time with windows of 60
  samples that end and start 30 samples away from the moment, so a jump that takes up to a
  minute is seen whole: a wrist sensor that reads 30 to 60 bpm too low for the first many
  minutes of a hard, steady run and then catches up within a minute moved only part of the way
  between the short windows and was missed. Both comparisons also need the gradient of the two
  windows to differ by at most 2 percentage points (at the same speed a climb is a harder
  effort; without altitude the gradient is unknown and does not stop the check). Flagged
  moments less than 60 samples apart are one shift, reported where the difference is largest
  (with `grade_change_pct`).
- **Surges**: heart rate climbs at least 12 bpm within 10 s above its median over the minute
  before (the baseline), peaks at least 20 bpm above the baseline within 3 minutes, and falls
  back to within a third of that rise within 10 minutes after the peak, while the effort (the
  centred 30 s median of power, else speed) stays within 10 % of its median over the baseline
  minute, the gradient within 2 percentage points of its baseline median, and the watch is
  neither paused nor standing. The gradient is the change of the smoothed altitude over the
  distance covered from 15 samples before to 15 after each sample. A real heart at a constant
  effort rises with a time constant of tens of seconds and then drifts slowly up; it does not
  overshoot by 20 or 30 bpm and fall back over minutes, so the sensor is wrong from the start
  of the rise to the end of the fall. Heart rate is smoothed with a 9-sample median first.
  Reported with `t_start`, `t_peak`, `t_end` (s), `from_km`/`to_km`, `hr_before`, `hr_peak`,
  `hr_end`, `rise_bpm`/`rise_s`, `decay_bpm`/`decay_s`, the effort measure and its largest
  relative change, and `grade_change_pct`. A surge inside a cadence-lock stretch is left to the
  lock, one that is over within 30 s is a spike, and a level shift at the rise of a surge (from a
  minute before its start to its end) is left to the surge. A real change of effort (the start
  of a rep, a climb at the same speed) is not a surge because effort or gradient changed; without
  altitude a climb at the same speed cannot be told from a surge.

Verdict: `unreliable` with a high-confidence lock of 5 minutes or more, a level shift, or more
than 15 % of the moving time flagged; `suspect` when anything else is reported (a surge
included); `none` without heart rate; otherwise `ok`. The average and maximum without flagged
samples (high-confidence locks, spikes and surges) are given as well; after a level shift, use
pace and power instead.

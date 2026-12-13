# Session evaluations

One session in detail, or sessions of the same kind compared: how a run went (splits, halves,
heart-rate drift, climbs, stops), the reps of an interval session, how reps of the same kind
developed over months, and whether the heart rate of an activity can be trusted. The commands
live in `thresy.analysis.commands.session`; `coach analysis catalog --group session` lists
them with the questions they answer.

Conventions shared by every command (selecting an activity, output, plots, times) and the
catalog of all evaluations: [docs/analysis.md](../analysis.md).

## `activity`

```sh
coach analysis activity                      # the last run
coach analysis activity 2030-05-01 --plot
coach analysis activity 123456 --split-m 500 --min-climb-m 15 --descents --json
```

- **Splits** every `--split-m` metres (default 1000). Time is timer time between the moments
  the distance was first reached (so splits add up to the total), pace from that time, average
  and maximum heart rate, ascent and descent, cadence, and time stopped inside the split
  (standing or paused).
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

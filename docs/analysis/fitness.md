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

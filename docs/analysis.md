# Analysis

`coach analysis …` turns the per-second records, laps, summaries and wellness data in Postgres
into the numbers a coach needs: one session in detail and sessions compared, time in zones and
load, readiness and recovery from sleep, HRV and resting heart rate, training volume and load
over weeks and months, how the plan was followed, best efforts, race predictions and reviews,
efficiency over months, segment histories and course comparisons. The commands are thin wrappers around library functions in `thresy.analysis`
that work on pandas frames, so an agent can also import them for questions no command covers.

Every evaluation is listed in a **catalog** with the question it answers
(`coach analysis catalog`, below), and documented in the file of its group:

| group | evaluations | file |
| --- | --- | --- |
| session | `activity`, `laps`, `timeline`, `stretch`, `drift`, `zones`, `effort`, `intervals`, `intervals-compare`, `compare`, `similar`, `sensor` | [analysis/session.md](analysis/session.md) |
| recovery | `night`, `wellness`, `day`, `hrv`, `rhr`, `sleep`, `readiness`, `illness-watch`, `cycle`, `lifestyle` | [analysis/recovery.md](analysis/recovery.md) |
| load | `load`, `weeks`, `months`, `distribution`, `consistency`, `adherence`, `quality`, `taper` | [analysis/load.md](analysis/load.md) |
| fitness | `bests`, `records`, `predict`, `efficiency`, `heat`, `terrain`, `fitness`, `thresholds-estimate`, `race-review`, `route find`, `route compare`, `grades`, `segments …`, `garmin-status` | [analysis/fitness.md](analysis/fitness.md) |
| sport | `power-curve`, `ride-climbs`, `cadence`, `indoor-outdoor`, `swim`, `swim-trend`, `css`, `finger-strength` | [analysis/sport.md](analysis/sport.md) |
| helpers | `list`, `catalog`, `coach athlete thresholds`, `coach athlete cycle` ([analysis/recovery.md](analysis/recovery.md#cycle)), `coach athlete log` ([analysis/recovery.md](analysis/recovery.md#lifestyle)), `coach manual` ([analysis/load.md](analysis/load.md), logged sessions), `coach schema`, `coach sql`, `coach chat search`, `coach plan show`, `coach weather`, `coach sync feeds`, `coach sync feed` | this file, [bridge.md](bridge.md#tools-the-agent-runs), [workspace.md](workspace.md#the-planning-tools), [sync.md](sync.md#garmin-feeds) |

Conventions shared by every command:

- **Selecting an activity.** The `ACTIVITY` argument is an activity id, `last`, or a local date
  `YYYY-MM-DD` (the longest run that day; the others are listed). The options `--last` and
  `--date` do the same. Without a selector the most recent run with per-second data is used.
  `coach analysis list` finds ids by date, name or type. Commands that need per-second data
  only consider activities that have it.
- **Output.** Readable text by default; `--json` prints everything, including values the text
  leaves out. JSON uses seconds, metres, bpm and seconds per km; local times are naive ISO
  strings in the activity's (or the night's) own time zone. The rules for new commands:
  [Output conventions](#output-conventions).
- **Plots.** `--plot` writes a PNG to `COACH_WORKSPACE_DIR/out/<name>.png` and prints
  `plot: <path>` (`"plot"` in JSON). Names are deterministic, so a new plot of the same thing
  replaces the old file. Axis labels follow `COACH_LANGUAGE` (`en`, `de`).
- **Database.** Commands read through `COACH_DATABASE_URL`, which in agent runs is the
  `coach_agent` role. Only the segment commands write (`segments`, `segment_efforts`), and they
  fall back to computing without the cache when the connection may not write.
- **Times.** Timer time (watch pauses excluded) unless a field says `elapsed`. A gap of more
  than 10 s between two records counts as a pause. Standing still means speed below 0.5 m/s;
  averages of cadence and power use samples at 1 m/s or faster.
- **Sports.** Commands over a period take `--sport` as families separated by commas
  (`run,ride`) or `all`, and count every sport by default; `weeks` and `list` keep runs as
  their default, as they always had. A bad family exits with code 2; JSON `sport` is `"all"`
  or the list of families. Evaluations that work on one family at a time (`bests`, `records`,
  `efficiency`, `heat`, `terrain`, `fitness`) take one family, run by default, and say which
  they cover; `thresholds-estimate` covers run, ride and swim unless `--sport` names one.
- **Hard sessions** are judged by one rule set everywhere (`hrv`, `readiness`, `quality`,
  `load`): [Hard sessions](#hard-sessions).

## The catalog

### `catalog`

```sh
coach analysis catalog --search "heart rate drift"
coach analysis catalog --group recovery
coach analysis catalog --sport ride --json
```

Which tested command answers a question: one line per evaluation, the command with its main
options, then the question. The coach looks here before it writes SQL or a script
(the workspace template's `AGENTS.md`). `--search` keeps the entries in which every word occurs in the command,
the question or the output keys (case does not matter, `_` and `-` count as spaces, a word
ending in `s` also matches without it); `--group` keeps one group; `--sport` keeps the entries
for that family and those for every sport (`--sport all`: only those for every sport). The
command imports neither pandas nor numpy and needs no database, so it answers at once.

`--json` prints `{group, sport, search, count, entries}`, each entry with `name` (the command
line), `command` (its words without options), `question`, `group`, `sports` (families, or
`["all"]`), `outputs` (the main JSON keys of the command) and `doc` (the file and section that
define the numbers).

### Adding an evaluation

The registry is `thresy.catalog` (standard library only). An entry is registered next to its
command, in the group module under `thresy.analysis.commands` (`session`, `recovery`, `load`,
`fitness`, `sport`, `helpers`), which `thresy.analysis.cli` merges into `coach analysis`; a new
evaluation touches only its group module, its library module, its tests and its group's doc
file:

```python
import typer

from thresy import catalog
from thresy.analysis.commands import common as c
from thresy.cli import JsonOption

app = typer.Typer()


@catalog.evaluation(
    "coach analysis load-trend [--weeks N] [--sport S]",
    question="How has the training load developed against the athlete's own history?",
    group="load",
    sports="all",                              # or families: ("run", "walk")
    outputs=("weeks", "load", "own_history"),  # the main JSON keys
    doc="docs/analysis/load.md#load-trend",    # file and heading anchor
)
@app.command("load-trend")
def load_trend(weeks: int = 12, json_out: JsonOption = False) -> None:
    """..."""
    with c.session(json_out) as conn:
        ...
```

`catalog.register(name, question=..., group=..., outputs=..., doc=..., sports=...)` does the
same without a decorator (several entries for one command are fine when it answers several
questions; the names must differ). The name starts with `coach` and the command's words; its
long options must exist. tests/test_catalog.py checks that every command under
`coach analysis` has an entry, that every entry names an existing command and its options, and
that every `doc` anchor exists.

## Helpers

### `list`

```sh
coach analysis list --days 14
coach analysis list --name tempo --limit 50 --json
coach analysis list --type track_running --with-records
coach analysis list --sport ride,swim --days 30
coach analysis list --min-km 10 --max-km 14 --min-gain-per-km 15 --max-gain-per-km 30
coach analysis list --sport all --days 7 --sort load --limit 5
```

Id, local start, sport family, type, name, distance, moving time, pace (or the sport's speed:
km/h for rides, skiing and paddling, per 100 m for swims, per 500 m for rowing), average heart
rate, ascent, ascent per km, Garmin's training load and whether per-second data exists. Runs
only unless `--sport`, `--type` or `--all-types` is given; `--sport` takes families separated
by commas, or `all`.

`--min-km`/`--max-km` and `--min-gain-per-km`/`--max-gain-per-km` (Garmin's elevation gain in
metres per km of distance) find runs comparable to a given one by distance and hilliness.
`--sort` orders by `date` (newest first, the default) or, largest first, by `distance`, `load`
(training load) or `duration` (moving time); `--limit` (default 20) cuts after sorting. Filters,
sort and limit run in one SQL query on `activities`; no per-second data is read. JSON adds per
activity `sport`, `training_load`, `moving_min` (moving time, else timer time),
`ascent_m_per_km` and `avg_speed_mps` to the columns of the activity.

## Thresholds and zones

```sh
coach athlete thresholds show --sport run
coach athlete thresholds set lthr 172 --from 2030-04-02 --note "30 min test"
coach athlete thresholds set threshold_pace_s_per_km 4:05
coach athlete thresholds history max_hr --json
```

The athlete's dated reference values live in `athlete_thresholds` (one row per value: `sport`,
`metric`, `value`, `valid_from`, `source`, `note`). Metrics, with the unit the value is in:
`max_hr`, `resting_hr`, `lthr` (bpm), `threshold_pace_s_per_km` (runs and walks; `m:ss`
accepted), `ftp_w` (rides by default), `css_s_per_100m` (swims; `m:ss` accepted), `vo2max`
(ml/kg/min) and `weight_kg`; the list is `thresy.analysis.thresholds.METRICS`, and values far
outside a plausible range are refused as unit mistakes. `source` is `manual` (the athlete or a
test), `garmin` (read from Garmin) or `estimate` (derived by the coach).

**The value for a day** is the newest row with `valid_from` on or before it; a row for the
sport asked about comes before a row for every sport (`sport` NULL), whatever their dates; with
the same `valid_from` the newer row wins. A correction is therefore a new row, and `history`
shows what was in force when; `delete ID` removes a row entered by mistake. The coach writes
the table with its own role (`coach_agent` may insert, update and delete, as for
`planned_workouts`).

**Observed fallbacks.** Without a stored value, `max_hr` is the 98th percentile of the
per-activity maximum heart rate over the activities with heart rate in the 365 days up to the
day (at least 5), and `resting_hr` the median of Garmin's daily resting heart rate over the 28
days up to the day (at least 7). Both carry `source: "observed"` and a `basis` saying what they
were taken from; they are not measurements.

**Zones** (`thresy.analysis.zones`, no pandas) are built on the values in force:

| model | boundaries | built on |
| --- | --- | --- |
| `pct_max_hr` | Z1 < 60 %, Z2 60–70, Z3 70–80, Z4 80–90, Z5 ≥ 90 % | `max_hr` |
| `pct_lthr` | Z1 < 85 %, Z2 85–90, Z3 90–95, Z4 95–100, Z5 ≥ 100 % | `lthr` |
| `hrr` (Karvonen) | resting + 60, 70, 80, 90 % of (max − resting) | `max_hr`, `resting_hr` |
| `pct_ftp` (Coggan) | Z1 < 55 %, Z2 55–75, Z3 75–90, Z4 90–105, Z5 105–120, Z6 120–150, Z7 ≥ 150 % | `ftp_w` |
| `pct_threshold_pace` (after Friel) | pace / threshold pace: Z1 ≥ 129 %, Z2 114–129, Z3 106–114, Z4 100–106, Z5 < 100 % | `threshold_pace_s_per_km` |

The lowest and highest zone are open; boundaries are rounded to whole bpm, watts and seconds per
km, and a zone runs from its `low` (inclusive) to its `high` (exclusive). Pace zones run the
other way (Z1 is the slowest).

**Which heart-rate model.** A stored value beats an observed one (`default_hr_model`):
`pct_lthr` when an LTHR is in force for the sport (its own or one for every sport, whatever
its source); else `hrr` when maximum and resting heart rate are both stored, not observed; else
`pct_max_hr`, on the stored maximum heart rate or, without one, the observed one. `--hr-model`
overrides the choice. Power and pace have one model each.

`show --sport S` prints the zones in force with their basis and source, and a line naming the
heart-rate model and why it was chosen (`hr_model: {model, reason}` in JSON). In JSON each zone
is `{zone, name, low_bpm, high_bpm}` (`_w` for power, `_s_per_km` for pace), and `missing` says
why a kind has none. For evaluations: `zones_in_force(conn, sport, day)` returns the same
zones, chosen by the same rule, and `time_in_zones(zone_set, values, durations)` the time and
share per zone of a series (seconds per sample, missing values counted apart).

## Hard sessions

`hrv`, `readiness`, `quality` and `load` count hard sessions by the same rules
(`thresy.analysis.hard`). A *session* is an activity, a session the athlete logged without a
watch (`coach manual`, table `manual_sessions`), a planned workout marked done without either,
or a race run without an activity. Each is typed `hard`, `long` or `easy`, with `source` and
`reasons`, by the first rule that applies:

1. **Race** (`source: race`, reason `race`): a race in `races` with status `done` or `dnf`, or
   with an activity linked. It makes the linked activity hard, else the activity or logged
   session of the race's date whose distance is closest to the race's (the longest when the
   race has no distance), else it counts on its own.
2. **Plan** (`source: plan`, reason `plan:<kind>`): an activity or logged session matched to a
   planned workout (as [`adherence`](analysis/load.md#adherence) matches: linked, or the only
   free session of the workout's sport that day) takes the workout's kind: hard for `threshold`, `intervals`, `hills`, `tempo`,
   `fartlek` and `race` (`HARD_KINDS`), long for `long`, easy for every other kind, whatever
   Garmin says: the plan said what the session was for. A workout of a hard kind or `long`
   marked done without an activity counts too.
3. **Garmin** (`source: garmin`) for an activity without a planned workout (before the plan
   started, or an extra session). It is hard with at least one intensity signal:
   - `zones_4_5`: at least 10 minutes (`HARD_Z45_MIN`) in Garmin's heart-rate zones 4 and 5
     (`hrTimeInZone_4` + `hrTimeInZone_5` of the summary). A threshold or interval session
     spends that long there; a steady or long run seldom does;
   - `anaerobic_te`: Garmin's anaerobic training effect ≥ 2.0 (the start of Garmin's
     "maintaining" band of anaerobic capacity);
   - `garmin_label`: Garmin's training-effect label (`trainingEffectLabel`) is
     `LACTATE_THRESHOLD`, `VO2MAX`, `ANAEROBIC_CAPACITY` or `SPEED` (`HARD_LABELS`). `TEMPO`
     and `AEROBIC_BASE` are left out: Garmin gives them by the aerobic effect, so steady runs
     and long runs get them too.

   Without an intensity signal it is long with `load_top_decile`: Garmin's training load at or
   above the 90th percentile of the positive loads of every activity, all sports together, in
   the 365 days up to the end of the period, used only with at least 20 such activities
   (`hard_load_threshold` in JSON). At or above, so that a load many sessions share at the top
   still counts; all sports together, so that a sport with low loads is not judged against
   itself alone. A session that was big and intense is hard and carries both reasons.
   Otherwise the activity is easy (`source: none`).
4. **RPE** (`source: manual`) for a logged session without a planned workout: hard with
   reason `rpe` when the athlete rated it RPE 7 or more (`HARD_RPE`), else easy. An unrated
   logged session is easy (`source: none`): without a rating nothing says it was hard. The
   scale is the session RPE of Foster et al. 2001 (*A new approach to monitoring exercise
   training*, J Strength Cond Res 15(1):109-115): Borg's CR-10, rated for the whole session
   about 30 minutes after it, where 5 is "hard" and 7 "very hard". The cut at 7 ("very hard"
   or more) is this project's choice, not a published one; the rating is the only intensity
   signal a session without heart rate has. A logged session has no
   Garmin numbers and no load, so it is never long by `load_top_decile`; its time and
   session RPE load count in the load group ([logged sessions](analysis/load.md)).

**Aerobic training effect is no signal.** Garmin's aerobic training effect rises with the
duration of a session, so steady runs and long runs reach the values of hard ones: on real
data a rule of aerobic TE ≥ 3.5 made close to half of all runs hard, where a polarized plan has
20-30 %. It is shown with each session (`aerobic_te`) but decides nothing.

**Garmin reasons for every activity.** Each session with an activity carries
`garmin_reasons`, the reasons rule 3 finds whatever rule typed it, with `z45_min` (minutes in
zones 4 and 5) and `te_label`. A logged session carries `manual_id`, `rpe` and `srpe_load`,
and its RPE of 7 or more is an intensity signal (reason `rpe`) like Garmin's. A planned easy
session with an intensity signal stays easy (the plan decides the type) and is marked
`harder_than_planned`.

**Two questions from one classification.** `quality` and `load` ask *which sessions were
meant to be hard*: they count the types above. `hrv` and `readiness` ask *which days strained
the body*, for the recovery after them: a day counts (`hard_days`) when a session on it is
typed hard or long, is a race, or has Garmin reasons, an intensity signal or
`load_top_decile`, whatever the plan said. So a planned long run counts, and so does a planned
easy run that was run hard. Each such day has a `type` (`hard` with a race, a hard session or
an intensity signal, else `long`), its `reasons` (`race` first: `race`, `plan:<kind>`,
`zones_4_5`, `anaerobic_te`, `garmin_label`, `load_top_decile`, `rpe`), the race name, the
planned kinds typed hard or long, the activity ids, the day's largest training load, and the
logged sessions that strained (`manual_ids`) with their highest `rpe`.

The training effects come from the summary columns, else from Garmin's summary in `raw`
(`aerobicTrainingEffect`, `anaerobicTrainingEffect`); the zone times and the label from `raw`.
Planned workouts and races without an activity or logged session count under every `--sport`;
a logged session counts under its sport. The thresholds are this project's
choices, not Garmin's; the JSON repeats them under `rules`.

## Output conventions

New commands follow these rules (helpers in `thresy.analysis.output`):

- **Text and JSON.** Text for the chat by default, short enough to read on a phone; `--json`
  prints everything with keys that stay stable once published (add keys, do not rename them).
  Errors are `error: …` on stderr, `{"error": …}` with `--json`; exit code 2 for bad options.
- **Units in key names**: `_s`, `_ms`, `_min`, `_m`, `_km`, `_bpm`, `_w`, `_s_per_km`,
  `_s_per_100m`, `_s_per_500m`, `_mps`, `_kmh`, `_m_per_km`, `_pct` (0–100), `_spm`, `_rpm`,
  `_per_min` (`output.UNIT_SUFFIXES`); a fraction from 0 to 1 is a `share`. Rates per minute
  name what is counted: `_bpm` heartbeats, `_spm` steps, `_rpm` revolutions or strokes
  (cadence, stroke rate), `_per_min` anything else (breaths). Keys named after a database
  column or a Garmin value keep its name (`avg_hr`, `max_hr` are bpm, `resp_rate` breaths per
  minute).
- **Dates** are the athlete's local dates (`local_date`, `wake_date`; "today" in `COACH_TZ`);
  local times are naive ISO strings in keys ending `_local`, UTC only in keys ending `_utc`.
- **Plots.** `--plot` writes a PNG to `COACH_WORKSPACE_DIR/out/` with a deterministic name,
  prints `plot: <path>` and adds `plot` to the JSON.
- **Speed per sport** as `thresy.sports.display_metric` says: pace per km for runs and walks,
  km/h for rides, skiing and paddling, pace per 100 m for swims and per 500 m for rowing.
  `output.speed_fields(speed_mps, sport)` gives the right key (`pace_s_per_km`, `speed_kmh`,
  `pace_s_per_100m`, `pace_s_per_500m`) and `speed_text`.
- **Aggregate in SQL.** Commands over many activities filter, aggregate and sort in the
  database and never load many activities' per-second samples into Python.
- **Shared helpers** instead of a group's own copy: `thresy.analysis.shared` (`--sport`
  parsing, distances and durations such as `5k` or `20min`, numbers in Garmin's JSON,
  Theil-Sen), `thresy.analysis.periods` (weeks, months, seasons, year over year),
  `thresy.analysis.commands.common` (options, `date_window` for `--days`/`--end` against
  `--since`/`--until`, `doc_help`, `quantity` for "1 day" against "2 days") and
  `thresy.analysis.plots` (`pyplot`, `legend`, `suptitle`, `save`).
- **Compared with the athlete's own history**, a value carries an `own_history` object (below).

## Own history

`thresy.analysis.own_history.own_history(value, series, better="lower"|"higher")` puts a value
against the athlete's own earlier values of the same measure and returns one JSON shape,
`{value, n, median, p10, p90, rank, better}`: percentiles of the series with linear
interpolation (p10 is always the low end), and rank = 1 + the number of values strictly better
than `value` (1 = as good as or better than all). None and NaN in the series are dropped. Use it
under the key `own_history` so the coach reads it the same way everywhere;
`own_history_text` gives one line for the chat.

## Using the library

```python
from thresy import db
from thresy.analysis import data, intervals

with db.connect() as conn:
    sel = data.resolve_activity(conn, "last")
    df = data.load_records(conn, sel.activity.id)          # pandas, see thresy.analysis.data
    laps = data.load_laps(conn, sel.activity.id, df["ts"].iloc[0])
    result = intervals.analyze(sel.activity, df, laps)
```

Record frames have short column names (`t`, `dist`, `speed`, `hr`, `cad`, `power`, `resp`,
`alt`, `lat`, `lon`) plus derived `timer`, `paused`, `still`, `still_s` and `stop_s`; the module
docstring of `thresy.analysis.data` defines them.

## Known limits

- Everything that needs per-second data only covers activities with a FIT file; older
  activities imported from summaries alone show up in `list` and `weeks` but not in
  `intervals-compare` or segment histories.
- Interval detection from records assumes reps are faster than recoveries. Hill repeats need
  `--signal power` (or `activity` climbs), and a hilly warm-up can then add spurious reps. Edges
  found from records trail the athlete's lap presses by about 2–7 s (acceleration takes a few
  seconds); laps are preferred when they exist.
- HR drift and decoupling are distorted by hills and by stops; compare the reported ascent of
  the halves before reading much into them.
- Cadence lock can only be told apart from a coincidence when cadence varies or the heart rate
  jumps at the edges; long locks at a constant cadence are reported as `possible`.
- Surges and level shifts are only found where effort and gradient hold steady. On a hilly or
  stop-and-go run a sensor fault can pass unreported; the check errs towards saying nothing
  rather than doubting a real heart rate.
- Route comparison needs both runs to follow the same course closely (within 40 m); a run that
  joins the course late is compared on the common part only. Altitude for the course comes from
  the reference run.
- Gradients over 100 m pieces smooth out what is shorter: a 50 m ramp at 15 % shows as a
  piece of at most 7.5 %, less when it straddles two pieces. `--bin-m 50` looks closer, at the
  price of more noise from the altitude. Watch altitude and a file's elevation differ in detail
  (see [`grades`](analysis/fitness.md#grades)), and a watch's barometer drifts in changing weather, so two runs of the same
  course differ by a few percent in ascent.
- Segment matching follows the old matcher closely, including its equirectangular distance and
  wall-clock durations, so efforts with a watch pause inside are longer than the timer time.
- The night analysis depends on Garmin's HRV readings, which are missing on some nights.

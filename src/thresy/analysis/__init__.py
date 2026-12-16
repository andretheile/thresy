"""Analysis of activities, wellness, training load and fitness: library functions and the
``coach analysis`` commands.

Modules (each usable from Python without the CLI), by catalog group:

* Shared: :mod:`~thresy.analysis.data` (selecting activities, loading records and laps as
  pandas frames, ``load_records``), :mod:`~thresy.analysis.shared` (``--sport``, distances and
  durations, numbers in Garmin's JSON, robust statistics), :mod:`~thresy.analysis.periods`
  (weeks, months, seasons, year over year), :mod:`~thresy.analysis.hard` (the one definition
  of a hard session), :mod:`~thresy.analysis.output` (the output conventions: unit suffixes,
  speed per sport), :mod:`~thresy.analysis.fmt` (text formatting),
  :mod:`~thresy.analysis.own_history` (a value against the athlete's own series),
  :mod:`~thresy.analysis.plots` (matplotlib figures in one style, labels in
  ``COACH_LANGUAGE``), :mod:`~thresy.analysis.errors`.
* Session: :mod:`~thresy.analysis.activity` (splits, halves, heart-rate drift, climbs, stops),
  :mod:`~thresy.analysis.session_activity` (the activity summary per sport, swims from their
  lengths), :mod:`~thresy.analysis.session_common` (positions, ranges and stretch statistics),
  :mod:`~thresy.analysis.laps`, :mod:`~thresy.analysis.timeline`,
  :mod:`~thresy.analysis.stretch`, :mod:`~thresy.analysis.drift`,
  :mod:`~thresy.analysis.session_zones` (time in zones), :mod:`~thresy.analysis.effort`
  (training load, TRIMP, hrTSS, TSS), :mod:`~thresy.analysis.intervals` (reps and the
  comparison of sessions of the same kind), :mod:`~thresy.analysis.compare`,
  :mod:`~thresy.analysis.similar`, :mod:`~thresy.analysis.sensor` (heart-rate plausibility),
  :mod:`~thresy.analysis.session_plots`.
* Recovery: :mod:`~thresy.analysis.night` (one night), :mod:`~thresy.analysis.wellness`,
  :mod:`~thresy.analysis.day` (how active and how stressful a day was),
  :mod:`~thresy.analysis.hrv`, :mod:`~thresy.analysis.rhr`, :mod:`~thresy.analysis.sleep`,
  :mod:`~thresy.analysis.readiness`, :mod:`~thresy.analysis.illness`,
  :mod:`~thresy.analysis.recovery_common` (baselines, rolling means, streaks),
  :mod:`~thresy.analysis.recovery_plots`, :mod:`~thresy.analysis.provisional` (whether a day's
  resting heart rate can still change; standard library only, the bridge uses it too).
* Load: :mod:`~thresy.analysis.load_rolling` (``load``), :mod:`~thresy.analysis.weeks`,
  :mod:`~thresy.analysis.months`, :mod:`~thresy.analysis.distribution`,
  :mod:`~thresy.analysis.consistency`, :mod:`~thresy.analysis.adherence` (the plan against
  what was done), :mod:`~thresy.analysis.quality`, :mod:`~thresy.analysis.taper`,
  :mod:`~thresy.analysis.load_common` (totals in SQL), :mod:`~thresy.analysis.load_plot`.
* Fitness: :mod:`~thresy.analysis.bests`, :mod:`~thresy.analysis.records_table`,
  :mod:`~thresy.analysis.predict`, :mod:`~thresy.analysis.efficiency`,
  :mod:`~thresy.analysis.heat`, :mod:`~thresy.analysis.terrain`,
  :mod:`~thresy.analysis.fitness_trend` (``fitness``),
  :mod:`~thresy.analysis.thresholds_estimate`, :mod:`~thresy.analysis.race_review`,
  :mod:`~thresy.analysis.route` (two activities on the same course),
  :mod:`~thresy.analysis.grades` (how hilly a course is), :mod:`~thresy.analysis.segments`
  (fixed segments, efforts, history).

Everything only reads, except the segment commands, which write ``segments`` and the
``segment_efforts`` cache (allowed for the agent's role) and fall back to computing without the
cache on a read-only connection. Definitions of every number are in ``docs/analysis.md`` and
the group files under ``docs/analysis/``.

The commands live in one module per catalog group under :mod:`thresy.analysis.commands`
(session, recovery, load, fitness, sport, helpers); :mod:`thresy.analysis.cli` merges them into
``coach analysis``, and each registers its evaluations in :mod:`thresy.catalog`
(``coach analysis catalog``). Light helpers without pandas, usable by the bridge too:

* :mod:`~thresy.analysis.listing`: ``coach analysis list`` as one SQL query.
* :mod:`~thresy.analysis.thresholds`: the athlete's dated thresholds (``athlete_thresholds``)
  and their observed fallbacks.
* :mod:`~thresy.analysis.zones`: heart-rate, power and pace zones, time in zones, the zones in
  force for a sport on a day.
"""

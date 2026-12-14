"""Command-line tools the agent runs, merged into the top level of ``coach``.

* ``coach send …`` (outbox), ``coach sql``, ``coach schema`` and ``coach chat search``
  (read-only): :mod:`thresy.tools.cli`, with :mod:`~thresy.tools.schema` for the schema.
* ``coach athlete thresholds …`` (writes ``athlete_thresholds``):
  :mod:`thresy.tools.athlete_cli`, with the logic in :mod:`thresy.analysis.thresholds`.
* ``coach weather``, ``coach plan …``, ``coach races …``: :mod:`thresy.tools.planning_cli`,
  with the logic in :mod:`~thresy.tools.weather`, :mod:`~thresy.tools.plan` and
  :mod:`~thresy.tools.races`.
* ``coach manual add|list|change|delete`` (writes ``manual_sessions``, the sessions the watch
  did not record): :mod:`thresy.tools.manual_cli`, with the logic in
  :mod:`~thresy.tools.manual`.

Calendar and route tools join this package later.
"""

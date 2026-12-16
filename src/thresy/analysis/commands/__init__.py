"""The ``coach analysis`` commands, one module per catalog group.

``thresy.analysis.cli`` keeps the ``app`` that ``coach`` mounts and merges these modules' apps
into it, so a package that adds an evaluation edits only its group's module (and
``docs/analysis/<group>.md``):

* :mod:`~thresy.analysis.commands.session`: one session in detail and sessions compared
  (``activity``, ``laps``, ``timeline``, ``stretch``, ``drift``, ``zones``, ``effort``,
  ``intervals``, ``intervals-compare``, ``compare``, ``similar``, ``sensor``).
* :mod:`~thresy.analysis.commands.recovery`: sleep, HRV, resting heart rate, readiness and the
  day's activity and stress (``night``, ``wellness``, ``day``, ``hrv``, ``rhr``, ``sleep``,
  ``readiness``, ``illness-watch``).
* :mod:`~thresy.analysis.commands.load`: volume, load and the plan (``load``, ``weeks``,
  ``months``, ``distribution``, ``consistency``, ``adherence``, ``quality``, ``taper``).
* :mod:`~thresy.analysis.commands.fitness`: markers over months and races (``bests``,
  ``records``, ``predict``, ``efficiency``, ``heat``, ``terrain``, ``fitness``,
  ``thresholds-estimate``, ``race-review``, ``grades``, ``segments …``, ``route …``).
* :mod:`~thresy.analysis.commands.sport`: sport-specific evaluations (ride power, climbs and
  cadence; pool swims, swim trends and CSS).
* :mod:`~thresy.analysis.commands.helpers`: finding things (``list``, ``catalog``).
* :mod:`~thresy.analysis.commands.common`: options and helpers every group uses
  (``--sport``, ``date_window``, ``doc_help``, ``quantity``).

Each command registers its catalog entry next to itself (:mod:`thresy.catalog`). Keep these
modules cheap to import: pandas, numpy and matplotlib only inside the command functions.
"""

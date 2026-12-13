"""The ``coach analysis`` commands, one module per catalog group.

``thresy.analysis.cli`` keeps the ``app`` that ``coach`` mounts and merges these modules' apps
into it, so a package that adds an evaluation edits only its group's module (and
``docs/analysis/<group>.md``):

* :mod:`~thresy.analysis.commands.session`: one session in detail (``activity``,
  ``intervals``, ``intervals-compare``, ``sensor``).
* :mod:`~thresy.analysis.commands.recovery`: sleep and wellness (``night``, ``wellness``).
* :mod:`~thresy.analysis.commands.load`: volume and load (``weeks``).
* :mod:`~thresy.analysis.commands.fitness`: markers over months (``grades``, ``segments …``,
  ``route …``).
* :mod:`~thresy.analysis.commands.sport`: sport-specific evaluations (none yet).
* :mod:`~thresy.analysis.commands.helpers`: finding things (``list``, ``catalog``).
* :mod:`~thresy.analysis.commands.common`: options and helpers every group uses.

Each command registers its catalog entry next to itself (:mod:`thresy.catalog`). Keep these
modules cheap to import: pandas, numpy and matplotlib only inside the command functions.
"""

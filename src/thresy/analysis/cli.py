"""``coach analysis ...``: the typer plugin of the analysis package.

The commands live in one module per catalog group (:mod:`thresy.analysis.commands`); this
module keeps the ``app`` that ``coach`` mounts and merges the group modules into it, so a
package that adds an evaluation never edits this file. The order below is the order of
``coach analysis --help``.

Heavy imports (pandas, numpy, matplotlib) happen inside the commands so ``coach --help`` stays
fast.
"""

from __future__ import annotations

import typer

from thresy.analysis.commands import fitness, helpers, load, recovery, session, sport
from thresy.analysis.commands.common import clean

app = typer.Typer(
    help=(
        "Analyse runs, intervals, segments, courses, sleep and training volume.\n\n"
        "Choose an activity with the ACTIVITY argument (an id, 'last', or a date YYYY-MM-DD; a "
        "date picks that day's longest run) or with --last / --date. Default: the most recent "
        "run with per-second data. Use 'coach analysis list' to find ids.\n\n"
        "Every command prints text, or JSON with --json. --plot also writes a PNG under "
        "COACH_WORKSPACE_DIR/out/ and prints its path (labels in COACH_LANGUAGE). Times are "
        "timer times (watch pauses excluded) unless labelled elapsed; paces are min:s per km. "
        "Definitions of every number: docs/analysis.md and the group files under "
        "docs/analysis/.\n\n"
        "Before writing SQL or a script for a question, look it up: "
        "'coach analysis catalog --search WORDS'."
    ),
    no_args_is_help=True,
)

GROUP_MODULES = (helpers, session, fitness, recovery, load, sport)
"""The command modules, in the order their commands are listed."""

for _module in GROUP_MODULES:
    app.registered_commands.extend(_module.app.registered_commands)
    app.registered_groups.extend(_module.app.registered_groups)

__all__ = ["GROUP_MODULES", "app", "clean"]

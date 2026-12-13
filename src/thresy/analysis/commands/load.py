"""``coach analysis`` commands of the load group: volume and training load over time.

``weeks`` (weekly volume and the year to date). Definitions: docs/analysis/load.md.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from thresy import catalog
from thresy.analysis.commands import common as c
from thresy.analysis.commands.common import AllTypesOption
from thresy.cli import JsonOption

app = typer.Typer()


# weeks ----------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis weeks [--weeks N] [--all-types]",
    question=(
        "How much was run per week (distance, time, ascent, runs, longest run), and how does the"
        " year to date compare with last year?"
    ),
    group="load",
    sports=("run",),
    outputs=("weeks", "ytd", "ytd_last_year", "distance_km", "time_s", "longest_km"),
    doc="docs/analysis/load.md#weeks",
)
@app.command()
def weeks(
    n_weeks: Annotated[int, typer.Option("--weeks", help="Number of weeks.")] = 12,
    all_types: AllTypesOption = False,
    json_out: JsonOption = False,
) -> None:
    """Weekly distance, time, ascent, runs and longest run; year-to-date totals.

    Weeks run Monday to Sunday; the year to date is compared with the same period last year.
    """
    from thresy.analysis import fmt
    from thresy.analysis import weeks as wk

    with c.session(json_out) as conn:
        result = wk.weeks(conn, c.today(), n_weeks, runs_only=not all_types)

    def text() -> str:
        def row(w: dict[str, Any], label: str) -> dict[str, Any]:
            return {
                "label": label,
                "runs": w["runs"],
                "km": fmt.num(w["distance_km"], 1),
                "time": fmt.duration(w["time_s"]),
                "up": fmt.num(w["ascent_m"]),
                "long": fmt.num(w["longest_km"], 1),
            }

        rows = [row(w, f"{w['from']} (W{w['week']:02d})") for w in result["weeks"]]
        rows += [
            row(result["ytd"], f"{result['today'].year} to date"),
            row(result["ytd_last_year"], f"{result['today'].year - 1} same period"),
        ]
        return fmt.table(
            rows,
            [
                ("label", "week from"),
                ("runs", "runs"),
                ("km", "km"),
                ("time", "time"),
                ("up", "up m"),
                ("long", "longest km"),
            ],
        )

    c.out(result, json_out, text)

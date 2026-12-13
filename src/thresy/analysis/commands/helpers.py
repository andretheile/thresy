"""``coach analysis`` helper commands: finding activities and finding the right evaluation.

``list`` (activities by date, sport, distance, hilliness and load; one SQL query) and
``catalog`` (which tested command answers a question). Neither imports pandas.
Definitions: docs/analysis.md.
"""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Any

import typer

from thresy import catalog
from thresy.analysis.commands import common as c
from thresy.analysis.commands.common import AllTypesOption
from thresy.cli import JsonOption, emit, fail

app = typer.Typer()


# list -----------------------------------------------------------------------------------------


class Sort(StrEnum):
    date = "date"
    distance = "distance"
    load = "load"
    duration = "duration"


FOOT_SPORTS = ("run", "walk")
"""Families whose speed the list shows as pace per km (thresy.sports.display_metric)."""


@catalog.evaluation(
    "coach analysis list [--days N] [--since D] [--sport S] [--name TEXT] [--with-records]",
    question=(
        "Which activities were there in a period, of a sport or with a name, and what are their"
        " ids, distance, time, pace, heart rate, ascent and training load?"
    ),
    group="helpers",
    sports="all",
    outputs=(
        "activities",
        "id",
        "sport",
        "distance_km",
        "moving_min",
        "ascent_m_per_km",
        "training_load",
        "avg_hr",
    ),
    doc="docs/analysis.md#list",
)
@catalog.evaluation(
    "coach analysis list --min-km K --max-km K --min-gain-per-km G --max-gain-per-km G",
    question=(
        "Which runs are comparable to a given one by distance and hilliness (ascent per km)?"
    ),
    group="helpers",
    sports="all",
    outputs=("activities", "distance_km", "ascent_m_per_km", "moving_min"),
    doc="docs/analysis.md#list",
)
@catalog.evaluation(
    "coach analysis list --sort load|distance|duration [--days N] [--limit N]",
    question=(
        "Which sessions of a period were the hardest (training load), the longest or the"
        " longest-lasting?"
    ),
    group="helpers",
    sports="all",
    outputs=("activities", "training_load", "distance_km", "moving_min"),
    doc="docs/analysis.md#list",
)
@app.command("list")
def list_cmd(
    since: Annotated[str | None, typer.Option(help="From this date (YYYY-MM-DD).")] = None,
    until: Annotated[str | None, typer.Option(help="Up to this date (YYYY-MM-DD).")] = None,
    days: Annotated[int | None, typer.Option(help="The last N days.")] = None,
    name: Annotated[str | None, typer.Option(help="Name contains this text.")] = None,
    activity_type: Annotated[
        str | None, typer.Option("--type", help="Garmin type, e.g. track_running.")
    ] = None,
    sport: Annotated[
        str | None,
        typer.Option(
            "--sport",
            help="Sport families, comma-separated (run,ride,swim,walk,...), or all."
            " Default: runs only, unless --type or --all-types is given.",
        ),
    ] = None,
    all_types: AllTypesOption = False,
    with_records: Annotated[
        bool, typer.Option("--with-records", help="Only activities with per-second data.")
    ] = False,
    min_km: Annotated[float | None, typer.Option("--min-km", help="At least this many km.")] = None,
    max_km: Annotated[float | None, typer.Option("--max-km", help="At most this many km.")] = None,
    min_gain_per_km: Annotated[
        float | None,
        typer.Option("--min-gain-per-km", help="At least this ascent per km (m, Garmin's gain)."),
    ] = None,
    max_gain_per_km: Annotated[
        float | None,
        typer.Option("--max-gain-per-km", help="At most this ascent per km (m, Garmin's gain)."),
    ] = None,
    sort: Annotated[
        Sort,
        typer.Option(
            "--sort",
            help="date (newest first), or the largest first: distance, load (training load),"
            " duration (moving time).",
        ),
    ] = Sort.date,
    limit: Annotated[int, typer.Option(help="At most this many (in --sort order).")] = 20,
    json_out: JsonOption = False,
) -> None:
    """Find activities: id, date, sport, name, distance, time, pace, heart rate, ascent, load.

    Runs only by default; --sport picks families (--sport all: every one). Rides, skiing and
    paddling show km/h in the pace column, swims pace per 100 m, rowing per 500 m. JSON adds per
    activity: sport, training_load, moving_min (moving time, else timer time), ascent_m_per_km
    (Garmin's elevation gain over the distance) and avg_speed_mps. Everything is filtered and
    sorted in one SQL query; no per-second data is read.
    """
    from thresy.analysis import fmt
    from thresy.analysis import listing as ls

    try:
        families = ls.parse_sports(sport)
    except ValueError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with c.session(json_out) as conn:
        start = c.parse_date(since)
        if days:
            start = c.today() - timedelta(days=days - 1)
        filters = ls.Filters(
            since=start,
            until=c.parse_date(until),
            sports=families,
            runs_only=sport is None and not all_types and activity_type is None,
            types=[activity_type] if activity_type else None,
            name=name,
            with_records=with_records,
            min_km=min_km,
            max_km=max_km,
            min_gain_per_km=min_gain_per_km,
            max_gain_per_km=max_gain_per_km,
        )
        found = ls.list_activities(conn, filters, sort=sort.value, limit=limit)

    def speed(a: dict[str, Any]) -> str:
        from thresy.sports import format_speed

        time_s, dist = a["moving_s"] or a["duration_s"], a["distance_m"]
        if a["sport"] in FOOT_SPORTS:
            return fmt.pace(time_s / dist * 1000 if dist and time_s else None)
        mps = a["avg_speed_mps"] or (dist / time_s if dist and time_s else None)
        return format_speed(mps, a["sport"]) or "-"

    def text() -> str:
        table = [
            {
                "id": a["id"],
                "date": fmt.when(a["start_local"] or a["local_date"]),
                "sport": a["sport"],
                "type": a["type"],
                "name": (a["name"] or "")[:40],
                "km": fmt.km(a["distance_m"]),
                "time": fmt.duration(a["moving_s"] or a["duration_s"]),
                "pace": speed(a),
                "hr": fmt.num(a["avg_hr"]),
                "up": fmt.num(a["elev_gain_m"]),
                "per_km": fmt.num(a["ascent_m_per_km"]),
                "load": fmt.num(a["training_load"]),
                "fit": "yes" if a["has_records"] else "-",
            }
            for a in found
        ]
        foot_only = all(a["sport"] in FOOT_SPORTS for a in found)
        cols = [
            ("id", "id"),
            ("date", "date"),
            ("sport", "sport"),
            ("type", "type"),
            ("name", "name"),
            ("km", "km"),
            ("time", "time"),
            ("pace", "pace" if foot_only else "pace/speed"),
            ("hr", "HR"),
            ("up", "up m"),
            ("per_km", "m/km"),
            ("load", "load"),
            ("fit", "records"),
        ]
        return fmt.table(table, cols)

    c.out({"activities": found}, json_out, text)


# catalog --------------------------------------------------------------------------------------

CATALOG_HELP = c.paragraphs(
    "Which tested coach command answers a question? Look here before you write SQL.",
    """One line per evaluation: the command with its main options, then the question it
    answers.""",
    """--search keeps entries in which every word occurs in the command, the question or the
    output keys (case does not matter; _ and - count as spaces; a word ending in s also matches
    without it). --group keeps one group: session, recovery, load, fitness, sport or helpers.
    --sport keeps the entries for that family and those for every sport (--sport all: only
    those for every sport).""",
    """--json prints one object: group, sport, search (the filters as given), count, and entries,
    each with name, command, question, group, sports (families, or all), outputs (the main JSON
    keys) and doc (where the numbers are defined). Read the command's --help before you use it.
    A question no entry answers: coach schema and coach sql, and keep the script if the question
    will come again (playbooks/scripts.md).""",
)


@catalog.evaluation(
    "coach analysis catalog [--search WORDS] [--group G] [--sport S]",
    question="Which tested coach command answers this question, before writing SQL or a script?",
    group="helpers",
    sports="all",
    outputs=("entries", "name", "question", "group", "sports", "outputs", "doc"),
    doc="docs/analysis.md#catalog",
)
@app.command("catalog", help=CATALOG_HELP)
def catalog_cmd(
    search: Annotated[
        str | None, typer.Option("--search", help="Words that must all occur.")
    ] = None,
    group: Annotated[
        str | None,
        typer.Option("--group", help="session, recovery, load, fitness, sport or helpers."),
    ] = None,
    sport: Annotated[
        str | None,
        typer.Option("--sport", help="A sport family (run, ride, swim, ...) or all."),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    catalog.load()
    try:
        found = catalog.entries(
            group=group.strip().lower() if group else None,
            sport=sport.strip().lower() if sport else None,
            search=search,
        )
    except ValueError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    data = {
        "group": group,
        "sport": sport,
        "search": search,
        "count": len(found),
        "entries": [e.as_dict() for e in found],
    }
    text = catalog.text(found) or (
        "no entry matches: try fewer or other words, or list a whole --group. For a question no"
        " entry answers, see coach schema and coach sql (and playbooks/scripts.md)."
    )
    emit(data, as_json=json_out, text=text)

"""Options and helpers shared by the ``coach analysis`` command modules.

* Options: :data:`ActivityArg`, :data:`LastOption`, :data:`DateOption`, :data:`PlotOption`,
  :data:`AllTypesOption`; :func:`sports` reads ``--sport`` (bad values exit with code 2) and
  :func:`date_window` the period of ``--days``/``--end`` or ``--since``/``--until``.
* Running: :func:`session` (a connection; known errors become ``error: ...``), :func:`out`
  (text or JSON), :func:`clean`, :func:`today`, :func:`select` (an activity).
* Text: :func:`doc_help` (the docstring as ``--help``, one line per paragraph),
  :func:`paragraphs`, :func:`quantity` (``1 day``, ``2 days``), :func:`sport_text`,
  :func:`selected_line`, :func:`plot_line`.

Heavy imports (pandas, numpy, matplotlib) happen inside the functions, so importing this module
stays cheap.
"""

from __future__ import annotations

import inspect
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer

from thresy.analysis.fmt import quantity as quantity  # re-exported for the command modules
from thresy.cli import emit, fail

ActivityArg = Annotated[
    str | None,
    typer.Argument(
        metavar="[ACTIVITY]",
        help="Activity id, 'last', or a date YYYY-MM-DD (default: the last run).",
        show_default=False,
    ),
]
LastOption = Annotated[bool, typer.Option("--last", help="The most recent run.")]
DateOption = Annotated[
    str | None, typer.Option("--date", help="The longest run on this local date (YYYY-MM-DD).")
]
PlotOption = Annotated[
    bool, typer.Option("--plot", help="Also write a PNG to COACH_WORKSPACE_DIR/out/.")
]
AllTypesOption = Annotated[
    bool, typer.Option("--all-types", help="Consider every activity type, not only runs.")
]


class Source(StrEnum):
    auto = "auto"
    laps = "laps"
    records = "records"


class Signal(StrEnum):
    speed = "speed"
    power = "power"


@contextmanager
def session(json_out: bool) -> Iterator[Any]:
    """A database connection; known errors become a clean ``error: ...`` exit."""
    from thresy import db
    from thresy.analysis.errors import AnalysisError
    from thresy.config import ConfigError

    try:
        with db.connect() as conn:
            yield conn
    except (AnalysisError, ConfigError, ValueError, FileNotFoundError) as exc:
        raise fail(str(exc), as_json=json_out) from exc


def clean(value: Any) -> Any:
    """JSON-ready copy: numpy scalars to Python, private ``_keys`` and NaN dropped.

    numpy is only consulted when something imported it already: without it loaded there are no
    numpy scalars to convert, and commands that need no numpy stay free of it."""
    import math

    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list | tuple):
        return [clean(v) for v in value]
    np = sys.modules.get("numpy")
    if np is not None and isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def out(data: dict[str, Any], json_out: bool, text: Callable[[], str]) -> None:
    if json_out:
        emit(clean(data), as_json=True)
    else:
        emit(None, as_json=False, text=text())


def settings() -> Any:
    from thresy.config import get_settings

    return get_settings()


def today() -> date:
    return datetime.now(settings().zone).date()


def select(conn: Any, ref: str | None, last: bool, on_date: str | None, **kw: Any) -> Any:
    from thresy.analysis.data import resolve_activity

    return resolve_activity(conn, ref, last=last, on_date=on_date, **kw)


def selected_line(sel: Any) -> str:
    line = f"{sel.activity.label}  [{sel.how}]"
    if sel.alternatives:
        others = ", ".join(
            f"{a.id} ({(a.distance_m or 0) / 1000:.1f} km)" for a in sel.alternatives
        )
        line += f"\nalso on that day: {others}"
    return line


def plot_line(path: Path | None) -> str:
    return f"\nplot: {path}" if path else ""


def parse_date(value: str | None) -> date | None:
    from thresy.analysis.errors import AnalysisError

    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise AnalysisError(f"not a date (YYYY-MM-DD): {value!r}") from exc


def paragraphs(*texts: str) -> str:
    """One line per paragraph, so the terminal wraps it cleanly. No square brackets: the help
    renderer would read them as markup."""
    return "\n\n".join(" ".join(p.split()) for p in texts)


def doc_help[F: Callable[..., Any]](function: F) -> F:
    """Decorator: the command's docstring as one line per paragraph (:func:`paragraphs`), so
    ``--help`` wraps it cleanly. Put it below ``@app.command()``."""
    doc = inspect.cleandoc(function.__doc__ or "")
    function.__doc__ = paragraphs(*doc.split("\n\n"))
    return function


def sports(text: str | None, json_out: bool) -> list[str] | None:
    """``--sport`` as :func:`thresy.analysis.shared.parse_sports` reads it (None: every
    family); a bad value exits with code 2."""
    from thresy.analysis.shared import parse_sports

    try:
        return parse_sports(text)
    except ValueError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc


def sport_text(label: Any) -> str:
    """The ``sport`` of a result for the text: ``every sport`` or ``run, ride``."""
    if label is None or label == "all":
        return "every sport"
    return label if isinstance(label, str) else ", ".join(label)


MAX_DAYS = 3660
"""The longest period :func:`date_window` accepts (about ten years)."""


def date_window(
    days: int | None,
    end: str | None,
    since: str | None = None,
    until: str | None = None,
    *,
    default_days: int,
) -> tuple[date, int]:
    """The last day and the number of days from ``--days``/``--end`` or ``--since``/``--until``.

    ``--until`` is ``--end`` under another name; ``--since`` replaces ``--days``. Raises
    ``ValueError`` (a bad option) for both of a pair, a date range that runs backwards, or a
    period outside 1 to :data:`MAX_DAYS` days."""
    from thresy.analysis.errors import AnalysisError

    if end and until and end != until:
        raise ValueError("give --end or --until, not both")
    if since and days is not None:
        raise ValueError("give --since or --days, not both")
    try:
        last = parse_date(until or end) or today()
        first = parse_date(since)
    except AnalysisError as exc:
        raise ValueError(str(exc)) from exc
    if first is not None:
        if first > last:
            raise ValueError(f"--since {first} lies after the last day {last}")
        days = (last - first).days + 1
    days = default_days if days is None else days
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"the period must be 1 to {MAX_DAYS} days, not {days}")
    return last, days

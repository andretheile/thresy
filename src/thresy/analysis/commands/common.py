"""Options and helpers shared by the ``coach analysis`` command modules.

Heavy imports (pandas, numpy, matplotlib) happen inside the functions, so importing this module
stays cheap.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer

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

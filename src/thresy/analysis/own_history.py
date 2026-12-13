"""A value against the athlete's own history: median, p10, p90, rank and n.

Every evaluation that says "fast for you" or "a high value for you" uses the same function and
the same JSON shape, so the coach reads them the same way everywhere::

    from thresy.analysis.own_history import own_history

    h = own_history(271.0, earlier_paces_s_per_km, better="lower")
    # {"value": 271.0, "n": 41, "median": 283.5, "p10": 266.0, "p90": 301.2,
    #  "rank": 4, "better": "lower"}

* ``series`` is the athlete's own values of the same measure (from SQL: aggregate in the
  database, never load many activities' samples). None and NaN are dropped; ``n`` counts the
  rest. Whether ``series`` contains ``value`` itself does not change the rank.
* ``p10``, ``median``, ``p90``: percentiles of ``series`` with linear interpolation between
  the sorted values (numpy's default), so ``p10`` is the low end whatever ``better`` says.
* ``rank``: 1 + the number of values in ``series`` strictly better than ``value``. 1 = as good
  as or better than every earlier one. ``better`` (``"higher"`` or ``"lower"``) has no default:
  for a pace in s/km lower is better, for a power higher.
* Without a value or with an empty series, the missing numbers are None.

Standard library only.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from typing import Any

OWN_HISTORY_KEYS: tuple[str, ...] = ("value", "n", "median", "p10", "p90", "rank", "better")
"""The keys of :func:`own_history`, in order."""
BETTER = ("higher", "lower")


def _finite(x: Any) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)


def percentile(sorted_values: list[float], q: float) -> float | None:
    """The ``q`` quantile (0..1) of already sorted values, interpolated linearly."""
    if not sorted_values:
        return None
    if not 0 <= q <= 1:
        raise ValueError(f"q must be between 0 and 1, not {q}")
    pos = q * (len(sorted_values) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def own_history(
    value: float | None,
    series: Iterable[float | None],
    *,
    better: str,
    digits: int | None = None,
) -> dict[str, Any]:
    """``value`` against ``series`` (see the module docstring). ``digits`` rounds the value and
    the percentiles."""
    if better not in BETTER:
        raise ValueError(f"better must be 'higher' or 'lower', not {better!r}")
    xs = sorted(float(x) for x in series if _finite(x))
    v = float(value) if _finite(value) else None

    rank = None
    if v is not None and xs:
        if better == "lower":
            rank = 1 + sum(1 for x in xs if x < v)
        else:
            rank = 1 + sum(1 for x in xs if x > v)
    stats = {
        "value": v,
        "n": len(xs),
        "median": percentile(xs, 0.5),
        "p10": percentile(xs, 0.1),
        "p90": percentile(xs, 0.9),
    }
    if digits is not None:
        stats = {
            k: x if k == "n" or x is None else round(float(x), digits) for k, x in stats.items()
        }
    return {**stats, "rank": rank, "better": better}


def own_history_text(h: dict[str, Any], show: Callable[[float], str] = lambda x: f"{x:g}") -> str:
    """One line: ``rank 4 against 41 values · median 4:44 · 80 % between 4:26 and 5:01``.

    ``show`` formats a value (a pace, a duration); rank 1 is the best."""
    if not h["n"]:
        return "no values to compare with"
    parts = []
    if h["rank"] is not None:
        parts.append(f"rank {h['rank']} against {h['n']} values")
    else:
        parts.append(f"{h['n']} values")
    parts.append(f"median {show(h['median'])}")
    parts.append(f"80 % between {show(h['p10'])} and {show(h['p90'])}")
    return " · ".join(parts)

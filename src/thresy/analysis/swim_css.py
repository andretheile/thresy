"""Critical swim speed (CSS) from a 400 m and a 200 m maximal effort.

Critical speed is the slope of the line of distance against time of maximal efforts, the
swimming form of Monod and Scherrer's critical power (Wakayoshi et al. 1992). With two efforts,
as swim coaches test it, ``CSS = (400 - 200) / (T400 - T200)`` in m/s, or as a pace
``(T400 - T200) / 2`` per 100 m (:func:`from_times`).

The two times come from (:func:`from_tests`, :func:`from_bests`):

* a **test**: ``--t400``/``--t200`` (times given directly), or ``--test400 ID``/``--test200 ID``
  (the fastest continuous 400 m and 200 m freestyle in that swim's lengths; one swim may hold
  both);
* otherwise the **bests**: the fastest continuous 400 m and 200 m freestyle in the pool swims
  of the window (:func:`thresy.analysis.swim_lengths.continuous_bests`). ``thresholds-estimate
  --sport swim`` uses the same function.

**Confidence**: ``normal`` for a test, and for bests from one session; ``lower`` for bests from
two sessions (a test of both on one day is sounder); ``low`` when the pair does not look like two
maximal efforts:

* the 400 m took no more than twice the 200 m (:data:`MIN_RATIO`): the 200 m was not faster per
  100 m than the 400 m, so it was not all-out and the CSS comes out too fast;
* the 400 m took more than :data:`MAX_RATIO` (2.4) times the 200 m: was the 400 m all-out?
* (bests) the fastest 200 m lies inside the fastest 400 m: there was no separate all-out 200 m.

The ratio limits are this project's plausibility check, not a published rule; most swimmers'
400 m takes about 2.05 to 2.2 times their 200 m.

Standard library only.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from thresy.analysis import fmt
from thresy.analysis.errors import AnalysisError
from thresy.analysis.swim_lengths import FREESTYLE_LIKE, continuous_bests, fastest, load_lengths

DISTANCES_M: tuple[float, float] = (200.0, 400.0)
MIN_RATIO = 2.0
MAX_RATIO = 2.4
DEFAULT_DAYS = 365
METHOD = "css_t400_t200"
METHOD_TEXT = "critical swim speed: (T400 - T200) / 2 per 100 m"
_TIME = re.compile(r"^(?:(\d+):)?(\d+(?:\.\d+)?)$")


def parse_time(text: str) -> float:
    """Seconds from ``6:05``, ``6:05.4`` or ``365``."""
    match = _TIME.match(text.strip())
    if not match:
        raise AnalysisError(f"not a time: {text!r} (use m:ss or seconds, e.g. 6:05)")
    seconds = int(match[1] or 0) * 60 + float(match[2])
    if seconds <= 0:
        raise AnalysisError(f"the time must be positive: {text!r}")
    return seconds


def from_times(t400: float, t200: float) -> dict[str, Any]:
    """CSS from the two times (module docstring), with the ratio check's notes."""
    if t400 <= t200:
        raise AnalysisError(
            f"the 400 m ({fmt.duration(t400)}) must take longer than the 200 m"
            f" ({fmt.duration(t200)})"
        )
    pace = (t400 - t200) / 2
    ratio = t400 / t200
    notes = []
    if ratio <= MIN_RATIO:
        notes.append(
            f"the 400 m took {ratio:.2f} times the 200 m (not more than {MIN_RATIO:g}): the 200 m"
            " was not faster per 100 m than the 400 m, so it was not all-out and the CSS is too"
            " fast"
        )
    elif ratio > MAX_RATIO:
        notes.append(
            f"the 400 m took {ratio:.2f} times the 200 m (more than {MAX_RATIO:g}): was the 400 m"
            " all-out?"
        )
    return {
        "t400_s": round(t400, 1),
        "t200_s": round(t200, 1),
        "ratio": round(ratio, 3),
        "css_mps": round(200 / (t400 - t200), 3),
        "pace_s_per_100m": round(pace, 1),
        "speed_text": f"{fmt.pace(pace)}/100m",
        "notes": notes,
    }


def _overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return (
        a["activity_id"] == b["activity_id"]
        and a["from_length"] <= b["to_length"]
        and b["from_length"] <= a["to_length"]
    )


def from_bests(conn: Any, since: date, until: date) -> dict[str, Any] | None:
    """CSS from the fastest continuous 200 m and 400 m freestyle of the window, or None."""
    best = continuous_bests(conn, since, until, DISTANCES_M, FREESTYLE_LIKE)
    if 200.0 not in best or 400.0 not in best:
        return None
    b200, b400 = best[200.0], best[400.0]
    if b400["time_s"] <= b200["time_s"]:
        return None
    out = from_times(b400["time_s"], b200["time_s"])
    same = b200["activity_id"] == b400["activity_id"]
    confidence = "normal" if same else "lower"
    if _overlap(b200, b400):
        out["notes"].append(
            "the fastest 200 m lies inside the fastest 400 m: no separate all-out 200 m, so the"
            " CSS is too fast"
        )
    if out["notes"]:
        confidence = "low"
    out.update(
        source="bests",
        same_session=same,
        confidence=confidence,
        valid_from=max(b200["local_date"], b400["local_date"]),
        evidence=[{"distance_m": d, "origin": "best", **best[d]} for d in DISTANCES_M],
    )
    return out


def _from_activity(conn: Any, activity_id: int, metres: float) -> dict[str, Any]:
    from thresy.analysis.data import get_activity
    from thresy.analysis.session_common import activity_extras
    from thresy.analysis.swim_lengths import pool_length

    activity = get_activity(conn, activity_id)
    if activity is None:
        raise AnalysisError(f"no activity with id {activity_id}")
    if activity.sport != "swim":
        raise AnalysisError(f"activity {activity_id} is a {activity.sport} activity, not a swim")
    item: dict[str, Any] = {
        "distance_m": metres,
        "origin": "test",
        "activity_id": activity_id,
        "local_date": activity.local_date,
        "name": activity.name,
        "time_s": None,
    }
    lengths = load_lengths(conn, activity_id)
    pool = pool_length(activity_extras(conn, activity_id), lengths)
    if not lengths or not pool:
        item["note"] = f"no pool lengths in activity {activity_id}"
        return item
    found = fastest(lengths, pool, metres, FREESTYLE_LIKE)
    item["pool_length_m"] = pool
    if found is None:
        item["note"] = f"no continuous {metres:.0f} m of freestyle in activity {activity_id}"
        return item
    item.update(found)
    return item


def from_tests(
    conn: Any,
    *,
    today: date,
    test400: int | None = None,
    test200: int | None = None,
    t400: float | None = None,
    t200: float | None = None,
) -> dict[str, Any]:
    """CSS from a test: each time given, or read from a swim (module docstring). Returns the
    result of :func:`from_times` with ``evidence``, or ``{"note": ...}`` when a swim does not
    hold the effort."""
    evidence = []
    times: dict[float, float] = {}
    for metres, given, activity_id in ((200.0, t200, test200), (400.0, t400, test400)):
        if given is not None:
            evidence.append({"distance_m": metres, "origin": "given", "time_s": round(given, 1)})
            times[metres] = given
            continue
        assert activity_id is not None
        item = _from_activity(conn, activity_id, metres)
        evidence.append(item)
        if item["time_s"] is not None:
            times[metres] = float(item["time_s"])
    notes = [e["note"] for e in evidence if e.get("note")]
    if notes:
        return {"source": "test", "evidence": evidence, "note": "; ".join(notes)}
    out = from_times(times[400.0], times[200.0])
    dates = [e["local_date"] for e in evidence if e.get("local_date")]
    from_swims = [e for e in evidence if e.get("activity_id")]
    ids = {e["activity_id"] for e in from_swims}
    if len(from_swims) == 2 and _overlap(from_swims[0], from_swims[1]):
        out["notes"].append(
            "the 200 m lies inside the 400 m of the same swim: no separate all-out 200 m"
        )
    out.update(
        source="test",
        same_session=(len(ids) == 1 and len(from_swims) == 2) if from_swims else None,
        confidence="low" if out["notes"] else "normal",
        valid_from=max(dates) if dates else today,
        evidence=evidence,
    )
    return out


def _evidence_text(e: dict[str, Any]) -> str:
    text = f"{e['distance_m']:.0f} m {fmt.duration(e.get('time_s'))}"
    if e.get("activity_id"):
        where = f"swim {e['activity_id']} on {e['local_date']}"
        if e.get("from_length"):
            where += f", lengths {e['from_length']}-{e['to_length']}"
        text += f" ({where})"
    elif e.get("origin") == "given":
        text += " (given)"
    return text


def format_text(result: dict[str, Any]) -> str:
    """The text of ``coach analysis css``."""
    s = result.get("css")
    if s is None:
        lines = [f"critical swim speed: {result['note']}"]
        lines += [f"  {_evidence_text(e)}" for e in result.get("evidence") or []]
        return "\n".join(lines)
    origin = "the test" if s["source"] == "test" else f"the bests since {result['from']}"
    lines = [
        f"critical swim speed from {origin}: {s['text']} ({s['css_mps']:.3f} m/s),"
        f" confidence {s['confidence']}"
    ]
    lines.append("  " + ", ".join(_evidence_text(e) for e in s["evidence"]))
    lines += [f"  {note}" for note in s["notes"]]
    if s["source"] == "bests" and not s["same_session"]:
        lines.append("  from two sessions: a test of both in one session is sounder")
    cur = s["current"]
    lines.append(
        f"  in force: {cur['text']}, {cur['source']} from {cur['valid_from']}"
        if cur
        else "  in force: none stored"
    )
    lines.append(f"  {s['command']}")
    return "\n".join(lines)

"""``coach analysis finger-strength``: the athlete's finger strength over time, from the hangs
logged with ``coach hangboard test`` and ``coach hangboard log``.

* **Tests**: every reference test (:mod:`thresy.hangboard.history`) with its raw result, its S20
  and the grade it suggests in ``scale``; the best test of each day counts, and its change
  against the previous test day and the first.
* **Retest**: days since the last test, and whether a retest is due (older than
  :data:`thresy.hangboard.rules.S20_MAX_AGE_DAYS`).
* **Calibration**: per grip, the model's factor (prior), the athlete's personal factor and the
  number of efforts behind it.
* **Volume**: per week, sessions, hang groups, sets, hangs and time under tension.
* **Plan**: the planned hangboard workouts since the window began: done (status done, or hangs
  logged with ``--planned``), skipped, missed (their day has passed) and to come.

Definitions: docs/analysis/sport.md#finger-strength and docs/hangboard.md.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from thresy.analysis import fmt
from thresy.analysis.errors import AnalysisError
from thresy.hangboard import grades, history, rules
from thresy.tools.dates import short, week_start

DEFAULT_WEEKS = 12
HANGBOARD_KIND = "hangboard"


def _rows(conn: Any, today: date) -> list[dict[str, Any]]:
    import psycopg

    from thresy.hangboard import store

    try:
        return store.set_rows(conn, last=today)
    except psycopg.errors.UndefinedTable as exc:
        raise AnalysisError("the hangboard tables are missing: run coach db migrate") from exc


def _planned(conn: Any, first: date) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT p.id, p.date, p.title, p.status, p.manual_id, p.activity_id,
                  EXISTS (SELECT 1 FROM hangboard_sets s WHERE s.planned_id = p.id) AS logged
             FROM planned_workouts p
            WHERE p.kind = %s AND p.date >= %s AND p.status <> 'moved'
            ORDER BY p.date, p.id""",
        (HANGBOARD_KIND, first),
    ).fetchall()
    return [dict(r) for r in rows]


def tests_table(results: Sequence[history.TestResult], scale: str) -> list[dict[str, Any]]:
    """Every reference test, oldest first; ``counts`` marks the best of its day, which carries
    the changes."""
    best = history.best_by_day(results)
    counted = {r.hang.id for r in best}
    index = {r.hang.id: i for i, r in enumerate(best)}
    out = []
    for r in results:
        h = r.hang
        row: dict[str, Any] = {
            "date": h.date,
            "set_id": h.id,
            "board": h.board,
            "test": r.test_id,
            "grip": h.grip,
            "hands": h.hands,
            "seconds": h.hang_s,
            "added_kg": h.added_kg,
            "body_weight_kg": h.body_weight_kg,
            "load_pct": round(h.load_pct, 1),
            "s20_pct": round(r.s20, 1),
            "grade": grades.grade_for_s20(r.s20).as_dict(scale),
            "counts": h.id in counted,
            "change_previous_pct": None,
            "change_first_pct": None,
        }
        if h.id in counted:
            change = history.change(best, index[h.id])
            if change["previous"]:
                row["change_previous_pct"] = change["previous"]["change_pct"]
                row["change_first_pct"] = change["first"]["change_pct"]
        out.append(row)
    return out


def weekly(hangs: Sequence[history.Hang], first: date, today: date) -> list[dict[str, Any]]:
    """Per week (Monday first) from ``first`` to ``today``: sessions, groups, sets, hangs and
    time under tension."""
    weeks = []
    monday = week_start(first)
    while monday <= today:
        inside = [h for h in hangs if monday <= h.date < monday + timedelta(days=7)]
        weeks.append(
            {
                "week": monday,
                "sessions": len({h.session for h in inside}),
                "groups": len(inside),
                "sets": sum(h.sets for h in inside),
                "hangs": sum(h.hangs for h in inside),
                "time_under_tension_s": round(sum(h.tut_s for h in inside), 1),
                "tests": sum(1 for h in inside if h.protocol == "test"),
            }
        )
        monday += timedelta(days=7)
    return weeks


def plan_summary(workouts: Sequence[Mapping[str, Any]], today: date) -> dict[str, Any]:
    """Planned hangboard workouts: done, skipped, missed (day passed, not done), to come."""
    counts = {"planned": len(workouts), "done": 0, "skipped": 0, "missed": 0, "to_come": 0}
    listed = []
    for w in workouts:
        if w["status"] == "done" or w["logged"]:
            state = "done"
        elif w["status"] == "skipped":
            state = "skipped"
        elif w["date"] < today:
            state = "missed"
        else:
            state = "to_come"
        counts[state] += 1
        listed.append({**w, "state": state})
    return {**counts, "workouts": listed}


def finger_strength(
    conn: Any, *, today: date, weeks: int = DEFAULT_WEEKS, scale: str = "font"
) -> dict[str, Any]:
    if weeks < 1:
        raise AnalysisError("--weeks is at least 1")
    scale = grades.check_scale(scale)
    rows = _rows(conn, today)
    hangs = [history.Hang.from_row(r) for r in rows]
    results = history.tests(hangs)
    best = history.best_by_day(results)
    first = week_start(today) - timedelta(days=7 * (weeks - 1))
    calibrations = history.calibrate(hangs, results)
    latest = None
    if best:
        last = best[-1]
        change = history.change(best, len(best) - 1)
        grade = grades.grade_for_s20(last.s20)
        fitted = grades.line()
        latest = {
            "date": last.date,
            "test": last.test_id,
            "board": last.hang.board,
            "s20_pct": round(last.s20, 1),
            "grade": grade.as_dict(scale),
            "grade_sd_ircra": round(fitted.residual_sd / fitted.slope, 1),
            "change_previous_pct": change["previous"]["change_pct"] if change["previous"] else None,
            "change_first_pct": change["first"]["change_pct"] if change["first"] else None,
            "first_date": best[0].date,
        }
    return {
        "today": today,
        "scale": scale,
        "weeks": weeks,
        "from": first,
        "tests": tests_table(results, scale),
        "latest": latest,
        "retest": {**history.due(results, today), "max_age_days": rules.S20_MAX_AGE_DAYS},
        "calibration": [
            c.as_dict() for _, c in sorted(calibrations.items(), key=lambda item: item[0])
        ],
        "volume": weekly(hangs, first, today),
        "plan": plan_summary(_planned(conn, first), today),
        "hangs_logged": len(hangs),
    }


def _signed(value: float | None) -> str:
    return "-" if value is None else f"{value:+.1f}".replace("-", "−")


def format_text(result: Mapping[str, Any]) -> str:
    scale = result["scale"]
    name = grades.SCALE_NAMES[scale]
    if not result["hangs_logged"]:
        return (
            "No hangs logged yet. Record a finger-strength test with coach hangboard test (the"
            " board's tests: coach hangboard board KEY) and log sessions with coach hangboard"
            " log."
        )
    lines = [
        "Finger strength. S20: the two-arm 10 s maximum on a 20 mm edge, half crimp, as % of"
        " body weight (docs/hangboard.md).",
        "",
    ]
    tests = result["tests"]
    if tests:
        table = [
            {
                "date": short(t["date"]),
                "test": t["test"] + ("" if t["counts"] else " *"),
                "result": f"{t['seconds']:g} s {_kg(t['added_kg'])} @ {t['body_weight_kg']:g} kg",
                "load": f"{t['load_pct']:.1f}",
                "s20": f"{t['s20_pct']:.1f}",
                "grade": t["grade"]["label"],
                "change": _signed(t["change_previous_pct"]) if t["counts"] else "",
            }
            for t in tests
        ]
        columns = [
            ("date", "date"),
            ("test", "test"),
            ("result", "result"),
            ("load", "load %"),
            ("s20", "S20 %"),
            ("grade", name),
            ("change", "change"),
        ]
        lines.append(fmt.table(table, columns))
        if any(not t["counts"] for t in tests):
            lines.append("* not the best test of its day (the best counts).")
    else:
        lines.append(
            "No finger-strength test yet: coach hangboard test TEST (coach hangboard board KEY"
            " lists the board's tests)."
        )
    latest = result["latest"]
    if latest:
        g = latest["grade"]
        text = (
            f"Latest: S20 {latest['s20_pct']:.1f} % on {short(latest['date'])}, {name}"
            f" {g['label']} (approximate, about ±{latest['grade_sd_ircra']:g} IRCRA steps)"
        )
        if latest["change_previous_pct"] is not None:
            text += (
                f"; {_signed(latest['change_previous_pct'])} since the previous test,"
                f" {_signed(latest['change_first_pct'])} since the first"
                f" ({short(latest['first_date'])})"
            )
        lines += ["", text + "."]
    retest = result["retest"]
    if retest["last_test"] is not None:
        state = "due now" if retest["due"] else f"due after {short(retest['due_on'])}"
        lines.append(
            f"Retest: the last test was {retest['days_since']} days ago; {state} (every"
            f" {retest['max_age_days'] / 7:g} weeks at the latest; a plan needs a current test)."
        )
    calibration = result["calibration"]
    if calibration:
        lines += [
            "",
            f"Grip calibration (factor: share of S20 held on the grip; the model counts as"
            f" {rules.PRIOR_WEIGHT:g} efforts):",
        ]
        table = [
            {
                "grip": f"{c['grip']}" + (" one arm" if c["hands"] == 1 else ""),
                "board": c["board"],
                "prior": f"{c['prior']:.3f}",
                "personal": f"{c['personal']:.3f}",
                "efforts": c["efforts"],
                "untested": c["without_test"] or "",
            }
            for c in calibration
        ]
        lines.append(
            fmt.table(
                table,
                [
                    ("grip", "grip"),
                    ("board", "board"),
                    ("prior", "model"),
                    ("personal", "personal"),
                    ("efforts", "efforts"),
                    ("untested", "no test near"),
                ],
            )
        )
    lines += ["", f"Weekly volume, last {result['weeks']} weeks:"]
    table = [
        {
            "week": short(w["week"]),
            "sessions": w["sessions"],
            "sets": w["sets"],
            "hangs": w["hangs"],
            "tut": fmt.duration(w["time_under_tension_s"]) if w["hangs"] else "-",
        }
        for w in result["volume"]
    ]
    lines.append(
        fmt.table(
            table,
            [
                ("week", "week of"),
                ("sessions", "sessions"),
                ("sets", "sets"),
                ("hangs", "hangs"),
                ("tut", "under tension"),
            ],
        )
    )
    plan = result["plan"]
    if plan["planned"]:
        lines += [
            "",
            f"Hangboard plan since {short(result['from'])}: {plan['planned']} planned,"
            f" {plan['done']} done, {plan['skipped']} skipped, {plan['missed']} missed,"
            f" {plan['to_come']} to come.",
        ]
    return "\n".join(lines)


def _kg(value: float) -> str:
    if value == 0:
        return "bw"
    return f"{value:+g} kg".replace("-", "−")


__all__ = ["DEFAULT_WEEKS", "finger_strength", "format_text", "plan_summary", "weekly"]

"""Where the dashboard's data comes from: the database (:class:`DbSource`) or the synthetic
demo athlete (:class:`thresy.web.demo.DemoSource`), behind one interface (:class:`Source`).

:class:`DbSource` answers through the same library functions as the ``coach`` commands
(``thresy.analysis``, ``thresy.tools.plan``, ``thresy.tools.races``), so the page and the coach
never disagree. Where no such function exists, the small read helpers below fill the gap
(marked "web helper"); they only read, and only summary tables, never the per-second samples
of more than one activity.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import pandas as pd

from thresy.analysis.data import Activity, Conn
from thresy.analysis.segments import SegmentDef


class Source(Protocol):
    """Everything the pages read. Return shapes are those of the library functions named."""

    zone: ZoneInfo
    demo: bool

    def now(self) -> datetime: ...
    def today(self) -> date: ...

    def night(self, wake_date: date) -> dict[str, Any]:
        """``thresy.analysis.night.night``."""

    def wellness(self, end: date, days: int) -> dict[str, Any]:
        """``thresy.analysis.wellness.trend``."""

    def weeks(self, today: date, n_weeks: int) -> dict[str, Any]:
        """``thresy.analysis.weeks.weeks`` (runs only)."""

    def plan_week(self, monday: date, weeks: int, today: date) -> dict[str, Any]:
        """``thresy.tools.plan.week``."""

    def runs(
        self, *, since: date | None = None, until: date | None = None, limit: int | None = None
    ) -> list[Activity]:
        """``thresy.analysis.data.find_activities`` (runs, newest first)."""

    def run_years(self) -> list[dict[str, Any]]:
        """Web helper: ``[{year, runs, distance_m}]``, newest first."""

    def activity(self, activity_id: int) -> Activity | None: ...
    def activity_extra(self, activity_id: int) -> dict[str, Any]:
        """Web helper: summary columns the ``Activity`` dataclass leaves out."""

    def records(self, activity_id: int) -> pd.DataFrame:
        """``thresy.analysis.data.load_records``."""

    def laps(self, activity_id: int, first_ts: pd.Timestamp | None) -> pd.DataFrame:
        """``thresy.analysis.data.load_laps``."""

    def daily_distance(self, since: date, until: date) -> list[tuple[date, float]]:
        """Web helper: running metres per local date (days with runs only)."""

    def races(self, today: date) -> list[dict[str, Any]]:
        """``thresy.tools.races.listing(which="all")``."""

    def segments(self) -> list[SegmentDef]:
        """``thresy.analysis.segments.list_segments``."""

    def segment_history(self, seg: SegmentDef) -> dict[str, Any]:
        """``thresy.analysis.segments.history`` over the cached efforts."""

    def activity_efforts(self, activity_id: int) -> list[dict[str, Any]]:
        """Web helper: cached segment efforts of one activity, with the segment's name."""

    def planned_for(self, activity_id: int) -> list[dict[str, Any]]:
        """Web helper: planned workouts linked to one activity."""

    def coach_message(self) -> dict[str, Any] | None:
        """Web helper: the latest morning briefing or run debrief that was sent."""

    def state(self) -> dict[str, Any]:
        """Web helper: ``sync_status``, ``garmin_auth``, ``garmin_rate_limit`` and
        ``backup_status`` from ``sync_state``."""

    def counts(self) -> dict[str, Any]:
        """Web helper: how much the database holds."""

    # every sport ---------------------------------------------------------------------------------

    def sport_counts(self) -> dict[str, int]:
        """Web helper: sessions per sport family over everything stored (``training_log``, so
        sessions logged in chat count as well), the most frequent first."""

    def sport_weeks(self, today: date, n_weeks: int) -> dict[str, Any]:
        """``thresy.analysis.weeks.weeks`` with ``by_sport=True`` (every family)."""

    def activity_years(self, sport: str | None) -> list[dict[str, Any]]:
        """Web helper: ``[{year, count, time_s, distance_m}]`` of one family (None: every
        family), newest first (``training_log``)."""

    def sessions(self, sport: str | None, since: date, until: date) -> list[dict[str, Any]]:
        """Web helper: the ``training_log`` rows of one family (None: every family) between two
        local dates, with the activity's name (None for logged sessions), newest first."""

    def sport_extras(self, activity_id: int) -> dict[str, Any]:
        """``thresy.analysis.session_common.activity_extras``."""

    def sport_summary(
        self, activity: Activity, extras: dict[str, Any], df: pd.DataFrame
    ) -> dict[str, Any]:
        """``thresy.analysis.activity.summarize`` plus ``session_activity.add_sport``, as
        ``coach analysis activity`` reports a session that is not a run."""

    def swim(self, activity: Activity, extras: dict[str, Any]) -> dict[str, Any]:
        """``thresy.analysis.session_activity.swim_summary``."""

    def lengths(self, activity_id: int) -> list[dict[str, Any]]:
        """Web helper: the pool lengths of one swim (``activity_lengths``), in order."""

    def gear(self) -> dict[str, list[dict[str, Any]]]:
        """Web helper: ``{"shoes": [...], "bikes": [...]}`` from the views ``shoes`` and
        ``bikes``; retired gear last, then the newest first."""


# -- the database ----------------------------------------------------------------------------------


class DbSource:
    """Reads one connection (role ``coach_ro``); one instance per request."""

    demo = False

    def __init__(self, conn: Conn, zone: ZoneInfo, *, now: datetime | None = None) -> None:
        self.conn = conn
        self.zone = zone
        self._now = now

    def now(self) -> datetime:
        return self._now or datetime.now(UTC)

    def today(self) -> date:
        return self.now().astimezone(self.zone).date()

    def night(self, wake_date: date) -> dict[str, Any]:
        from thresy.analysis import night

        return night.night(self.conn, wake_date, self.zone)

    def wellness(self, end: date, days: int) -> dict[str, Any]:
        from thresy.analysis import wellness

        return wellness.trend(self.conn, end, days)

    def weeks(self, today: date, n_weeks: int) -> dict[str, Any]:
        from thresy.analysis import weeks

        return weeks.weeks(self.conn, today, n_weeks)

    def plan_week(self, monday: date, weeks: int, today: date) -> dict[str, Any]:
        from thresy.tools import plan

        return plan.week(self.conn, monday, weeks=weeks, today=today)

    def runs(
        self, *, since: date | None = None, until: date | None = None, limit: int | None = None
    ) -> list[Activity]:
        from thresy.analysis import data

        return data.find_activities(self.conn, since=since, until=until, limit=limit)

    def run_years(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT extract(year FROM local_date)::int AS year, count(*) AS runs,"
            " coalesce(sum(distance_m), 0) AS distance_m"
            " FROM activities WHERE is_run GROUP BY 1 ORDER BY 1 DESC"
        ).fetchall()
        return [
            {"year": int(r["year"]), "runs": int(r["runs"]), "distance_m": float(r["distance_m"])}
            for r in rows
        ]

    def activity(self, activity_id: int) -> Activity | None:
        from thresy.analysis import data

        return data.get_activity(self.conn, activity_id)

    def activity_extra(self, activity_id: int) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT aerobic_te, anaerobic_te, training_load, calories, vo2max, total_sets,"
            " total_reps FROM activities WHERE id = %s",
            (activity_id,),
        ).fetchone()
        return dict(row) if row else {}

    def records(self, activity_id: int) -> pd.DataFrame:
        from thresy.analysis import data

        return data.load_records(self.conn, activity_id)

    def laps(self, activity_id: int, first_ts: pd.Timestamp | None) -> pd.DataFrame:
        from thresy.analysis import data

        return data.load_laps(self.conn, activity_id, first_ts)

    def daily_distance(self, since: date, until: date) -> list[tuple[date, float]]:
        rows = self.conn.execute(
            "SELECT local_date, sum(distance_m) AS m FROM activities"
            " WHERE is_run AND local_date BETWEEN %s AND %s AND distance_m > 0"
            " GROUP BY local_date ORDER BY local_date",
            (since, until),
        ).fetchall()
        return [(r["local_date"], float(r["m"])) for r in rows]

    def races(self, today: date) -> list[dict[str, Any]]:
        from thresy.tools import races

        return races.listing(self.conn, today=today, which="all")

    def segments(self) -> list[SegmentDef]:
        from thresy.analysis import segments

        return segments.list_segments(self.conn)

    def segment_history(self, seg: SegmentDef) -> dict[str, Any]:
        from thresy.analysis import segments

        cached = segments.cached_efforts(self.conn, seg.key)
        efforts = [{"activity_id": aid, **e} for aid, items in cached.items() for e in items]
        efforts.sort(key=lambda e: e["start_utc"])
        return segments.history(self.conn, seg, efforts)

    def activity_efforts(self, activity_id: int) -> list[dict[str, Any]]:
        from thresy.analysis import segments

        rows = self.conn.execute(
            "SELECT e.segment_key, s.name AS segment, e.start_utc, e.duration_s, e.dist_m,"
            " e.gain_m, e.avg_hr, e.max_hr, e.hr_last60, e.pace_s_per_km"
            " FROM segment_efforts e JOIN segments s ON s.key = e.segment_key"
            " WHERE e.activity_id = %s ORDER BY e.start_utc",
            (activity_id,),
        ).fetchall()
        return [segments.with_derived(dict(r)) for r in rows]

    def planned_for(self, activity_id: int) -> list[dict[str, Any]]:
        from thresy.tools import plan

        rows = self.conn.execute(
            f"SELECT {plan.COLUMNS} FROM planned_workouts WHERE activity_id = %s ORDER BY id",
            (activity_id,),
        ).fetchall()
        return [{**dict(r), "target": dict(r["target"] or {})} for r in rows]

    def coach_message(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT m.ts, m.text, r.trigger FROM messages m JOIN agent_runs r ON r.id = m.run_id"
            " WHERE m.direction = 'out' AND m.kind = 'text' AND m.text IS NOT NULL"
            " AND (r.trigger LIKE %s OR r.trigger LIKE %s OR r.trigger LIKE %s)"
            " ORDER BY m.ts DESC, m.id DESC LIMIT 1",
            ("%morning_briefing%", "%post_run%", "%post_session%"),
        ).fetchone()
        return dict(row) if row else None

    def state(self) -> dict[str, Any]:
        keys = ("sync_status", "garmin_auth", "garmin_rate_limit", "backup_status")
        rows = self.conn.execute(
            "SELECT key, value FROM sync_state WHERE key = ANY(%s)", (list(keys),)
        ).fetchall()
        found = {r["key"]: r["value"] for r in rows}
        return {k: dict(found[k]) if isinstance(found.get(k), dict) else {} for k in keys}

    def counts(self) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT count(*) FILTER (WHERE is_run) AS runs,"
            " count(*) FILTER (WHERE is_run AND has_records) AS with_records,"
            " min(local_date) FILTER (WHERE is_run) AS first_run,"
            " max(local_date) FILTER (WHERE is_run) AS last_run FROM activities"
        ).fetchone()
        nights = self.conn.execute(
            "SELECT count(*) AS n FROM wellness_daily WHERE sleep_s > 0"
        ).fetchone()
        logged = self.conn.execute("SELECT count(*) AS n FROM manual_sessions").fetchone()
        return {
            **dict(row),
            "nights": int(nights["n"]) if nights else 0,
            "logged": int(logged["n"]) if logged else 0,
        }

    # every sport ---------------------------------------------------------------------------------

    def sport_counts(self) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT sport, count(*) AS n FROM training_log GROUP BY sport ORDER BY 2 DESC, 1"
        ).fetchall()
        return {r["sport"]: int(r["n"]) for r in rows}

    def sport_weeks(self, today: date, n_weeks: int) -> dict[str, Any]:
        from thresy.analysis import weeks

        return weeks.weeks(self.conn, today, n_weeks, by_sport=True)

    def activity_years(self, sport: str | None) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT extract(year FROM local_date)::int AS year, count(*) AS n,"
            " coalesce(sum(coalesce(nullif(moving_s, 0), duration_s)), 0) AS time_s,"
            " coalesce(sum(distance_km), 0) * 1000 AS distance_m"
            " FROM training_log WHERE (%(sport)s::text IS NULL OR sport = %(sport)s)"
            " GROUP BY 1 ORDER BY 1 DESC",
            {"sport": sport},
        ).fetchall()
        return [
            {
                "year": int(r["year"]),
                "count": int(r["n"]),
                "time_s": float(r["time_s"]),
                "distance_m": float(r["distance_m"]),
            }
            for r in rows
        ]

    def sessions(self, sport: str | None, since: date, until: date) -> list[dict[str, Any]]:
        # Sessions logged in chat (source 'manual', coach manual) have no id and no row in
        # activities: their kind and note come from manual_sessions through manual_id. A pool
        # swim's speed over its active lengths is the one its page shows (swim_summary).
        rows = self.conn.execute(
            f"SELECT {', '.join('t.' + c for c in SESSION_COLUMNS)}, a.name,"
            " m.kind AS logged_kind, m.note, a.pool_length_m, l.active, l.active_s"
            " FROM training_log t"
            " LEFT JOIN activities a ON a.id = t.id"
            " LEFT JOIN manual_sessions m ON m.id = t.manual_id"
            " LEFT JOIN LATERAL ("
            "  SELECT count(*) FILTER (WHERE length_type = 'active') AS active,"
            "  sum(duration_s) FILTER (WHERE length_type = 'active') AS active_s"
            "  FROM activity_lengths WHERE activity_id = t.id AND t.sport = 'swim'"
            " ) l ON true"
            " WHERE t.local_date BETWEEN %(since)s AND %(until)s"
            " AND (%(sport)s::text IS NULL OR t.sport = %(sport)s)"
            " ORDER BY t.local_date DESC, t.start_local DESC NULLS LAST, t.id, t.manual_id",
            {"since": since, "until": until, "sport": sport},
        ).fetchall()
        return [_session(dict(r)) for r in rows]

    def sport_extras(self, activity_id: int) -> dict[str, Any]:
        from thresy.analysis.session_common import activity_extras

        return activity_extras(self.conn, activity_id)

    def sport_summary(
        self, activity: Activity, extras: dict[str, Any], df: pd.DataFrame
    ) -> dict[str, Any]:
        return summarize_sport(self.conn, activity, extras, df)

    def swim(self, activity: Activity, extras: dict[str, Any]) -> dict[str, Any]:
        from thresy.analysis import session_activity

        return session_activity.swim_summary(self.conn, activity, extras)

    def lengths(self, activity_id: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            f"SELECT {', '.join(LENGTH_COLUMNS)} FROM activity_lengths"
            " WHERE activity_id = %s ORDER BY length_no",
            (activity_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def gear(self) -> dict[str, list[dict[str, Any]]]:
        out = {}
        for view in ("shoes", "bikes"):
            rows = self.conn.execute(
                f"SELECT {', '.join(GEAR_COLUMNS)} FROM {view}"
                " ORDER BY (upper(coalesce(status, '')) = 'RETIRED'),"
                " first_use_date DESC NULLS LAST, name, uuid"
            ).fetchall()
            out[view] = [_gear(dict(r)) for r in rows]
        return out


SESSION_COLUMNS = (
    "id", "start_utc", "start_local", "local_date", "sport", "type", "distance_km", "duration_s",
    "moving_s", "avg_hr", "elev_gain_m", "avg_power_w", "has_records", "source", "manual_id",
    "rpe", "srpe_load",
)  # fmt: skip
"""The ``training_log`` columns of an activities list (the view's contract keeps them)."""

LENGTH_COLUMNS = (
    "length_no", "start_utc", "duration_s", "elapsed_s", "length_type", "stroke", "strokes",
    "avg_speed_mps", "avg_stroke_rate",
)  # fmt: skip

GEAR_COLUMNS = (
    "uuid", "name", "brand", "model", "status", "first_use_date", "max_distance_km",
    "total_distance_km", "total_activities",
)  # fmt: skip


def swim_speed(active: int, active_s: float, pool_m: float | None) -> float | None:
    """A pool swim's speed over its active lengths, as ``session_activity.swim_summary``
    computes it (None without lengths or pool length)."""
    return active * pool_m / active_s if active and pool_m and active_s > 0 else None


def _session(row: dict[str, Any]) -> dict[str, Any]:
    """A list row with plain numbers: ``distance_m`` instead of ``distance_km``, ``manual``
    for a session logged in chat, and a pool swim's ``swim_speed_mps`` over its active
    lengths."""
    km = row.pop("distance_km")
    row["distance_m"] = float(km) * 1000 if km is not None else None
    for key in ("duration_s", "moving_s", "avg_hr", "elev_gain_m", "avg_power_w", "srpe_load"):
        if row.get(key) is not None:
            row[key] = float(row[key])
    row["swim_speed_mps"] = swim_speed(
        int(row.pop("active") or 0), float(row.pop("active_s") or 0), row.pop("pool_length_m")
    )
    row["manual"] = row.get("source") == "manual"
    row["has_records"] = bool(row.get("has_records"))
    return row


def _gear(row: dict[str, Any]) -> dict[str, Any]:
    for key in ("max_distance_km", "total_distance_km"):
        if row.get(key) is not None:
            row[key] = float(row[key])
    row["retired"] = (row.get("status") or "").upper() == "RETIRED"
    return row


def summarize_sport(
    conn: Any, activity: Activity, extras: dict[str, Any], df: pd.DataFrame
) -> dict[str, Any]:
    """What ``coach analysis activity`` computes for a session that is neither a run nor a
    swim: the summary with the sport's split length, plus the sport's own values."""
    from thresy.analysis import activity as act
    from thresy.analysis import session_activity as sa

    sport = extras.get("sport") or activity.sport
    result = act.summarize(activity, df, split_m=sa.split_length(sport))
    return sa.add_sport(conn, result, activity, sport, extras, df)


def parse_utc(value: Any) -> datetime | None:
    """A timestamp from ``sync_state`` (ISO text) or the database, as aware UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())

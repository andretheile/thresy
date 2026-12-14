"""The database path of the dashboard against the demo path.

The demo athlete is loaded into the test database; :class:`thresy.web.source.DbSource` (the
read-only role, through the ``coach`` library functions) must then answer like
:class:`thresy.web.demo.DemoSource`, and the rendered pages must be the same. This keeps the
demo honest and checks the database queries of the dashboard against realistic data.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

import numpy as np
import pytest

from thresy import db
from thresy.web import activities, pages
from thresy.web.demo import DEMO_NOW, DEMO_ZONE, DemoSource
from thresy.web.i18n import Lang
from thresy.web.render import Renderer
from thresy.web.source import DbSource

from . import demo_db

pytestmark = pytest.mark.db

EN = Lang.get("en")


@pytest.fixture(scope="module")
def loaded(test_db: Any) -> Any:
    """The full demo athlete in the session's test database."""
    with db.connect(test_db.app_url) as conn:
        tables = [
            r["tablename"]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                " AND tablename <> 'schema_migrations'"
            ).fetchall()
        ]
        conn.execute(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE")
        demo_db.load(conn, "full", "en")
    yield test_db
    with db.connect(test_db.app_url) as conn:
        conn.execute(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE")


@pytest.fixture
def sources(loaded: Any) -> Any:
    demo = DemoSource("full", "en")
    with db.connect_ro(loaded.ro_url) as conn:
        yield DbSource(conn, DEMO_ZONE, now=DEMO_NOW), demo


def normalise(value: Any) -> Any:
    """Floats rounded (the database stores some columns as ``real``)."""
    if isinstance(value, dict):
        return {k: normalise(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [normalise(v) for v in value]
    if isinstance(value, float):
        return round(value, 2)
    return value


def test_weeks_and_years(sources: Any) -> None:
    dbs, demo = sources
    today = demo.today()
    assert normalise(dbs.weeks(today, 26)) == normalise(demo.weeks(today, 26))
    assert normalise(dbs.run_years()) == normalise(demo.run_years())
    since = today - timedelta(days=500)
    assert normalise(dbs.daily_distance(since, today)) == normalise(
        demo.daily_distance(since, today)
    )


def test_wellness_and_nights(sources: Any) -> None:
    dbs, demo = sources
    today = demo.today()
    assert normalise(dbs.wellness(today, 84)) == normalise(demo.wellness(today, 84))
    for day in (today, today - timedelta(days=30)):
        a, b = dbs.night(day), demo.night(day)
        for key in ("synced", "sleep_synced_at", "sleep", "garmin_hrv", "resting_hr", "levels"):
            assert normalise(a[key]) == normalise(b[key]), key
    missing = today + timedelta(days=1)
    assert dbs.night(missing)["latest_synced"] == demo.night(missing)["latest_synced"] == today


def test_plan_races_runs_and_messages(sources: Any) -> None:
    dbs, demo = sources
    today = demo.today()
    monday = today - timedelta(days=today.weekday())
    for start in (monday, monday - timedelta(days=14)):
        a, b = dbs.plan_week(start, 2, today), demo.plan_week(start, 2, today)
        for day_a, day_b in zip(a["days"], b["days"], strict=True):
            for w in day_a["workouts"] + day_b["workouts"]:
                w.pop("created_at", None), w.pop("updated_at", None)
        assert normalise(a) == normalise(b)
    assert normalise(dbs.races(today)) == normalise(demo.races(today))
    assert dbs.runs(limit=20) == demo.runs(limit=20)
    assert dbs.coach_message()["text"] == demo.coach_message()["text"]
    assert normalise(dbs.state()) == normalise(demo.state())


def test_debrief_of_another_sport_is_read(loaded: Any) -> None:
    """The overview shows a debrief of a session that is not a run (trigger post_session) like
    a run's, and still ignores other messages of the coach."""
    with db.connect(loaded.app_url) as conn, conn.transaction(force_rollback=True):
        session = conn.execute("SELECT id FROM agent_sessions LIMIT 1").fetchone()["id"]
        for minutes, trigger, text in ((5, "post_session", "A steady swim."), (9, "chat", "Hi")):
            ts = DEMO_NOW + timedelta(minutes=minutes)
            run = conn.execute(
                "INSERT INTO agent_runs (session_id, trigger, runner, status, started_at)"
                " VALUES (%s, %s, 'fake', 'done', %s) RETURNING id",
                (session, trigger, ts),
            ).fetchone()
            conn.execute(
                "INSERT INTO messages (ts, chat_id, direction, kind, text, transport, run_id)"
                " VALUES (%s, 'demo', 'out', 'text', %s, 'fake', %s)",
                (ts, text, run["id"]),
            )
        source = DbSource(conn, DEMO_ZONE, now=DEMO_NOW)
        assert source.coach_message()["trigger"] == "post_session"
        coach = pages.overview_page(source, EN, coach_name="Thresy")["coach"]
        assert coach["kind"] == "Debrief" and coach["short"] == "A steady swim."


def test_segments(sources: Any) -> None:
    dbs, demo = sources
    assert dbs.segments() == demo.segments()
    for seg in demo.segments():
        a, b = dbs.segment_history(seg), demo.segment_history(seg)
        assert a["count"] == b["count"]
        assert a["best"]["duration_s"] == pytest.approx(b["best"]["duration_s"], abs=0.01)
        assert a["efforts"][-1]["start_local"] == b["efforts"][-1]["start_local"]
    run = demo.segment_history(demo.segments()[0])["efforts"][-1]["activity_id"]
    assert len(dbs.activity_efforts(run)) == len(demo.activity_efforts(run))


def test_records_of_one_run(sources: Any) -> None:
    dbs, demo = sources
    run = next(a for a in dbs.runs() if a.has_records)
    a, b = dbs.records(run.id), demo.records(run.id)
    assert len(a) == len(b)
    for col in ("t", "dist", "speed", "hr", "alt", "lat", "lon", "timer"):
        assert np.allclose(a[col].to_numpy(float), b[col].to_numpy(float), atol=0.05), col
    first = a["ts"].iloc[0]
    assert len(dbs.laps(run.id, first)) == len(demo.laps(run.id, first))


def sport_ids(demo: DemoSource) -> dict[str, int]:
    """The demo athlete's latest session of each kind, by Garmin type (with per-second data
    where the kind has any)."""
    latest: dict[str, dict[str, Any]] = {}
    for a in demo.data.activities:
        if a["has_records"] or not latest.get(a["type"], {}).get("has_records"):
            latest[a["type"]] = a
    return {k: a["id"] for k, a in latest.items()}


def test_sports(sources: Any) -> None:
    dbs, demo = sources
    today = demo.today()
    assert dbs.sport_counts() == demo.sport_counts()
    assert len(demo.sport_counts()) >= 5
    assert normalise(dbs.sport_weeks(today, 12)) == normalise(demo.sport_weeks(today, 12))
    for sport in (None, "run", "ride", "swim", "walk", "strength", "climb", "mobility"):
        assert normalise(dbs.activity_years(sport)) == normalise(demo.activity_years(sport))
        since = date(today.year, 1, 1)
        a, b = dbs.sessions(sport, since, today), demo.sessions(sport, since, today)
        assert normalise(a) == normalise(b), sport
    for activity_id in sport_ids(demo).values():
        assert dbs.activity(activity_id) == demo.activity(activity_id)
        assert normalise(dbs.sport_extras(activity_id)) == normalise(demo.sport_extras(activity_id))
        assert normalise(dbs.activity_extra(activity_id)) == normalise(
            demo.activity_extra(activity_id)
        )
    swim = demo.activity(sport_ids(demo)["lap_swimming"])
    assert swim is not None
    assert normalise(dbs.lengths(swim.id)) == normalise(demo.lengths(swim.id))
    extras = demo.sport_extras(swim.id)
    assert normalise(dbs.swim(swim, extras)) == normalise(demo.swim(swim, extras))
    assert normalise(dbs.gear()) == normalise(demo.gear())


def test_logged_sessions(sources: Any) -> None:
    """Sessions logged in chat (manual_sessions, training_log rows with source 'manual'): in
    the lists with kind, RPE, sRPE and note, in the hours by sport, the counts and the plan."""
    dbs, demo = sources
    today = demo.today()
    rows = [r for r in dbs.sessions(None, date(today.year, 1, 1), today) if r["manual"]]
    assert len(rows) == len(demo.data.manual)
    assert {r["sport"] for r in rows} == {"climb", "strength", "mobility"}
    assert all(r["id"] is None and r["manual_id"] for r in rows)
    unrated = next(r for r in rows if r["rpe"] is None)
    assert unrated["srpe_load"] is None and unrated["logged_kind"] == "gym"
    rated = next(r for r in rows if r["rpe"] is not None)
    assert rated["srpe_load"] == rated["rpe"] * rated["duration_s"] / 60
    weeks = dbs.sport_weeks(today, 12)
    logged_s = sum(
        m["duration_s"] for m in demo.data.manual if m["date"] >= weeks["weeks"][0]["from"]
    )
    assert sum(w["manual_sessions"] for w in weeks["weeks"]) == len(demo.data.manual)
    climb = sum(
        p["time_s"] for w in weeks["weeks"] for p in w["per_sport"] if p["sport"] == "climb"
    )
    assert 0 < climb <= logged_s
    assert dbs.counts()["logged"] == demo.counts()["logged"] == len(demo.data.manual)
    monday = today - timedelta(days=today.weekday())
    week = dbs.plan_week(monday, 1, today)
    done = [w for d in week["days"] for w in d["workouts"] if w["manual_id"]]
    assert [w["status"] for w in done] == ["done"]
    assert week["totals"]["manual_sessions"] == 1


def test_records_and_summary_of_a_ride(sources: Any) -> None:
    dbs, demo = sources
    ride = demo.activity(sport_ids(demo)["indoor_cycling"])
    assert ride is not None and ride.has_records
    a, b = dbs.records(ride.id), demo.records(ride.id)
    for col in ("t", "dist", "speed", "hr", "power", "cad_rpm", "timer"):
        assert np.allclose(a[col].to_numpy(float), b[col].to_numpy(float), atol=0.05), col
    extras = demo.sport_extras(ride.id)
    from_db, from_demo = dbs.sport_summary(ride, extras, a), demo.sport_summary(ride, extras, b)
    assert normalise(from_db["power"]) == normalise(from_demo["power"])
    assert from_db["power"]["if_tss_source"] == "garmin"
    assert len(from_db["splits"]) == len(from_demo["splits"])


def strip_volatile(html: str) -> str:
    return re.sub(r'name="token" value="[^"]+"', "", html)


SPORT_PAGES = {
    "activities": None,
    "rides": "ride",
    "swims": "swim",
    "strength": "strength",
    "climbing": "climb",
    "mobility": "mobility",
    "indoor_cycling": None,
    "road_biking": None,
    "lap_swimming": None,
    "hiking": None,
    "strength_training": None,
    "gear": None,
}


@pytest.mark.parametrize(
    "page", ["today", "trends", "races", "segments", "data", "runs", "run", *SPORT_PAGES]
)
def test_pages_are_the_same(sources: Any, page: str) -> None:
    dbs, demo = sources
    renderer = Renderer(EN)
    run_id = next(a.id for a in dbs.runs() if a.has_records)
    ids = sport_ids(demo)

    def sport_page(s: Any, kind: str) -> tuple[str, dict[str, Any]]:
        if kind in ids:
            context = activities.activity_page(s, EN, ids[kind])
        elif kind == "gear":
            context = activities.gear_page(s, EN)
            context["template"] = "gear.html"
        else:
            context = activities.activities_page(s, EN, SPORT_PAGES[kind], None)
        assert context is not None
        return context.pop("template"), context

    if page in SPORT_PAGES:
        template, from_db_context = sport_page(dbs, page)
        _, from_demo_context = sport_page(demo, page)
        from_db = strip_volatile(renderer.render(template, from_db_context))
        from_demo = strip_volatile(renderer.render(template, from_demo_context))
        assert from_db == from_demo
        return
    build = {
        "today": ("overview.html", lambda s: pages.overview_page(s, EN, coach_name="Thresy")),
        "trends": ("trends.html", lambda s: pages.trends_page(s, EN)),
        "races": ("races.html", lambda s: pages.races_page(s, EN)),
        "segments": ("segments.html", lambda s: pages.segments_page(s, EN)),
        "data": ("data.html", lambda s: pages.data_page(s, EN)),
        "runs": ("runs.html", lambda s: pages.runs_page(s, EN, None)),
        "run": ("run.html", lambda s: pages.run_page(s, EN, run_id)),
    }
    template, fn = build[page]
    from_db = strip_volatile(renderer.render(template, fn(dbs)))
    from_demo = strip_volatile(renderer.render(template, fn(demo)))
    assert from_db == from_demo

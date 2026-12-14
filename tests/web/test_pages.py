"""The pages, charts, texts and the static demo, without a database."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from markupsafe import escape
from typer.testing import CliRunner

from thresy.cli import get_app
from thresy.web import activities, charts, pages, text
from thresy.web.demo import DEMO_NOW, DemoSource, build
from thresy.web.export import export_pages, single_page
from thresy.web.i18n import TEXTS, Lang
from thresy.web.render import Renderer
from thresy.web.security import parse_password_hash, verify_password

EN, DE = Lang.get("en"), Lang.get("de")


def esc(text: str) -> str:
    """A text as it appears in the HTML."""
    return str(escape(text))


@pytest.fixture(scope="module")
def full() -> DemoSource:
    return DemoSource("full", "en")


@pytest.fixture(scope="module")
def new() -> DemoSource:
    return DemoSource("new", "en")


def render_all(source: DemoSource, lang: Lang) -> dict[str, str]:
    r = Renderer(lang)
    run = next(a for a in source.runs() if a.has_records)
    out = {
        "today": r.render("overview.html", pages.overview_page(source, lang, coach_name="Thresy")),
        "runs": r.render("runs.html", pages.runs_page(source, lang, None)),
        "run": r.render("run.html", pages.run_page(source, lang, run.id)),
        "trends": r.render("trends.html", pages.trends_page(source, lang)),
        "races": r.render("races.html", pages.races_page(source, lang)),
        "segments": r.render("segments.html", pages.segments_page(source, lang)),
        "data": r.render("data.html", pages.data_page(source, lang)),
    }
    old = next((a for a in source.runs() if not a.has_records), None)
    if old is not None:
        out["old_run"] = r.render("run.html", pages.run_page(source, lang, old.id))
    return out


# -- the demo athlete ------------------------------------------------------------------------------


def test_demo_is_deterministic() -> None:
    build.cache_clear()
    a = build("full", "en")
    build.cache_clear()
    b = build("full", "en")
    assert [x["distance_m"] for x in a.activities] == [x["distance_m"] for x in b.activities]
    assert a.wellness == b.wellness


def test_demo_is_plausible(full: DemoSource) -> None:
    data = full.data
    runs = [a for a in data.activities if a["is_run"]]
    assert len(runs) > 300
    assert all(240 < (a["moving_s"] / (a["distance_m"] / 1000)) < 420 for a in runs)
    assert len(data.races) == 2 and len(data.segments) == 2
    assert full.night(full.today())["synced"]
    week = full.plan_week(full.today() - timedelta(days=full.today().weekday()), 1, full.today())
    assert week["totals"]["planned"] >= 4
    assert full.coach_message()["trigger"] == "morning_briefing"


def test_demo_records_match_the_summary(full: DemoSource) -> None:
    run = next(a for a in full.runs() if a.has_records)
    df = full.records(run.id)
    assert abs(df["dist"].iloc[-1] - run.distance_m) < 1
    assert abs(df["hr"].mean() - run.avg_hr) < 1


# -- pages -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("lang", [EN, DE], ids=["en", "de"])
def test_every_page_renders(full: DemoSource, lang: Lang) -> None:
    html = render_all(full, lang)
    assert "Riverside Half Marathon" in html["today"] or "Halbmarathon" in html["today"]
    assert "<svg" in html["run"] and "profile-data" in html["run"]
    assert esc(lang.t("no_records")) in html["old_run"]
    for name, page in html.items():
        assert "Traceback" not in page, name
        assert page.count("<html") == 1, name


def test_overview_content(full: DemoSource) -> None:
    ctx = pages.overview_page(full, EN, coach_name="Coach")
    night = ctx["night"]
    assert night["state"] == "synced"
    assert night["hrv"]["state"] in ("in", "below", "above")
    assert ctx["today_plan"] and ctx["today_plan"][0]["status"] == "planned"
    assert ctx["coach"]["who"] == "Coach said"
    assert ctx["race"]["days"] == (date(2030, 5, 26) - full.today()).days
    assert len(ctx["recent"]) == 5
    assert ctx["notices"] == []


def test_new_athlete_pages_look_intended(new: DemoSource) -> None:
    html = render_all(new, EN)
    assert esc(EN.t("night_pending_title")) in html["today"]
    assert esc(EN.t("today_no_plan")) in html["today"]
    assert esc(EN.t("coach_none")) in html["today"]
    assert esc(EN.t("races_none")) in html["races"]
    assert esc(EN.t("segments_none")) in html["segments"]
    assert esc(EN.t("trends_empty")) in html["trends"]  # too few nights for the recovery trends
    ctx = pages.overview_page(new, EN, coach_name="Thresy")
    assert ctx["volume"]["avg4"] == ""  # no four-week average before four weeks of running
    assert len(pages.trim_weeks(new.weeks(new.today(), 26)["weeks"])) == pages.MIN_WEEKS_SHOWN


# -- every sport -----------------------------------------------------------------------------------


def latest_of(source: DemoSource, type_key: str) -> int:
    """The latest session of a Garmin type, with per-second data where the type has any."""
    found = [a for a in source.data.activities if a["type"] == type_key]
    return ([a for a in found if a["has_records"]] or found)[-1]["id"]


def render_context(context: dict[str, Any] | None, lang: Lang = EN) -> str:
    assert context is not None
    context = dict(context)
    return Renderer(lang).render(context.pop("template"), context)


def test_demo_has_other_sports(full: DemoSource) -> None:
    counts = full.sport_counts()
    assert {"run", "ride", "swim", "walk", "strength"} <= set(counts)
    assert next(iter(counts)) == "run"  # most sessions are runs
    rides = [a for a in full.data.activities if a["type"] == "indoor_cycling"]
    assert all(a["norm_power_w"] and a["intensity_factor"] and a["tss"] for a in rides)
    assert any(a["has_records"] for a in rides)
    swim = full.data.lengths[latest_of(full, "lap_swimming")]
    assert {x["length_type"] for x in swim} == {"active", "idle"}
    assert full.gear()["shoes"][-1]["retired"]


def test_runs_keep_their_ids_and_numbers() -> None:
    """The other sports come from their own random stream and ids: the runs, plan, nights,
    races and segments of the demo are those of 0.2.0."""
    data = build("full", "en")
    runs = [a for a in data.activities if a["is_run"]]
    assert runs[0]["id"] == 7_000_001 and max(a["id"] for a in runs) < 7_200_000
    assert min(data.sessions) == 7_200_001
    assert all(
        a["id"] < 7_200_000
        for a in data.activities
        if a["type"] == "road_biking" and a["name"] == "Evening ride"
    )


@pytest.mark.parametrize("lang", [EN, DE], ids=["en", "de"])
def test_every_sport_page_renders(full: DemoSource, lang: Lang) -> None:
    for sport in (None, "run", "ride", "swim", "walk", "strength"):
        html = render_context(activities.activities_page(full, lang, sport, None), lang)
        assert "Traceback" not in html and 'class="runs"' in html, sport
    other = [a["id"] for a in full.data.activities if a["sport"] != "run"]
    for activity_id in other:
        html = render_context(activities.activity_page(full, lang, activity_id), lang)
        assert html.count("<html") == 1, activity_id
    html = render_context({**activities.gear_page(full, lang), "template": "gear.html"}, lang)
    assert esc(lang.t("retired")) in html


def test_ride_page(full: DemoSource) -> None:
    ctx = activities.activity_page(full, EN, latest_of(full, "indoor_cycling"))
    assert ctx is not None and ctx["template"] == "activity.html"
    labels = {s["label"] for s in ctx["stats"]}
    assert {"Avg power", "Normalized power", "IF", "TSS", "Cadence"} <= labels
    assert ctx["hero"][2]["unit"] == "km/h"
    assert ctx["power_note"] == EN.t("power_from_garmin")
    assert ctx["profile_data"]["keys"] == ["speed", "power", "cad", "hr"]  # indoors: no altitude
    assert "track" not in ctx  # no GPS on the trainer
    outdoor = activities.activity_page(full, EN, latest_of(full, "road_biking"))
    assert outdoor is not None and outdoor["track"] and outdoor["splits"]
    assert outdoor["profile_data"]["keys"] == ["speed", "cad", "hr", "alt"]
    html = render_context(outdoor)
    assert 'id="profile-data"' in html and "km/h" in html


def test_swim_page(full: DemoSource) -> None:
    ctx = activities.activity_page(full, EN, latest_of(full, "lap_swimming"))
    assert ctx is not None
    assert ctx["hero"][2]["unit"] == "/100 m"
    assert any(s["rest"] for s in ctx["sets"]) and any(not s["rest"] for s in ctx["sets"])
    assert ctx["lengths"][0]["n"] == 1
    html = render_context(ctx)
    assert esc(EN.t("every_length")) in html and "Freestyle" in html


def test_time_sports_are_told_by_time(full: DemoSource) -> None:
    ctx = activities.activity_page(full, EN, latest_of(full, "strength_training"))
    assert ctx is not None
    assert [h["label"] for h in ctx["hero"]] == ["Time", "Avg HR"]
    assert {"Sets", "Reps"} <= {s["label"] for s in ctx["stats"]}
    assert not ctx["records_note"]
    rows = activities.activities_page(full, EN, "strength", None)
    assert rows is not None
    row = rows["months"][0]["rows"][0]
    assert row["unit"] == "" and ":" in row["big"]


def test_activities_list(full: DemoSource) -> None:
    ctx = activities.activities_page(full, EN, None, None)
    assert ctx is not None
    assert ctx["title"] == "Activities in 2030"
    assert [f["sport"] for f in ctx["filters"]] == [
        None, "run", "ride", "swim", "walk", "climb", "strength", "mobility",
    ]  # fmt: skip
    rows = [r for m in ctx["months"] for r in m["rows"]]
    assert {r["kind"] for r in rows} == {"run", "activity"}
    assert all(r["sport_label"] for r in rows)
    assert {r["name"] for r in rows if r["manual"]} == {"Bouldering", "Gym", "Yoga"}
    rides = activities.activities_page(full, EN, "ride", 2029)
    assert rides is not None and rides["title"] == "Rides in 2029"
    assert all(r["sport_label"] is None for m in rides["months"] for r in m["rows"])
    assert "km" in rides["total"]
    runs = activities.activities_page(full, EN, "run", None)
    assert runs is not None and runs["template"] == "runs.html"
    assert activities.activities_page(full, EN, "curling", None) is None


def logged_rows(source: DemoSource) -> list[dict[str, Any]]:
    ctx = activities.activities_page(source, EN, None, 2030)
    assert ctx is not None
    return [r for m in ctx["months"] for r in m["rows"] if r["manual"]]


def test_logged_sessions_in_the_list(full: DemoSource) -> None:
    """Sessions logged in chat: their kind, time, RPE and sRPE, a short note, no page."""
    rows = logged_rows(full)
    bouldering = next(r for r in rows if r["name"] == "Bouldering")
    assert bouldering["id"] is None and bouldering["unit"] == "h"
    assert bouldering["facts"][0].startswith("RPE ") and bouldering["facts"][1].startswith("sRPE ")
    gym = next(r for r in rows if r["name"] == "Gym")
    assert gym["facts"] == [] and gym["big"] == "0:55"  # not rated: no RPE, no sRPE
    yoga = next(r for r in rows if r["name"] == "Yoga")
    assert yoga["facts"] == ["RPE 3", "sRPE 150"] and yoga["note"] == "Hips and hamstrings"
    long_note = next(m for m in full.data.manual if len(m["note"] or "") > activities.NOTE_CHARS)
    shown = {r["note"] for r in rows}
    assert long_note["note"] not in shown and "Slab & overhang circuit" in shown
    html = render_context(activities.activities_page(full, EN, None, 2030))
    assert "Slab &amp; overhang circuit" in html  # escaped
    # no link and no chevron on a logged row
    item = html[html.index("Hips and hamstrings") - 1200 : html.index("Hips and hamstrings")]
    item = item[item.rindex("<li>") :]
    assert "href=" not in item and "chev" not in item


def test_a_logged_note_is_escaped(full: DemoSource) -> None:
    source = DemoSource("full", "en")
    note = {**source.data.manual[-1], "note": "<b>hard</b> & <script>x</script>"}
    source.data = replace(source.data, manual=[*source.data.manual[:-1], note])
    html = render_context(activities.activities_page(source, EN, "climb", None))
    assert "&lt;b&gt;hard&lt;/b&gt; &amp; &lt;script&gt;x&lt;/script&gt;" in html
    assert "<script>x" not in html


def test_a_swim_has_one_pace(full: DemoSource) -> None:
    """The list shows the pace of the swim's page: over the active lengths when there are
    lengths, else distance over moving time."""
    ctx = activities.activities_page(full, EN, "swim", None)
    assert ctx is not None
    rows = [r for m in ctx["months"] for r in m["rows"]]
    assert rows
    for row in rows:
        page = activities.activity_page(full, EN, row["id"])
        assert page is not None
        hero = page["hero"][2]
        assert f"{hero['value']} {hero['unit']}" in row["facts"], row["id"]
    swim = next(a for a in full.data.activities if a["id"] == rows[0]["id"])
    without = DemoSource("full", "en")
    lengths = {k: v for k, v in without.data.lengths.items() if k != swim["id"]}
    without.data = replace(without.data, lengths=lengths)
    row = activities.activities_page(without, EN, "swim", None)["months"][0]["rows"][0]
    t = swim["moving_s"] or swim["duration_s"]
    assert EN.pace(activities.swim_pace(swim["distance_m"] / t)) + " /100 m" in row["facts"]


def test_a_workout_done_by_a_logged_session(full: DemoSource) -> None:
    ctx = pages.overview_page(full, EN, coach_name="Thresy")
    monday = ctx["week"]["days"][0]
    bouldering = next(w for w in monday["workouts"] if w["title"] == "Bouldering")
    assert bouldering["status"] == "done" and bouldering["manual_id"]
    logged = next(m for m in full.data.manual if m["id"] == bouldering["manual_id"])
    line = f"Bouldering · {EN.hm_short(logged['duration_s'])} h · RPE {logged['rpe']}"
    assert monday["logged"] == [line]
    html = Renderer(EN).render("overview.html", ctx)
    assert f"{line} (logged)" in html
    counts = {r["label"]: r["value"] for r in pages.data_page(full, EN)["count_rows"]}
    assert counts[EN.t("count_logged")] == str(len(full.data.manual))
    climbs = sum(1 for m in full.data.manual if m["sport"] == "climb")
    assert f"Climbing {climbs}" in counts[EN.t("count_sports")]


def test_runner_sees_the_pages_of_0_2_0(new: DemoSource) -> None:
    """An athlete who only runs: no sport tabs, no hours by sport, the navigation says Runs."""
    ctx = pages.overview_page(new, EN, coach_name="Thresy")
    assert ctx["sport"] is None and not ctx["multisport"]
    html = render_all(new, EN)
    assert esc(EN.t("sport_hours")) not in html["today"]
    assert "sport-tabs" not in html["runs"]
    assert 'href="/runs"' in html["today"] and 'href="/activities"' not in html["today"]


def test_overview_hours_by_sport(full: DemoSource) -> None:
    ctx = pages.overview_page(full, EN, coach_name="Thresy")
    sport = ctx["sport"]
    assert sport is not None
    assert [x["key"] for x in sport["legend"]] == ["run", "ride", "swim", "other"]
    assert "Walk" in sport["legend"][-1]["inside"] and "Strength" in sport["legend"][-1]["inside"]
    assert len(sport["table"]) == 12 and sport["columns"][0] == "Run"
    assert {x["name"] for x in sport["this_week"]} == {"Run", "Ride", "Swim", "Climb"}
    assert "Climb" in sport["legend"][-1]["inside"] and "Mobility" in sport["legend"][-1]["inside"]
    # bouldering is logged in chat: the table and a note say how much of the time that is
    assert sport["logged_total"] and all(row["logged"] for row in sport["table"])
    monday = full.today() - timedelta(days=full.today().weekday())
    this_week = sum(m["duration_s"] for m in full.data.manual if m["date"] >= monday)
    assert sport["table"][-1]["logged"] == EN.hm_short(this_week)
    html = render_all(full, EN)["today"]
    assert esc(EN.t("sport_hours")) in html and "bar-sport s-ride" in html
    assert 'href="/activities"' in html


def test_sport_hours_chart_stacks_with_gaps() -> None:
    weeks = [
        {
            "week": 15,
            "from": date(2030, 4, 8),
            "to": date(2030, 4, 14),
            "time_s": 3 * 3600,
            "per_sport": [
                {"sport": "run", "time_s": 3600},
                {"sport": "ride", "time_s": 3600},
                {"sport": "strength", "time_s": 1800},
                {"sport": "walk", "time_s": 1800},
            ],
        }
    ]
    svg = str(charts.sport_hours(weeks, EN, w=358, today=date(2030, 4, 18)))
    ET.fromstring(svg)
    rects = re.findall(
        r'<rect class="bar-sport s-(\w+)" x="[^"]+" y="([^"]+)" width="[^"]+" height="([^"]+)"', svg
    )
    assert [r[0] for r in rects] == ["run", "ride"]
    run_top = float(rects[0][1])
    ride_bottom = float(rects[1][1]) + float(rects[1][2])
    assert run_top - ride_bottom == pytest.approx(2, abs=0.11)  # a 2 px gap
    assert 'class="bar-sport s-other"' in svg  # walk and strength together, on top
    assert "Strength 0:30" in svg and "3:00 h" in svg


def test_speed_formats() -> None:
    assert EN.speed(10.0, "ride") == ("36.0", "km/h")
    assert DE.speed(10.0, "ride") == ("36,0", "km/h")
    assert EN.speed(1000 / 275, "run") == ("4:35", "/km")
    assert EN.speed(100 / 105, "swim") == ("1:45", "/100 m")
    assert EN.speed(500 / 120, "row") == ("2:00", "/500 m")
    assert EN.speed(3.0, "strength") is None
    assert EN.speed(None, "ride") is None


def test_trouble_is_shown_calmly_and_honestly() -> None:
    source = DemoSource("trouble", "en")
    ctx = pages.overview_page(source, EN, coach_name="Thresy")
    titles = [n["title"] for n in ctx["notices"]]
    assert titles == [EN.t("notice_auth_title"), EN.t("notice_backup_title")]
    assert ctx["night"]["state"] == "pending" and ctx["night"]["blocked"]
    assert not ctx["sync"]["ok"]
    html = Renderer(EN).render("overview.html", ctx)
    assert esc(EN.t("night_blocked_text")) in html
    assert "sync-pill is-off" in html
    data = Renderer(EN).render("data.html", pages.data_page(source, EN))
    assert "quota is exceeded" in data
    assert pages.overview_page(DemoSource("full", "en"), EN, coach_name="T")["sync"]["ok"]


def test_excerpt_keeps_words_and_drops_markdown() -> None:
    short, more = text.excerpt(
        "**Today:** easy `5 km`, [details](https://x.org) " + "word " * 100, 40
    )
    assert more and short.endswith("…")
    assert not any(mark in short for mark in ("**", "`", "[", "]("))
    assert short.startswith("Today: easy 5 km, details")
    assert text.excerpt("short", 40) == ("short", False)


DEBRIEF_WITH_TABLE = """Nice and **easy** yesterday. The blocks were clean:

| Block | Pace | HR |
|---|---:|---:|
| 1 | 3:56 | 164 |
| 2 | 3:58 | 166 |

Sunday is the key session."""


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (DEBRIEF_WITH_TABLE, "Nice and easy yesterday. The blocks were clean…"),
        ("Two things:\n\n- sleep\n- eat\n\nThat is all.", "Two things…"),
        ("Look:\n\n```\ncode\n```", "Look…"),
        ("Intro.\n\n> a quote", "Intro."),
        ("| a | b |\n|---|---|\n| 1 | 2 |\n\nAfter the table.", "After the table."),
        ("- only\n- a list", "only · a list"),
    ],
)
def test_excerpt_is_prose_only(source: str, expected: str) -> None:
    short, more = text.excerpt(source)
    assert short == expected
    assert more
    assert "|" not in short


def test_tables_are_rendered_without_inline_styles() -> None:
    html = text.render_markdown(DEBRIEF_WITH_TABLE)
    assert '<div class="md-table"><table>' in html
    assert '<th class="al-right">Pace</th>' in html
    assert "<td>1</td>" in html and "style=" not in html
    assert "<strong>easy</strong>" in html


def test_markdown_is_safe() -> None:
    html = text.render_markdown(
        "<script>alert(1)</script> [x](https://example.org) ![i](https://example.org/i.png)"
        " [y](javascript:alert(1))"
    )
    assert "<script>" not in html
    assert 'rel="noopener noreferrer nofollow"' in html
    assert "<img" not in html
    assert "javascript:" not in html.replace("[y](javascript:alert(1))", "")


def test_a_debrief_with_a_table_is_shortened_to_prose() -> None:
    source = DemoSource("trouble", "en")
    assert "| Block |" in source.coach_message()["text"]
    ctx = pages.overview_page(source, EN, coach_name="Thresy")
    assert ctx["coach"]["more"] and "|" not in ctx["coach"]["short"]
    html = Renderer(EN).render("overview.html", ctx)
    assert '<details class="expand quote">' in html
    assert '<div class="md-table"><table>' in html
    assert not re.search(r"\sstyle=", html)


@pytest.mark.parametrize(
    ("trigger", "labels"),
    [
        ("post_session", {"en": "Debrief", "de": "Auswertung"}),
        ("post_run", {"en": "Run debrief", "de": "Laufbesprechung"}),
    ],
)
def test_debriefs_are_named_by_what_they_cover(trigger: str, labels: dict[str, str]) -> None:
    """post_run is the debrief of runs only; post_session of another sport or of a mix."""
    for code, label in labels.items():
        source = DemoSource("full", code)
        latest = max(m["ts"] for m in source.data.messages)
        debrief = {"ts": latest + timedelta(hours=1), "text": "A steady swim.", "trigger": trigger}
        # a copy: the demo's data is cached and shared
        source.data = replace(source.data, messages=[*source.data.messages, debrief])
        coach = pages.overview_page(source, Lang.get(code), coach_name="Thresy")["coach"]
        assert coach["kind"] == label and coach["short"] == "A steady swim."


def test_long_plan_descriptions_open_on_request() -> None:
    source = DemoSource("full", "en")
    ctx = pages.overview_page(source, EN, coach_name="Thresy")
    session = ctx["today_plan"][0]
    assert len(session["description"]) > 800
    assert session["desc_more"] and len(session["desc_short"]) <= pages.DESCRIPTION_CHARS + 1
    html = Renderer(EN).render("overview.html", ctx)
    assert '<details class="expand desc">' in html
    # on the page of the run that fulfilled a session with a long description
    monday = source.today() - timedelta(days=source.today().weekday())
    run = next(
        a for a in source.runs(since=monday) if source.planned_for(a.id)[0]["kind"] == "threshold"
    )
    run_ctx = pages.run_page(source, EN, run.id)
    assert run_ctx["plan"][0]["desc_more"]
    assert '<details class="expand desc">' in Renderer(EN).render("run.html", run_ctx)
    # short ones stay as they are
    short = next(w for w in source.data.workouts if len(w["description"]) < 100)
    assert not pages._workout(short, EN, source.today())["desc_more"]


class StateSource(DemoSource):
    def __init__(self, state: dict[str, Any]) -> None:
        super().__init__("full", "en")
        self._state = state

    def state(self) -> dict[str, Any]:
        return {
            "sync_status": {},
            "garmin_auth": {},
            "garmin_rate_limit": {},
            "backup_status": {},
            **self._state,
        }


def iso(delta: timedelta) -> str:
    return (DEMO_NOW - delta).isoformat()


@pytest.mark.parametrize(
    ("state", "titles"),
    [
        ({"garmin_auth": {"status": "login_failed"}}, ["notice_auth_title"]),
        (
            {
                "sync_status": {
                    "last_success_at": iso(timedelta(hours=20)),
                    "consecutive_failures": 4,
                }
            },
            ["notice_sync_title"],
        ),
        (
            {
                "sync_status": {
                    "last_success_at": iso(timedelta(hours=1)),
                    "consecutive_failures": 1,
                }
            },
            [],
        ),
        (
            {"garmin_rate_limit": {"until": (DEMO_NOW + timedelta(hours=1)).isoformat()}},
            ["notice_rate_title"],
        ),
        ({"backup_status": {"last_success_at": iso(timedelta(days=9))}}, ["notice_backup_title"]),
        ({"backup_status": {"last_success_at": iso(timedelta(days=1))}}, []),
        (
            {"backup_status": {"last_success_at": iso(timedelta(days=1)), "failures_in_row": 2}},
            ["notice_backup_title"],
        ),
        ({}, []),
    ],
)
def test_notices(state: dict[str, Any], titles: list[str]) -> None:
    found = pages.notices(StateSource(state), EN)
    assert [n["title"] for n in found] == [EN.t(t) for t in titles]


def test_data_page_redacts_stored_errors() -> None:
    source = StateSource(
        {
            "sync_status": {
                "consecutive_failures": 2,
                "last_error": "login to postgresql://u:hunter2@h/db failed",
            }
        }
    )
    html = Renderer(EN).render("data.html", pages.data_page(source, EN))
    assert "hunter2" not in html


# -- texts and formats -----------------------------------------------------------------------------


def test_catalogues_have_the_same_keys() -> None:
    assert set(TEXTS["en"]) == set(TEXTS["de"])


def test_templates_use_known_texts() -> None:
    templates = Path(pages.__file__).parent / "templates"
    keys = set()
    for path in templates.glob("*.html"):
        keys |= set(re.findall(r"""L\.tn?\(["']([a-z0-9_.]+)["']""", path.read_text()))
    keys = {k for k in keys if not k.endswith("_")}  # prefixes of computed keys ("nav_" + key)
    assert keys - set(TEXTS["en"]) == set()
    for key in ("today", "runs", "trends", "races", "segments", "data"):
        assert f"nav_{key}" in TEXTS["en"]


@pytest.mark.parametrize(
    ("lang", "diff", "expected"),
    [
        (EN, 7.0, "The second half was 7 s/km slower."),
        (DE, 7.0, "Die zweite Hälfte war 7 s/km langsamer."),
        (EN, -12.4, "Negative split: the second half was 12 s/km faster."),
        (DE, -12.4, "Negativer Split: die zweite Hälfte war 12 s/km schneller."),
        (EN, 65.0, "The second half was 1:05 min/km slower."),
        (DE, 65.0, "Die zweite Hälfte war 1:05 min/km langsamer."),
        (EN, 1.5, "Even halves."),
        (DE, -1.5, "Gleichmäßige Hälften."),
    ],
)
def test_halves_sentence_carries_its_unit(lang: Lang, diff: float, expected: str) -> None:
    assert pages.halves_sentence(lang, {"pace_diff_s_per_km": diff}) == expected


def test_no_difference_without_a_unit() -> None:
    """A placeholder right before "/km" must be a pace (4:35 /km), never a difference."""
    for code, texts in TEXTS.items():
        for key, value in texts.items():
            for name in re.findall(r"\{(\w+)\}\s*/km", value):
                assert name.startswith("pace"), (code, key)
    assert EN.pace_delta(7.2) == "7 s/km" and DE.pace_delta(-65) == "1:05 min/km"
    assert EN.signed_seconds(-7) == "−7 s" and EN.signed_seconds(0.3) == "±0 s"
    assert EN.signed_seconds(75) == "+1:15 min"


def drift(pace1: float, pace2: float, hr1: float, hr2: float, pct: float) -> dict[str, Any]:
    return {
        "first": {"pace_s_per_km": pace1, "hr": hr1},
        "second": {"pace_s_per_km": pace2, "hr": hr2},
        "drift_bpm": hr2 - hr1,
        "decoupling_pct": pct,
    }


@pytest.mark.parametrize(
    ("numbers", "verdict"),
    [
        # the case seen on real data: 7 s/km slower, 6 beats lower, 3.3 % decoupling
        (drift(300, 307, 160, 154, 3.3), "drift_slower"),
        (drift(300, 302.5, 150, 152, 3.0), "drift_good"),  # within the tolerance
        (drift(300, 301, 150, 160, 7.2), "drift_high"),
        (drift(300, 290, 150, 158, -1.0), "drift_faster"),
        (drift(300, 296, 150, 150, -4.0), "drift_faster"),
    ],
)
def test_drift_verdict_follows_the_numbers(numbers: dict[str, Any], verdict: str) -> None:
    assert pages.drift_verdict(numbers) == verdict


@pytest.mark.parametrize("lang", [EN, DE], ids=["en", "de"])
def test_no_verdict_across_reps(lang: Lang) -> None:
    source = DemoSource("full", lang.code)
    monday = source.today() - timedelta(days=source.today().weekday())
    blocks = next(
        a for a in source.runs(since=monday) if source.planned_for(a.id)[0]["kind"] == "threshold"
    )
    ctx = pages.run_page(source, lang, blocks.id)
    assert ctx["reps"]["rows"]  # reps detected
    assert ctx["halves"] and ctx["halves_text"] is None
    assert ctx["drift"]["verdict"] is None and "→" in ctx["drift"]["text"]
    html = Renderer(lang).render("run.html", ctx)
    for key in ("drift_good", "drift_high", "drift_faster", "drift_slower", "even_split"):
        assert esc(lang.t(key)) not in html
    # a steady run without reps keeps its verdict, and it matches its numbers
    easy = next(
        a
        for a in source.runs()
        if a.has_records
        and "strides" not in (a.name or "")
        and source.planned_for(a.id)
        and source.planned_for(a.id)[0]["kind"] == "easy"
    )
    ctx = pages.run_page(source, lang, easy.id)
    assert "reps" not in ctx
    if "drift" in ctx:
        assert ctx["drift"]["verdict"] is not None


@pytest.mark.parametrize("lang", [EN, DE], ids=["en", "de"])
def test_resting_heart_rate_deltas_carry_their_unit(lang: Lang) -> None:
    rhr = pages.overview_page(DemoSource("full", lang.code), lang, coach_name="T")["night"]["rhr"]
    assert rhr["usual"].endswith(lang.t("unit_bpm"))
    assert rhr["delta"] == lang.t("as_usual") or lang.t("unit_bpm") in rhr["delta"]


def test_number_and_date_formats() -> None:
    assert EN.num(1234.5, 1) == "1,234.5"
    assert DE.num(1234.5, 1) == "1.234,5"
    assert EN.num(-3, 0) == "−3"
    assert EN.pace(275.4) == "4:35"
    assert EN.clock(3725) == "1:02:05"
    assert EN.clock(75) == "1:15"
    assert EN.hm(7 * 3600 + 32 * 60) == "7 h 32 min"
    day = date(2030, 4, 18)
    assert EN.date(day, today=day) == "Thu 18 Apr"
    assert DE.date(day, today=day) == "Do 18. Apr"
    assert EN.date(day, today=date(2031, 1, 1)) == "Thu 18 Apr 2030"
    assert DE.date_long(day) == "Donnerstag, 18. April"
    assert EN.tn("days_to_go", 1) == "day to go"
    assert DE.tn("days_to_go", 38) == "Tage bis zum Start"
    now = datetime(2030, 4, 18, 8, 0, tzinfo=UTC)
    assert EN.ago(now - timedelta(minutes=4), now) == "4 min ago"
    assert DE.ago(now - timedelta(minutes=4), now) == "vor 4 Min."
    assert Lang.get("fr").code == "en"


# -- charts ----------------------------------------------------------------------------------------


def test_ticks() -> None:
    assert charts.nice_ticks(0, 61, 3) == [0, 25, 50, 75]
    assert charts.time_ticks(245, 410, 4) == [240, 300, 360, 420]


def test_charts_are_well_formed_svg(full: DemoSource) -> None:
    html = render_all(full, EN)
    count = 0
    for page in html.values():
        for svg in re.findall(r"<svg\b.*?</svg>", page, flags=re.S):
            ET.fromstring(svg.replace("&nbsp;", " "))
            count += 1
    assert count > 40


def close_years(today: date, this_year_km: float, last_year_km: float) -> list[dict[str, Any]]:
    """Two years whose totals on ``today``'s day are close: steady running, a run every
    other day."""
    doy = today.timetuple().tm_yday
    out = []
    for year, total in ((today.year - 1, last_year_km), (today.year, this_year_km)):
        end = doy if year == today.year else 365
        per_run = total / (doy / 2)
        pts, cum = [(1, 0.0)], 0.0
        for day in range(2, end + 1, 2):
            cum += per_run
            pts.append((day, round(cum, 1)))
        out.append({"year": year, "points": pts, "total": cum})
    return out


@pytest.mark.parametrize("w", [358, 840])
@pytest.mark.parametrize(("this_km", "last_km"), [(2460, 2350), (2350, 2460), (2400, 2400)])
def test_year_labels_touch_no_line_and_no_label(
    monkeypatch: pytest.MonkeyPatch, w: int, this_km: float, last_km: float
) -> None:
    seen: list[tuple[Any, list[charts.Label]]] = []
    real = charts.year_labels

    def spy(lines: Any, markers: Any, **kw: Any) -> list[charts.Label]:
        labels = real(lines, markers, **kw)
        seen.append(((lines, markers, kw), labels))
        return labels

    monkeypatch.setattr(charts, "year_labels", spy)
    today = date(2030, 4, 18)
    svg = str(charts.year_lines(close_years(today, this_km, last_km), EN, w=w, today=today))
    ET.fromstring(svg)
    (lines, markers, _), labels = seen[0]
    current = next(label for label in labels if label.year == today.year)
    assert current.lines[1][0] == f"{EN.int(this_km)} km"
    for label in labels:
        for pts in lines.values():
            assert not charts.line_hits_box(pts, label.box), (label.year, label.box)
        if label is current:
            for cx, cy, r in markers:
                assert not charts.circle_hits_box(cx, cy, r, label.box)
        for other in labels:
            assert other is label or not charts.boxes_overlap(label.box, other.box)


def test_km_marks_that_would_collide_are_left_out() -> None:
    ends = [(0.0, 0.0), (0.0, 0.0)]  # out and back: start and finish at home
    out_and_back = [(30.0 * k, 0.0) if k <= 4 else (30.0 * (8 - k), 0.0) for k in range(1, 8)]
    kept = charts.placed_marks([(x, y, k) for k, (x, y) in enumerate(out_and_back, 1)], ends)
    assert [n for _, _, n in kept] == [1, 2, 3, 4]  # 5, 6 and 7 sit on 3, 2 and 1
    near_start = charts.placed_marks([(5.0, 0.0, 1), (40.0, 0.0, 2)], ends)
    assert [n for _, _, n in near_start] == [2]


def mark_centres(svg: str) -> list[tuple[float, float]]:
    return [
        (float(x), float(y))
        for x, y in re.findall(r'<circle class="km-mark" cx="([\d.]+)" cy="([\d.]+)"', svg)
    ]


def test_tracks_that_cross_themselves_have_no_overlapping_marks(full: DemoSource) -> None:
    crossing = [
        a
        for a in full.runs()
        if a.has_records and full.data.specs[a.id].template in ("park", "outback")
    ]
    assert {full.data.specs[a.id].template for a in crossing} == {"park", "outback"}
    for run in crossing:
        pair = pages.run_page(full, EN, run.id)["track"]
        for svg in (str(pair.narrow), str(pair.wide)):
            centres = mark_centres(svg)
            assert centres, run.id
            for i, (x1, y1) in enumerate(centres):
                for x2, y2 in centres[i + 1 :]:
                    assert math.hypot(x1 - x2, y1 - y2) >= 2 * charts.KM_MARK_R, run.id


def test_chart_text_is_escaped() -> None:
    svg = charts.Svg(100, 20, label='<b>"x"</b>')
    svg.text(0, 10, "<script>")
    svg.hit(0, 0, 10, 10, '"><script>')
    out = str(svg.render())
    assert "<script>" not in out and "<b>" not in out
    ET.fromstring(out)


# -- export and the CLI ----------------------------------------------------------------------------


def test_export_pages_link_to_each_other(tmp_path: Path) -> None:
    written = export_pages(tmp_path, lang="en", scenario="new")
    assert (tmp_path / "index.html") in written
    for path in tmp_path.glob("*.html"):
        for ref in re.findall(r'(?:href|src)="([^"#?]+)', path.read_text()):
            assert not ref.startswith(("http:", "https:", "//", "/")), (path.name, ref)
            assert (tmp_path / ref).exists(), (path.name, ref)


def test_export_of_every_sport_links_to_each_other(tmp_path: Path) -> None:
    written = export_pages(tmp_path, lang="en", scenario="full")
    names = {p.name for p in written}
    assert {"activities.html", "activities-ride-2030.html", "gear.html"} <= names
    assert any(n.startswith("activity-72") for n in names)
    for name in ("index.html", "activities.html", "activities-swim.html", "runs.html"):
        for ref in re.findall(r'(?:href|src)="([^"#?]+)', (tmp_path / name).read_text()):
            assert (tmp_path / ref).exists(), (name, ref)
    index = (tmp_path / "index.html").read_text()
    assert 'href="activities.html"' in index


def test_single_file_is_self_contained() -> None:
    html = single_page(lang="en")
    assert "<style>" in html and "Riverside Half Marathon" in html
    assert "An invented athlete" in html
    refs = re.findall(r'(?:href|src|action)="([^"]*)"', html)
    assert all(r.startswith(("data:", "#")) for r in refs), refs
    assert "http://" not in html.replace("http://www.w3.org/2000/svg", "")
    assert "https://" not in html
    assert '<link rel="stylesheet"' not in html


def test_cli_demo(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        get_app(), ["web", "demo", "--out", str(tmp_path / "one.html"), "--single-file"]
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "one.html").read_text().startswith("<!doctype html>")
    result = runner.invoke(
        get_app(),
        ["web", "demo", "--out", str(tmp_path / "site"), "--scenario", "new", "--language", "de"],
    )
    assert result.exit_code == 0, result.output
    assert "Noch nicht synchronisiert" in (tmp_path / "site" / "index.html").read_text()


def test_cli_password() -> None:
    runner = CliRunner()
    result = runner.invoke(get_app(), ["web", "password"])
    assert result.exit_code == 0
    password = re.search(r"^\s+([a-z0-9-]{29})$", result.output, flags=re.M).group(1)
    stored = re.search(r"COACH_WEB_PASSWORD_HASH=(\S+)", result.output).group(1)
    assert verify_password(password, parse_password_hash(stored))
    result = runner.invoke(
        get_app(), ["web", "password", "--stdin"], input="my own long passphrase\n"
    )
    assert result.exit_code == 0
    stored = result.output.strip().split("=", 1)[1]
    assert verify_password("my own long passphrase", parse_password_hash(stored))
    assert "my own long passphrase" not in result.output
    short = runner.invoke(get_app(), ["web", "password", "--stdin"], input="short\n")
    assert short.exit_code != 0

"""coach analysis lifestyle: the athlete's own effect of what they log (synthetic database)."""

from __future__ import annotations

import json
from datetime import time, timedelta

import pytest
from typer.testing import CliRunner

from tests.analysis import lifestyle_synth as ls_synth
from tests.analysis.recovery_synth import D, before, put_day, stats_final
from tests.analysis.test_night_context import put_session
from thresy import catalog
from thresy.analysis import lifestyle as ls
from thresy.analysis.cli import app
from thresy.config import get_settings

pytestmark = pytest.mark.db
runner = CliRunner()
NIGHTS = [*before(D, 119), D]  # 120 wake dates
ALCOHOL = [D - timedelta(days=k) for k in (2, 9, 16, 23, 30, 44, 58, 72)]  # wake dates
LATE_MEAL = [D - timedelta(days=k) for k in (5, 12, 19)]
STRAIN = [ALCOHOL[0], D - timedelta(days=40)]  # wake dates after a hard evening session


@pytest.fixture
def env(monkeypatch, tmp_path, test_db):
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.setenv("COACH_LIFESTYLE_TRACKING", "true")
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


@pytest.fixture
def data(conn):
    """120 nights: HRV 60, resting HR 50, 7 h, score 80; after alcohol HRV 50, resting HR 54,
    6:30 h, score 70. One alcohol evening and one other evening carry a hard session."""
    for day in NIGHTS:
        if day in ALCOHOL:
            put_day(conn, day, hrv=50, rhr=54, sleep_min=390, score=70)
        else:
            put_day(conn, day, hrv=60, rhr=50, sleep_min=420, score=80)
    stats_final(conn, *NIGHTS)
    for k, day in enumerate(ALCOHOL):
        evening = ls.evening_of(day)
        if k % 2:
            ls_synth.log(conn, evening, "alcohol", amount=2, at=time(20, 0))
        else:  # the other half from Garmin's lifestyle logging
            ls_synth.put_garmin(conn, evening, ls_synth.behaviour(ls_synth.ALCOHOL, amounts=[
                ("BEER", 2)]))  # fmt: skip
    for day in LATE_MEAL:
        ls_synth.log(conn, ls.evening_of(day), "late_meal")
    for k, day in enumerate(STRAIN):
        put_session(conn, 30_000 + k, ls.evening_of(day), time(17, 0), 60, 120.0,
                    anaerobicTrainingEffect=3.0)  # fmt: skip
    return conn


def run(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def test_the_command_is_catalogued() -> None:
    catalog.load()
    entries = {" ".join(e.path): e for e in catalog.entries()}
    entry = entries["analysis lifestyle"]
    assert entry.group == "recovery" and entry.doc == "docs/analysis/recovery.md#lifestyle"


def test_tracking_off(env, conn) -> None:
    env.setenv("COACH_LIFESTYLE_TRACKING", "false")
    get_settings.cache_clear()
    assert json.loads(run("lifestyle", "--json")) == {"enabled": False, "note": ls.OFF_NOTE}
    assert run("lifestyle").strip() == ls.OFF_NOTE


def test_the_nights_after_alcohol_against_the_others(env, data) -> None:
    r = json.loads(run("lifestyle", "--end", D.isoformat(), "--days", "120", "--json"))
    assert r["nights"] == 120 and r["excluded_after_strain"] == 2 and r["min_nights"] == 5
    alcohol = r["kinds"]["alcohol"]
    assert alcohol["evenings_logged"] == 8  # one of them before a strain-day night
    assert alcohol["nights_after"] == 7 and alcohol["nights_other"] == 111  # 120 - 2 - 7
    assert alcohol["enough"] and alcohol["needed"] == 0
    assert alcohol["hrv"] == {
        "median_after": 50.0,
        "median_other": 60.0,
        "n_after": 7,
        "n_other": 111,
        "diff_pct": -16.7,
    }
    assert alcohol["resting_hr"]["diff"] == 4.0 and alcohol["sleep"]["diff"] == -1800.0
    assert alcohol["sleep_score"]["diff"] == -10.0
    assert STRAIN[0].isoformat() not in alcohol["wake_dates_after"]

    meal = r["kinds"]["late_meal"]
    assert meal["evenings_logged"] == 3 and meal["nights_after"] == 3
    assert not meal["enough"] and meal["needed"] == 2
    assert meal["hrv"]["diff_pct"] is None and meal["hrv"]["n_after"] == 3
    assert r["kinds"]["stress"]["nights_after"] == 0 and "other" not in r["kinds"]
    assert r["note"] == ls.ASSOCIATION_NOTE

    text = run("lifestyle", "--end", D.isoformat(), "--days", "120")
    assert "120 nights synced; 2 nights after a strain day left out of both" in text
    assert (
        "alcohol: 8 evenings logged, 7 nights after with data, 111 other · HRV -16.7 % (median 50"
        " against 60 ms) · resting HR +4.0 bpm · sleep -0:30 h · score -10"
    ) in text
    assert (
        "late_meal: 3 evenings logged, 3 nights after with data: 2 more needed (at least 5)" in text
    )
    assert "nothing logged: heavy_meal, caffeine_late, stress, travel, short_night_planned" in text
    assert "an association in your own data, not proof" in text


def test_nothing_logged(env, conn) -> None:
    for day in NIGHTS[-10:]:
        put_day(conn, day, hrv=60, rhr=50, sleep_min=420)
    text = run("lifestyle", "--end", D.isoformat(), "--days", "10")
    assert "log what the athlete reports with coach athlete log add" in text
    assert "nothing logged: alcohol, late_meal" in text


def test_a_logged_evening_without_a_synced_night_is_listed(env, conn) -> None:
    """A fresh database: alcohol logged for yesterday, no night synced."""
    ls_synth.log(conn, ls.evening_of(D), "alcohol", amount=2)
    r = json.loads(run("lifestyle", "--end", D.isoformat(), "--json"))
    alcohol = r["kinds"]["alcohol"]
    assert r["nights"] == 0 and r["evenings_logged"] == 1
    assert alcohol["evenings_logged"] == 1 and alcohol["nights_after"] == 0
    assert alcohol["needed"] == 5 and not alcohol["enough"]
    text = run("lifestyle", "--end", D.isoformat())
    assert "alcohol: 1 evening logged, 0 nights after with data: 5 more needed (at least 5)" in text
    assert "nothing logged: late_meal, heavy_meal" in text
    assert "alcohol" not in text.split("nothing logged:")[1]

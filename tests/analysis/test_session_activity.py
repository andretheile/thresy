"""``coach analysis activity`` for rides, walks and swims; runs stay as they were."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from tests import synthetic
from tests.analysis.synth import T0, Phase, frame, put_activity, records
from thresy import store
from thresy.analysis import activity as act
from thresy.analysis import session_activity as sa
from thresy.analysis import thresholds as th
from thresy.analysis.data import get_activity, load_records
from thresy.analysis.session_common import activity_extras
from thresy.fit import Length

D = date(2030, 3, 4)


def summary(conn, activity_id: int) -> dict:
    activity = get_activity(conn, activity_id)
    extras = activity_extras(conn, activity_id)
    df = load_records(conn, activity_id)
    result = act.summarize(activity, df)
    return sa.add_sport(conn, result, activity, extras["sport"], extras, df)


@pytest.mark.db
def test_a_ride_in_kmh_with_rpm_and_power(conn) -> None:
    th.add(conn, "ftp_w", 250, valid_from=D - timedelta(days=10), sport="ride")
    phases = [Phase(1800, speed=9.0, hr=130, power=200), Phase(1800, speed=9.0, hr=140, power=200)]
    recs = [replace(r, cadence_spm=None, cadence_rpm=90.0) for r in records(phases)]
    put_activity(conn, 1601, recs, type_key="road_biking")
    out = summary(conn, 1601)
    assert out["sport"] == "ride"
    t = out["totals"]
    assert t["speed_kmh"] == 32.4 and t["speed_text"] == "32.4 km/h"
    assert t["cadence_rpm"] == 90 and "cadence_spm" not in t
    split = out["splits"][0]
    assert split["speed_kmh"] == 32.4 and split["cadence_rpm"] == 90
    p = out["power"]
    assert p["np_w"] == 200 and p["np_source"] == "records"
    assert p["intensity_factor"] == 0.8 and p["if_tss_source"] == "ftp"
    assert p["tss"] == pytest.approx(3599 / 3600 * 0.64 * 100, abs=0.1)
    assert p["ftp_w"] == 250 and p["ftp_source"] == "manual"
    assert p["variability_index"] == pytest.approx(200 / 250, abs=0.01)  # the payload's avgPower
    # halves after the first 10 minutes: 600-2100 s (HR 132 on average) and 2100-3600 s (140)
    assert out["drift"]["pw_hr_pct"] == pytest.approx((1 - 132 / 140) * 100, abs=0.1)


@pytest.mark.db
def test_garmin_power_figures_win(conn) -> None:
    recs = records([Phase(1200, speed=9.0, power=200)])
    put_activity(conn, 1602, recs, type_key="road_biking")
    conn.execute(
        """UPDATE activities SET norm_power_w = 210, intensity_factor = 0.85, tss = 24.1
           WHERE id = 1602"""
    )
    p = summary(conn, 1602)["power"]
    assert (p["np_w"], p["np_source"]) == (210, "garmin")
    assert (p["intensity_factor"], p["tss"], p["if_tss_source"]) == (0.85, 24.1, "garmin")
    assert p["ftp_w"] is None


@pytest.mark.db
def test_a_hike_has_vertical_speed(conn) -> None:
    phases = [Phase(1800, speed=1.2, hr=120, grade=0.15, power=None, cad=100)]
    put_activity(conn, 1603, records(phases), type_key="hiking")
    out = summary(conn, 1603)
    assert out["sport"] == "walk" and "power" not in out
    v = out["vertical"]
    assert v["ascent_m_per_h"] == pytest.approx(1.2 * 0.15 * 3600, rel=0.02)
    assert v["descent_m_per_h"] == 0
    assert out["splits"][0]["vertical_m_per_h"] == pytest.approx(648, rel=0.03)
    assert out["totals"]["pace_s_per_km"] == pytest.approx(833, abs=2)


@pytest.mark.db
def test_a_hike_keeps_the_heart_rate_halves_but_no_decoupling(conn) -> None:
    # steep then flat: the pace doubles while the heart rate falls, a huge "Pa:HR" on a run
    phases = [
        Phase(1500, speed=1.1, hr=130, grade=0.2, power=180, cad=100),
        Phase(1500, speed=2.2, hr=120, power=180, cad=110),
    ]
    put_activity(conn, 1605, records(phases), type_key="hiking")
    out = summary(conn, 1605)
    d = out["drift"]
    # halves after the first 10 minutes: 600-1800 s (900 s at 130, 300 s at 120), 1800-3000 s
    assert d["first"]["hr"] == pytest.approx(127.5, abs=0.2) and "ef_m_per_beat" not in d["first"]
    assert d["drift_bpm"] == pytest.approx(-7.5, abs=0.2)
    assert d["decoupling_pct"] is None and "terrain" in d["decoupling_note"]
    assert "pw_hr_pct" not in d and out["power"]["np_w"] == 180
    # the halves (by distance, 2475 m each) stay: 1500 s at 130 and 375 s at 120 in the first
    assert out["halves"]["first"]["avg_hr"] == pytest.approx(128, abs=0.2)


def test_split_length_by_sport() -> None:
    assert sa.split_length("run") == sa.split_length("walk") == 1000
    assert sa.split_length("ski") == sa.split_length("paddle") == 1000
    assert sa.split_length("ride") == 5000 and sa.split_length("row") == 500
    assert sa.split_length(None) == 1000


@pytest.mark.db
def test_a_run_is_left_alone(conn) -> None:
    put_activity(conn, 1604, records([Phase(1200)]))
    activity = get_activity(conn, 1604)
    df = load_records(conn, 1604)
    before = act.summarize(activity, df)
    after = sa.add_sport(conn, act.summarize(activity, df), activity, "run", {}, df)
    assert after == before and "sport" not in after


def put_swim(conn, activity_id: int, lengths: list[Length] | None) -> None:
    payload = synthetic.activity(
        activity_id,
        type_key="lap_swimming",
        start_local=f"{D} 18:00:00",
        start_gmt=f"{D} 17:00:00",
        distance=1000.0,
        duration=1500.0,
        moving=1300.0,
        poolLength=2500.0,
        unitOfPoolLength={"unitKey": "meter"},
        activeLengths=40,
        averageSwolf=38.0,
        averageSwimCadenceInStrokesPerMinute=30.0,
    )
    store.upsert_activity(conn, payload, source="test")
    if lengths is not None:
        store.replace_activity_records(conn, activity_id, [], [], lengths=lengths)


def length(n: int, kind: str, seconds: float, stroke: str | None = "freestyle") -> Length:
    start = T0 + timedelta(seconds=30 * n)
    return Length(n, start, seconds, seconds, kind, stroke, 12 if kind == "active" else None,
                  25 / seconds if kind == "active" else None, 30.0)  # fmt: skip


@pytest.mark.db
def test_a_swim_from_its_lengths(conn) -> None:
    lengths = [length(n, "active", 30.0) for n in range(1, 37)]
    lengths += [length(37, "active", 40.0, "breaststroke"), length(38, "idle", 60.0, None)]
    lengths += [length(n, "active", 30.0) for n in range(39, 42)]
    put_swim(conn, 1701, lengths)
    sel = sa.select(conn, "1701", False, None, runs_only=True)
    assert sel.activity.id == 1701 and sel.how == "id"
    out = sa.swim_summary(conn, sel.activity, activity_extras(conn, 1701))
    s = out["swim"]
    assert s["pool_length_m"] == 25 and s["pool_length_unit"] == "meter"
    n = s["lengths"]
    assert (n["total"], n["active"], n["rest"]) == (41, 40, 1)
    assert n["active_s"] == 39 * 30 + 40 and n["rest_s"] == 60
    assert n["by_stroke"] == {"freestyle": 39, "breaststroke": 1}
    assert s["pace_s_per_100m"] == pytest.approx((39 * 30 + 40) / 10, abs=0.1)
    assert s["pace_basis"] == "active lengths" and s["speed_text"].endswith("/100m")
    assert s["garmin_active_lengths"] == 40 and s["avg_swolf"] == 38


@pytest.mark.db
def test_a_swim_without_lengths_uses_the_summary(conn) -> None:
    put_swim(conn, 1702, None)
    activity = get_activity(conn, 1702)
    s = sa.swim_summary(conn, activity, activity_extras(conn, 1702))["swim"]
    assert s["lengths"]["total"] == 0 and s["pace_s_per_100m"] == 130
    assert s["pace_basis"] == "summary (distance / moving time)"


@pytest.mark.parametrize(
    ("sport", "expected"),
    [
        (
            "run",
            ["Pace [min/km]", "Heart rate [bpm]", "Power [W]", "Altitude [m]", "Cadence [spm]"],
        ),
        (
            "ride",
            ["Speed [km/h]", "Heart rate [bpm]", "Power [W]", "Altitude [m]", "Cadence [rpm]"],
        ),
        ("swim", ["Heart rate [bpm]", "Altitude [m]", "Cadence [rpm]"]),
        ("row", ["Pace [min/500 m]", "Heart rate [bpm]", "Altitude [m]", "Cadence [rpm]"]),
    ],
)
def test_the_activity_plot_follows_the_sport(monkeypatch, tmp_path, sport, expected) -> None:
    from thresy.analysis import plots

    recs = records([Phase(600, speed=3.0 if sport != "ride" else 9.0)])
    if sport != "run":
        recs = [replace(r, cadence_spm=None, cadence_rpm=30.0) for r in recs]
    if sport in ("swim", "row"):
        recs = [replace(r, power_w=None) for r in recs]
    drawn: list = []
    real_save = plots.save

    def keep(fig, name, out_dir):
        drawn.append([ax.get_ylabel() for ax in fig.axes])
        return real_save(fig, name, out_dir)

    monkeypatch.setattr(plots, "save", keep)
    path = plots.plot_activity("x", frame(recs), [], lang="en", name="a", out_dir=tmp_path,
                               sport=sport)  # fmt: skip
    assert path.exists() and drawn == [expected]

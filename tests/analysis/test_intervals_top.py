"""Hill reps cut at the top (``coach analysis intervals --top-lap/--top-point``)."""

from __future__ import annotations

import math

import pytest

from tests.analysis.synth import M_PER_DEG, ORIGIN, Phase, laps_for, put_activity, records
from thresy.analysis import intervals as iv
from thresy.analysis.data import AnalysisError, get_activity, load_laps, load_records


def hill_reps() -> list[Phase]:
    """Warm-up 750 m south and back; three reps 600 m north at 8 % (rep 2 runs on 60 m past
    the top), each followed by a jog back down to the start; a cool-down."""
    up = {"speed": 3.0, "hr": (140, 170), "power": 400, "grade": 0.08}
    down = {"speed": 2.0, "hr": (170, 140), "power": 150, "grade": -0.08, "direction": -1}
    return [
        Phase(300, speed=2.5, hr=120, power=200, direction=-1),
        Phase(300, speed=2.5, hr=125, power=200),
        Phase(200, **up),
        Phase(300, **down),
        Phase(220, **up),
        Phase(330, **down),
        Phase(200, **up),
        Phase(300, speed=2.0, hr=130, power=150, direction=-1),
    ]


def put(conn, activity_id: int = 1501) -> None:
    phases = hill_reps()
    triggers = ["manual"] * (len(phases) - 1) + ["session_end"]
    put_activity(conn, activity_id, records(phases), laps_for(phases, triggers))


def analyse(conn, activity_id: int = 1501, **kw) -> dict:
    df = load_records(conn, activity_id)
    laps = load_laps(conn, activity_id, df["ts"].iloc[0])
    return iv.analyze(get_activity(conn, activity_id), df, laps, **kw)


@pytest.mark.db
def test_the_rep_past_the_top_is_cut(conn) -> None:
    put(conn)
    plain = analyse(conn)
    assert plain["source"] == "laps" and len(plain["reps"]) == 3
    assert [r["time_s"] for r in plain["reps"]] == [200, 220, 200]
    assert "top" not in plain and "top_dist_m" not in plain["reps"][0]

    out = analyse(conn, top_lap=3)  # the end of the first rep
    assert out["top"] == {"lap": 3, "lat": pytest.approx(ORIGIN[0] + 600 / M_PER_DEG),
                          "lon": pytest.approx(ORIGIN[1])}  # fmt: skip
    first, second, third = out["reps"]
    assert second["cut_s"] == 20 and second["time_s"] == 200 and second["dist_m"] == 600
    assert first["cut_s"] == third["cut_s"] == 0
    assert [r["top_dist_m"] for r in out["reps"]] == [0, 0, 0]
    # the recovery after rep 2 now starts at the top
    assert second["recovery_s"] == plain["reps"][1]["recovery_s"] + 20


@pytest.mark.db
def test_a_top_point_beside_the_track_and_one_not_reached(conn) -> None:
    put(conn)
    east = 10 / (M_PER_DEG * math.cos(math.radians(ORIGIN[0])))
    out = analyse(conn, top_point=(ORIGIN[0] + 600 / M_PER_DEG, ORIGIN[1] + east))
    assert out["top"]["lap"] is None
    assert [r["top_dist_m"] for r in out["reps"]] == pytest.approx([10, 10, 10], abs=0.1)
    beyond = analyse(conn, top_point=(ORIGIN[0] + 700 / M_PER_DEG, ORIGIN[1]))
    dists = [r["top_dist_m"] for r in beyond["reps"]]
    assert dists == pytest.approx([100, 40, 100], abs=0.5)  # each rep's end
    assert [r["cut_s"] for r in beyond["reps"]] == [0, 0, 0]


@pytest.mark.db
def test_top_errors(conn) -> None:
    put(conn)
    with pytest.raises(AnalysisError, match="there is no lap 12"):
        analyse(conn, top_lap=12)
    with pytest.raises(AnalysisError, match="not both"):
        analyse(conn, top_lap=3, top_point=(0.0, 0.0))
    put_activity(conn, 1502, records(hill_reps()))
    with pytest.raises(AnalysisError, match="has no laps"):
        analyse(conn, 1502, top_lap=3, source="records")

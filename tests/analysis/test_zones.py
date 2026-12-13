"""Zone models, time in zones, and the own-history helper (no database)."""

from __future__ import annotations

import math

import pytest

from thresy.analysis import zones
from thresy.analysis.output import speed_fields
from thresy.analysis.own_history import OWN_HISTORY_KEYS, own_history, own_history_text


def bounds(zone_set: zones.ZoneSet) -> list[tuple[float | None, float | None]]:
    return [(z.low, z.high) for z in zone_set.zones]


def test_hr_zones_from_max_hr() -> None:
    z = zones.hr_pct_max(200)
    assert z.kind == "hr" and z.model == "pct_max_hr" and z.unit == "bpm"
    assert bounds(z) == [(None, 120), (120, 140), (140, 160), (160, 180), (180, None)]
    assert [z.zone_of(v).name for v in (100, 120, 139.9, 179, 180, 230)] == [
        "Z1", "Z2", "Z2", "Z4", "Z5", "Z5",
    ]  # fmt: skip
    assert z.zone_of(None) is None and z.zone_of(math.nan) is None


def test_hr_zones_from_lthr_and_reserve() -> None:
    assert bounds(zones.hr_pct_lthr(160))[1:4] == [(136, 144), (144, 152), (152, 160)]
    hrr = zones.hr_reserve(190, 50)  # reserve 140
    assert bounds(hrr)[1] == (134, 148)  # 50 + 0.6 * 140, 50 + 0.7 * 140
    with pytest.raises(ValueError, match="not below"):
        zones.hr_reserve(50, 60)
    with pytest.raises(ValueError, match="positive"):
        zones.hr_pct_max(0)


def test_power_and_pace_zones() -> None:
    power = zones.power_pct_ftp(200)
    assert len(power.zones) == 7 and power.unit == "w"
    assert bounds(power)[0] == (None, 110) and bounds(power)[-1] == (300, None)
    pace = zones.pace_pct_threshold(300)  # 5:00/km
    # Z1 is the slowest: from 387 s/km (6:27) up; Z5 faster than threshold.
    assert bounds(pace) == [(387, None), (342, 387), (318, 342), (300, 318), (None, 300)]
    assert pace.zone_of(400).name == "Z1" and pace.zone_of(299).name == "Z5"
    assert pace.as_dict()["zones"][0] == {
        "zone": 1, "name": "Z1", "low_s_per_km": 387.0, "high_s_per_km": None,
    }  # fmt: skip


def test_time_in_zones() -> None:
    z = zones.hr_pct_max(200)
    result = zones.time_in_zones(z, [110, 125, 125, None, 185, math.nan], durations=2.0)
    assert result["total_s"] == 8.0 and result["missing_s"] == 4.0
    assert [(x["name"], x["time_s"], x["share"]) for x in result["zones"]] == [
        ("Z1", 2.0, 0.25), ("Z2", 4.0, 0.5), ("Z3", 0.0, 0.0), ("Z4", 0.0, 0.0), ("Z5", 2.0, 0.25),
    ]  # fmt: skip
    assert result["zones"][1]["low_bpm"] == 120 and result["source"] == "given"
    per_sample = zones.time_in_zones(z, [110, 185], durations=[1.0, 3.0])
    assert [x["time_s"] for x in per_sample["zones"]] == [1.0, 0, 0, 0, 3.0]
    with pytest.raises(ValueError, match="durations"):
        zones.time_in_zones(z, [110, 185], durations=[1.0])
    empty = zones.time_in_zones(z, [])
    assert empty["total_s"] == 0 and all(x["share"] is None for x in empty["zones"])


def test_zones_text() -> None:
    assert zones.zones_text(zones.hr_pct_max(200)) == (
        "HR zones (pct_max_hr) bpm: Z1 <120 · Z2 120-139 · Z3 140-159 · Z4 160-179 · Z5 >=180"
    )
    text = zones.zones_text(zones.pace_pct_threshold(300))
    assert "Z1 6:27 or slower" in text and "Z5 faster than 5:00" in text


def test_default_models_name_known_models() -> None:
    for kind, model in zones.DEFAULT_MODELS.items():
        assert model in zones.MODELS[kind]


# Own history ------------------------------------------------------------------------------------


def test_own_history_lower_is_better() -> None:
    series = [300, 290, 310, 280, 320, None, math.nan]
    h = own_history(285, series, better="lower")
    assert tuple(h) == OWN_HISTORY_KEYS
    assert h["n"] == 5 and h["median"] == 300 and h["rank"] == 2
    assert h["p10"] == pytest.approx(284.0) and h["p90"] == pytest.approx(316.0)
    assert own_history(280, series, better="lower")["rank"] == 1  # a tie is not better
    assert own_history(285, series, better="higher")["rank"] == 5


def test_own_history_edges() -> None:
    h = own_history(None, [1.0, 2.0], better="higher")
    assert h["rank"] is None and h["n"] == 2 and h["median"] == 1.5
    empty = own_history(5.0, [], better="higher")
    assert empty == {
        "value": 5.0, "n": 0, "median": None, "p10": None, "p90": None, "rank": None,
        "better": "higher",
    }  # fmt: skip
    rounded = own_history(1 / 3, [0.1, 0.2, 0.25], better="higher", digits=2)
    assert rounded["value"] == 0.33 and rounded["median"] == 0.2
    with pytest.raises(ValueError, match="better"):
        own_history(1.0, [1.0], better="faster")


def test_own_history_text() -> None:
    h = own_history(285, [300, 290, 310, 280, 320], better="lower")
    assert own_history_text(h, lambda x: f"{x:.0f}") == (
        "rank 2 against 5 values · median 300 · 80 % between 284 and 316"
    )
    assert own_history_text(own_history(1, [], better="lower")) == "no values to compare with"


# Output helpers ---------------------------------------------------------------------------------


def test_speed_fields_per_sport() -> None:
    assert speed_fields(1000 / 275, "run") == {"pace_s_per_km": 275.0, "speed_text": "4:35/km"}
    assert speed_fields(10.0, "ride") == {"speed_kmh": 36.0, "speed_text": "36.0 km/h"}
    assert speed_fields(1.0, "swim")["pace_s_per_100m"] == 100.0
    assert speed_fields(2.0, "row")["pace_s_per_500m"] == 250.0
    assert speed_fields(None, "run") == {"pace_s_per_km": None, "speed_text": None}
    assert speed_fields(3.0, "strength") == {}

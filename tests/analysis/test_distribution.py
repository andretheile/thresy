"""coach analysis distribution: Garmin's five HR zones as three, and the shape per period."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from tests.analysis.load_data import act
from thresy.analysis import distribution as di

MONDAY = date(2030, 3, 4)


def zones(*minutes: float) -> dict[str, float]:
    return {f"hrTimeInZone_{i}": m * 60 for i, m in enumerate(minutes, start=1)}


def test_polarization_index_and_labels() -> None:
    # Treff et al. 2019: log10(Z1 / Z2 * Z3 * 100), zones as fractions
    assert di.polarization_index(80, 5, 15) == round(math.log10(0.80 / 0.05 * 0.15 * 100), 2)
    assert di.polarization_index(80, 0, 20) is None and di.polarization_index(0, 0, 0) is None
    assert di.classify(80, 5, 15) == "polarized"  # PI 2.38
    assert di.classify(80, 12, 13) == "pyramidal"  # zone 3 > zone 2, but PI 1.94
    assert di.classify(75, 20, 5) == "pyramidal"
    assert di.classify(40, 45, 15) == "threshold"
    assert di.classify(40, 40, 20) == "threshold"  # zone 2 as large as zone 1
    assert di.classify(30, 20, 50) == "high_intensity"
    assert di.classify(90, 0, 10) == "polarized"  # no zone 2: the order decides
    assert di.classify(100, 0, 0) == "low_only"
    assert di.classify(0, 0, 0) is None


@pytest.mark.db
def test_weeks_from_garmin_zones(conn) -> None:
    today = MONDAY + timedelta(days=9)  # Wednesday of the second week
    # week 1: 60 + 50 + 30 min low (Garmin 1-3), 10 moderate (4), 30 high (5) -> 170 min
    act(conn, 1, MONDAY, **zones(60, 50, 30, 10, 30))
    act(conn, 2, MONDAY + timedelta(days=2))  # no zone keys
    # week 2: mostly zone 4
    act(conn, 3, today, **zones(10, 10, 20, 60, 5))
    act(conn, 4, today, type_key="cycling", **zones(100, 0, 0, 0, 0))
    r = di.distribution(conn, today, weeks=2)
    w1, w2 = r["periods"]
    assert (w1["from"], w1["to"], w1["partial"]) == (MONDAY, MONDAY + timedelta(days=6), False)
    assert w1["garmin_zones_s"] == [3600, 3000, 1800, 600, 1800]
    assert (w1["low_s"], w1["moderate_s"], w1["high_s"]) == (8400, 600, 1800)
    assert w1["low_pct"] == round(140 / 180 * 100, 1) and w1["zone_time_s"] == 180 * 60
    assert (w1["activities"], w1["with_zones"], w1["without_zones"]) == (2, 1, 1)
    assert w1["label"] == "polarized" and w1["polarization_index"] > 2
    assert w2["partial"] is True and w2["activities"] == 2
    assert w2["label"] == "pyramidal"  # 140 low (with the ride), 60 moderate, 5 high
    rides = di.distribution(conn, today, weeks=2, sports=["ride"])
    assert rides["periods"][1]["label"] == "low_only" and rides["periods"][0]["label"] is None
    assert r["total"]["zone_time_s"] == (180 + 205) * 60
    assert r["mapping"] == {"1": "low", "2": "low", "3": "low", "4": "moderate", "5": "high"}


@pytest.mark.db
def test_months_and_little_data(conn) -> None:
    today = date(2030, 3, 15)
    act(conn, 1, date(2030, 1, 20), **zones(10, 10, 10, 10, 10))  # 50 min: not classified
    act(conn, 2, date(2030, 3, 1), **zones(20, 10, 0, 50, 10))
    r = di.distribution(conn, today, months=3)
    jan, feb, mar = r["periods"]
    assert (jan["from"], jan["to"]) == (date(2030, 1, 1), date(2030, 1, 31))
    assert jan["zone_time_s"] == 3000 and jan["label"] is None
    assert feb["zone_time_s"] == 0 and feb["low_pct"] is None and feb["label"] is None
    assert mar["label"] == "threshold" and mar["partial"] is True
    assert r["period"] == "month"
    with pytest.raises(ValueError, match="not both"):
        di.distribution(conn, today, weeks=2, months=2)
    with pytest.raises(ValueError, match="--months"):
        di.distribution(conn, today, months=0)

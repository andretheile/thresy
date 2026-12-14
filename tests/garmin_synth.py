"""Synthetic Garmin feed payloads in the shapes Garmin sends them (docs/garmin-views.md).

The key paths, types and enum codes follow payloads stored by a real deployment; every value
here is made up: account and device numbers, dates (2030), scores, loads, times, weather.
Payloads come as Garmin sends them, identity fields included (``userProfilePK``, ``userId``,
``deviceId``, device ids as map keys), so tests can store them as 0.2.0 did (:func:`put_raw`)
or as the sync does now (:func:`put`, identity removed first).

Weigh-in entries are an exception: the stored samples had no weigh-ins (empty lists), so their
entry shape (``calendarDate``, ``weight`` in grams, ``date`` in epoch ms, ``sourceType``)
follows the Garmin Connect weight service as the ``garminconnect`` library documents it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from thresy import store
from thresy.garmin import feeds as registry

USER = 900001
"""A made-up account number."""
DEVICE = 3900000001
"""A made-up device id: the primary training device."""
OTHER_DEVICE = 3900000002
"""A second made-up device (an older watch)."""


def at(day: date, hour: int = 6) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def put_raw(conn: Any, feed: str, key: str, raw: Any, *, day: date | None = None,
            activity_id: int | None = None, fetched_at: datetime | None = None) -> str:  # fmt: skip
    """Store ``raw`` unchanged, as 0.2.0 did for these shapes (it removed none of their keys)."""
    return store.upsert_garmin_payload(
        conn, feed, key, raw, day=day, activity_id=activity_id, fetched_at=fetched_at
    )


def put(conn: Any, feed: str, key: str, raw: Any, **kw: Any) -> str:
    """Store ``raw`` as the sync does since 0.3.0: identity removed first."""
    base = feed.removesuffix(registry.HISTORY_SUFFIX)
    drop = registry.get(base).drop_keys_for()
    return put_raw(conn, feed, key, registry.strip_identity(raw, drop), **kw)


# Training readiness ---------------------------------------------------------------------------


def readiness_record(
    day: date,
    score: int,
    *,
    level: str = "MODERATE",
    context: str = "AFTER_WAKEUP_RESET",
    hour: int = 6,
    sleep_pct: float = 80,
    sleep_history_pct: float = 75,
    recovery_pct: float = 60,
    hrv_pct: float = 70,
    acwr_pct: float = 90,
    stress_history_pct: float = 85,
    acute_load: float = 420,
    recovery_time: float = 600,
    primary: bool = True,
) -> dict[str, Any]:
    def word(pct: float) -> str:
        for limit, name in ((40, "POOR"), (65, "MODERATE"), (85, "GOOD")):
            if pct < limit:
                return name
        return "VERY_GOOD"

    local = datetime(day.year, day.month, day.day, hour, 10)
    return {
        "userProfilePK": USER,
        "calendarDate": day.isoformat(),
        "timestamp": (local - timedelta(hours=1)).isoformat() + ".0",
        "timestampLocal": local.isoformat() + ".0",
        "deviceId": DEVICE if primary else OTHER_DEVICE,
        "level": level,
        "feedbackLong": "MOD_HRV_LOW",
        "feedbackShort": "LISTEN_TO_YOUR_BODY",
        "score": score,
        "sleepScore": 78,
        "sleepScoreFactorPercent": sleep_pct,
        "sleepScoreFactorFeedback": word(sleep_pct),
        "recoveryTime": recovery_time,
        "recoveryTimeFactorPercent": recovery_pct,
        "recoveryTimeFactorFeedback": word(recovery_pct),
        "acwrFactorPercent": acwr_pct,
        "acwrFactorFeedback": word(acwr_pct),
        "acuteLoad": acute_load,
        "stressHistoryFactorPercent": stress_history_pct,
        "stressHistoryFactorFeedback": word(stress_history_pct),
        "hrvFactorPercent": hrv_pct,
        "hrvFactorFeedback": word(hrv_pct),
        "hrvWeeklyAverage": 48,
        "sleepHistoryFactorPercent": sleep_history_pct,
        "sleepHistoryFactorFeedback": word(sleep_history_pct),
        "validSleep": True,
        "inputContext": context,
        "primaryActivityTracker": primary,
        "recoveryTimeChangePhrase": "NO_CHANGE_SLEEP",
    }


# Training status, load balance, VO2max ---------------------------------------------------------


def recorded_devices() -> list[dict[str, Any]]:
    return [
        {"deviceId": DEVICE, "imageURL": "https://example.invalid/w.png", "deviceName": "Watch",
         "category": 0},
        {"deviceId": OTHER_DEVICE, "imageURL": "https://example.invalid/o.png",
         "deviceName": "Old watch", "category": 0},
    ]  # fmt: skip


def status_record(
    day: date,
    *,
    code: int = 7,
    phrase: str = "PRODUCTIVE_2",
    acwr: float = 1.1,
    acute: float = 520,
    chronic: float = 470,
    chronic_min: float = 380,
    chronic_max: float = 640,
    acwr_status: str = "OPTIMAL",
    device: int = DEVICE,
    since: date | None = None,
) -> dict[str, Any]:
    return {
        "calendarDate": day.isoformat(),
        "sinceDate": since.isoformat() if since else None,
        "weeklyTrainingLoad": None,
        "trainingStatus": code,
        "timestamp": int(at(day).timestamp() * 1000),
        "deviceId": device,
        "loadTunnelMin": None,
        "loadTunnelMax": None,
        "loadLevelTrend": None,
        "sport": "RUNNING",
        "subSport": "GENERIC",
        "fitnessTrendSport": "RUNNING",
        "fitnessTrend": 2,
        "trainingStatusFeedbackPhrase": phrase,
        "trainingPaused": False,
        "acuteTrainingLoadDTO": {
            "acwrPercent": round(acwr * 50),
            "acwrStatus": acwr_status,
            "acwrStatusFeedback": "FEEDBACK_2",
            "dailyTrainingLoadAcute": acute,
            "maxTrainingLoadChronic": chronic_max,
            "minTrainingLoadChronic": chronic_min,
            "dailyTrainingLoadChronic": chronic,
            "dailyAcuteChronicWorkloadRatio": acwr,
        },
        "primaryTrainingDevice": device == DEVICE,
    }


def balance_record(
    day: date,
    *,
    low: float = 600,
    high: float = 900,
    anaerobic: float = 60,
    phrase: str = "HIGH_AEROBIC_OVERAGE",
    device: int = DEVICE,
) -> dict[str, Any]:
    return {
        "calendarDate": day.isoformat(),
        "deviceId": device,
        "monthlyLoadAerobicLow": low,
        "monthlyLoadAerobicHigh": high,
        "monthlyLoadAnaerobic": anaerobic,
        "monthlyLoadAerobicLowTargetMin": 450,
        "monthlyLoadAerobicLowTargetMax": 800,
        "monthlyLoadAerobicHighTargetMin": 300,
        "monthlyLoadAerobicHighTargetMax": 650,
        "monthlyLoadAnaerobicTargetMin": 100,
        "monthlyLoadAnaerobicTargetMax": 300,
        "trainingBalanceFeedbackPhrase": phrase,
        "primaryTrainingDevice": device == DEVICE,
    }


def vo2max_entry(day: date, run: float | None = None, ride: float | None = None) -> dict:
    """One element of ``max_metrics``/``max_metrics_history`` (and the shape of the training
    status's ``mostRecentVO2Max``)."""

    def value(v: float, sport: str) -> dict[str, Any]:
        return {
            "calendarDate": day.isoformat(),
            "vo2MaxPreciseValue": v,
            "vo2MaxValue": float(round(v)),
            "fitnessAge": None,
            "fitnessAgeDescription": None,
            "maxMetCategory": 0,
            "sport": sport,
            "subSport": "GENERIC",
        }

    return {
        "userId": USER,
        "generic": value(run, "RUNNING") if run is not None else None,
        "cycling": value(ride, "CYCLING") if ride is not None else None,
        "heatAltitudeAcclimation": heat_acclimation(day),
    }


def heat_acclimation(day: date) -> dict[str, Any]:
    return {
        "calendarDate": day.isoformat(),
        "altitudeAcclimationDate": day.isoformat(),
        "previousAltitudeAcclimationDate": day.isoformat(),
        "heatAcclimationDate": day.isoformat(),
        "previousHeatAcclimationDate": day.isoformat(),
        "altitudeAcclimation": 0,
        "previousAltitudeAcclimation": 0,
        "heatAcclimationPercentage": 20,
        "previousHeatAcclimationPercentage": 15,
        "heatTrend": None,
        "altitudeTrend": None,
        "currentAltitude": 100,
        "previousAltitude": 100,
        "acclimationPercentage": 20,
        "previousAcclimationPercentage": 15,
        "altitudeAcclimationLocalTimestamp": f"{day.isoformat()}T06:00:00.0",
    }


def training_status(
    day: date,
    status: dict[str, Any],
    balance: dict[str, Any] | None = None,
    vo2: dict[str, Any] | None = None,
    *,
    other_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The daily ``training_status`` payload: maps keyed by device id."""
    latest = {str(status["deviceId"]): status}
    if other_status is not None:
        latest[str(other_status["deviceId"])] = other_status
    out: dict[str, Any] = {
        "userId": USER,
        "mostRecentVO2Max": vo2,
        "mostRecentTrainingLoadBalance": None,
        "mostRecentTrainingStatus": {
            "userId": USER,
            "latestTrainingStatusData": latest,
            "recordedDevices": recorded_devices(),
            "showSelector": False,
            "lastPrimarySyncDate": day.isoformat(),
        },
        "heatAltitudeAcclimationDTO": None,
    }
    if balance is not None:
        out["mostRecentTrainingLoadBalance"] = {
            "userId": USER,
            "metricsTrainingLoadBalanceDTOMap": {str(balance["deviceId"]): balance},
            "recordedDevices": recorded_devices(),
        }
    return out


def training_status_history(start: date, end: date, records: list[dict]) -> dict[str, Any]:
    """A ``training_status_history`` chunk: ``reportData.<DEVICE_ID>[]``."""
    by_device: dict[str, list[dict]] = {}
    for r in records:
        by_device.setdefault(str(r["deviceId"]), []).append(r)
    return {
        "userId": USER,
        "fromCalendarDate": start.isoformat(),
        "toCalendarDate": end.isoformat(),
        "showSelector": False,
        "recordedDevices": recorded_devices(),
        "reportData": by_device,
    }


def training_load_balance(balance: dict[str, Any]) -> dict[str, Any]:
    return {
        "userId": USER,
        "metricsTrainingLoadBalanceDTOMap": {str(balance["deviceId"]): balance},
        "recordedDevices": recorded_devices(),
    }


# Race predictions -----------------------------------------------------------------------------


def race_prediction(day: date, t5k: float, t10k: float, half: float, marathon: float) -> dict:
    return {
        "userId": USER,
        "fromCalendarDate": day.isoformat(),
        "toCalendarDate": day.isoformat(),
        "calendarDate": day.isoformat(),
        "time5K": t5k,
        "time10K": t10k,
        "timeHalfMarathon": half,
        "timeMarathon": marathon,
    }


# Scores ---------------------------------------------------------------------------------------


def endurance_score(day: date, score: int) -> dict[str, Any]:
    return {
        "userProfilePK": USER,
        "deviceId": DEVICE,
        "calendarDate": day.isoformat(),
        "overallScore": score,
        "classification": 3,
        "feedbackPhrase": 12,
        "primaryTrainingDevice": True,
        "gaugeLowerLimit": 3000,
        "classificationLowerLimitIntermediate": 5000,
        "classificationLowerLimitTrained": 6000,
        "classificationLowerLimitWellTrained": 7000,
        "classificationLowerLimitExpert": 8000,
        "classificationLowerLimitSuperior": 9000,
        "classificationLowerLimitElite": 10000,
        "gaugeUpperLimit": 11000,
        "contributors": [
            {"activityTypeId": 1, "group": None, "contribution": 70.0},
            {"activityTypeId": None, "group": 2, "contribution": 30.0},
        ],
    }


def hill_score(day: date, score: int, strength: int, endurance: int) -> dict[str, Any]:
    return {
        "userProfilePK": USER,
        "deviceId": DEVICE,
        "calendarDate": day.isoformat(),
        "strengthScore": strength,
        "enduranceScore": endurance,
        "hillScoreClassificationId": 2,
        "overallScore": score,
        "hillScoreFeedbackPhraseId": 5,
        "vo2Max": 52,
        "vo2MaxPreciseValue": 52.3,
        "primaryTrainingDevice": True,
    }


# Thresholds -----------------------------------------------------------------------------------


def lactate_threshold(day: date, hr: float, speed_raw: float, run_ftp: float) -> dict[str, Any]:
    """The library's combined object; ``speed_raw`` as Garmin sends it (0.34 = 3.4 m/s)."""
    return {
        "speed_and_heart_rate": {
            "userProfilePK": USER,
            "version": 1,
            "calendarDate": f"{day.isoformat()}T07:00:00.0",
            "sequence": 1,
            "speed": speed_raw,
            "heartRate": hr,
            "heartRateCycling": None,
        },
        "power": {
            "userProfilePk": USER,
            "calendarDate": f"{day.isoformat()}T07:00:00.0",
            "functionalThresholdPower": run_ftp,
            "sport": "RUNNING",
            "origin": "weight",
            "isStale": False,
            "powerToWeight": 4.1,
            "weight": 70.0,
            "ftpCreateTime": f"{day.isoformat()}T07:00:00.0",
            "weightCreateTime": f"{day.isoformat()}T07:00:00.0",
        },
    }


def cycling_ftp(day: date, ftp: float) -> dict[str, Any]:
    return {
        "userProfilePK": USER,
        "version": 1,
        "calendarDate": f"{day.isoformat()}T07:00:00.0",
        "sequence": 1,
        "functionalThresholdPower": ftp,
        "sport": "CYCLING",
        "isStale": False,
        "biometricSourceType": "CHANGE_LOG",
    }


# Weather --------------------------------------------------------------------------------------


def weather(day: date, temp: float, dew: float, humidity: float, *, apparent: float | None = None,
            wind: float = 6, hour: int = 7) -> dict[str, Any]:  # fmt: skip
    """An activity's weather as Garmin sends it (temperatures in the unit of the test)."""
    return {
        "issueDate": f"{day.isoformat()}T{hour:02d}:00:00.000+0000",
        "temp": temp,
        "apparentTemp": temp if apparent is None else apparent,
        "dewPoint": dew,
        "relativeHumidity": humidity,
        "windDirection": 220,
        "windDirectionCompassPoint": "sw",
        "windSpeed": wind,
        "windGust": None,
        "latitude": 0.5,
        "longitude": 0.5,
        "weatherStationDTO": {"id": "XXXX", "name": "Made-up Station", "timezone": None},
        "weatherTypeDTO": {"weatherTypePk": None, "desc": "Partly Cloudy", "image": None},
    }


def fahrenheit(celsius: float) -> float:
    return round(celsius * 1.8 + 32)


# Weigh-ins ------------------------------------------------------------------------------------


def weigh_in(day: date, kg: float, hour: int = 7) -> dict[str, Any]:
    ms = int(datetime(day.year, day.month, day.day, hour, tzinfo=UTC).timestamp() * 1000)
    return {
        "samplePk": ms,
        "date": ms,
        "calendarDate": day.isoformat(),
        "weight": kg * 1000,
        "bmi": None,
        "bodyFat": None,
        "bodyWater": None,
        "boneMass": None,
        "muscleMass": None,
        "physiqueRating": None,
        "visceralFat": None,
        "metabolicAge": None,
        "sourceType": "MANUAL",
        "timestampGMT": ms,
        "weightDelta": None,
    }


def weigh_ins_day(day: date, entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "startDate": day.isoformat(),
        "endDate": day.isoformat(),
        "dateWeightList": entries,
        "totalAverage": total_average(),
    }


def weigh_ins_history(entries: list[dict[str, Any]]) -> dict[str, Any]:
    by_day: dict[str, list[dict]] = {}
    for e in entries:
        by_day.setdefault(e["calendarDate"], []).append(e)
    return {
        "dailyWeightSummaries": [
            {
                "summaryDate": d,
                "numOfWeightEntries": len(items),
                "latestWeight": items[-1],
                "allWeightMetrics": items,
            }
            for d, items in by_day.items()
        ],
        "totalAverage": total_average(),
        "previousDateWeight": None,
        "nextDateWeight": None,
    }


def total_average() -> dict[str, Any]:
    return {
        "from": 0,
        "until": 0,
        "weight": None,
        "bmi": None,
        "bodyFat": None,
        "bodyWater": None,
        "boneMass": None,
        "muscleMass": None,
        "physiqueRating": None,
        "visceralFat": None,
        "metabolicAge": None,
    }


# A whole history -------------------------------------------------------------------------------


def readiness_score(day: date) -> int:
    """The made-up wake-up score of a day: 40 to 79, cycling through the month."""
    return 40 + (day.toordinal() * 7) % 40


def scenario(conn: Any, today: date, *, layout: str = "scrubbed") -> None:
    """Every feed the views read, as the sync stores them: history chunks of 28 days for the
    90 days before the last 14, daily payloads for the last 14 days (today included).

    ``layout``: ``scrubbed`` stores through :func:`put` (identity removed, device keys
    replaced), ``old`` through :func:`put_raw` (as 0.2.0 stored them)."""
    store_it = put if layout == "scrubbed" else put_raw
    first_daily = today - timedelta(days=13)
    start = first_daily - timedelta(days=90)
    # History chunks, oldest first, fetched by a backfill an hour ago.
    backfill = at(today, 5)
    chunk = start
    while chunk < first_daily:
        end = min(chunk + timedelta(days=27), first_daily - timedelta(days=1))
        days = [chunk + timedelta(days=k) for k in range((end - chunk).days + 1)]
        key = f"{chunk.isoformat()}/{end.isoformat()}"
        store_it(conn, "training_readiness_history", key,
                 [readiness_record(d, readiness_score(d)) for d in days], day=chunk,
                 fetched_at=backfill)  # fmt: skip
        store_it(conn, "training_status_history", key,
                 training_status_history(chunk, end, [status_record(d, acwr=0.9, acute=400,
                                                                    chronic=450) for d in days]),
                 day=chunk, fetched_at=backfill)  # fmt: skip
        store_it(conn, "race_predictions_history", key,
                 [race_prediction(d, 1300, 2700, 6000, 12600) for d in days], day=chunk,
                 fetched_at=backfill)  # fmt: skip
        store_it(conn, "max_metrics_history", key,
                 [vo2max_entry(d, run=51.0, ride=55.0) for d in days], day=chunk,
                 fetched_at=backfill)  # fmt: skip
        store_it(conn, "weigh_ins_history", key,
                 weigh_ins_history([weigh_in(d, 71.0) for d in days if d.day == 1]), day=chunk,
                 fetched_at=backfill)  # fmt: skip
        chunk = end + timedelta(days=1)
    # Daily payloads, each fetched on its own day.
    for k in range(14):
        d = first_daily + timedelta(days=k)
        fetched = at(d, 9)
        key = d.isoformat()
        wake = readiness_record(d, readiness_score(d))
        later = readiness_record(d, readiness_score(d) - 15, context="AFTER_POST_EXERCISE_RESET",
                                 hour=12)  # fmt: skip
        store_it(conn, "training_readiness", key, [wake, later], day=d, fetched_at=fetched)
        status = status_record(d, acwr=1.0 + k / 100, acute=450 + k * 5, chronic=450,
                               since=first_daily)  # fmt: skip
        store_it(conn, "training_status", key,
                 training_status(d, status, balance_record(d), vo2max_entry(d, run=52.0)),
                 day=d, fetched_at=fetched)  # fmt: skip
        store_it(conn, "training_load_balance", key, training_load_balance(balance_record(d)),
                 day=d, fetched_at=fetched)  # fmt: skip
        store_it(conn, "race_predictions", key, [race_prediction(d, 1280, 2660, 5900, 12400)],
                 day=d, fetched_at=fetched)  # fmt: skip
        store_it(conn, "max_metrics", key, [vo2max_entry(d, run=52.0, ride=56.0)], day=d,
                 fetched_at=fetched)  # fmt: skip
        store_it(conn, "endurance_score", key, endurance_score(d, 6500 + k * 10), day=d,
                 fetched_at=fetched)  # fmt: skip
        store_it(conn, "hill_score", key, hill_score(d, 60 + k, 55, 65), day=d, fetched_at=fetched)
        if k % 7 == 0:
            store_it(conn, "weigh_ins", key, weigh_ins_day(d, [weigh_in(d, 70.5, 7),
                                                               weigh_in(d, 70.0, 20)]),
                     day=d, fetched_at=fetched)  # fmt: skip
    store_it(conn, "lactate_threshold", "current",
             lactate_threshold(today - timedelta(days=40), 171, 0.34, 310),
             fetched_at=at(today))  # fmt: skip
    store_it(conn, "cycling_ftp", "current", cycling_ftp(today - timedelta(days=60), 250),
             fetched_at=at(today))  # fmt: skip

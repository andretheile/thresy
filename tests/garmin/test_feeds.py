"""The Garmin feed registry: every method exists and takes its arguments, identity fields go,
and ``fetch_feed`` reaches only Connect API paths (the library runs offline)."""

from __future__ import annotations

import inspect
from datetime import date, timedelta

import garminconnect
import pytest
from garminconnect.client import Client

from tests import garmin_synth as gs
from tests.garmin.offline import OfflineGarmin, api_error
from thresy.garmin import ConnectClient, GarminError, GarminNotFound, feeds
from thresy.garmin.fake import FakeGarminClient
from thresy.garmin.feeds import FEEDS, HISTORY_FEEDS, CallContext
from thresy.sports import SPORTS, sport_of

D = date(2030, 1, 2)
CTX = CallContext(day=D, today=D, activity_id=123456)

LEFT_OUT = ("golf", "badge", "challenge", "alarm", "message", "solar", "ecg", "privacy")


def test_names_are_unique_and_methods_exist_with_matching_signatures() -> None:
    names = [f.name for f in FEEDS]
    assert len(names) == len(set(names)) and not set(names) & set(HISTORY_FEEDS)
    for feed in FEEDS:
        method = getattr(garminconnect.Garmin, feed.method)
        args, kwargs = feed.call(CTX)
        inspect.signature(method).bind(None, *args, **kwargs)  # None stands in for self
        if feed.history is not None:
            assert feed.scope == "day" and feed.history_name in HISTORY_FEEDS
            history = getattr(garminconnect.Garmin, feed.history.method)
            args, kwargs = feed.history_call(D, date(2030, 1, 29))
            inspect.signature(history).bind(None, *args, **kwargs)
            assert 1 <= feed.history.chunk_days <= 28
        assert feed.refresh_h > 0 or feed.scope == "activity"


def test_day_and_history_arguments_are_iso_strings() -> None:
    for feed in FEEDS:
        args, kwargs = feed.call(CTX)
        for value in (*args, *kwargs.values()):
            assert not isinstance(value, date)  # the library validates "YYYY-MM-DD" strings
        if feed.scope == "day":
            assert "2030-01-02" in args or "2030-01-02" in kwargs.values()


def test_left_out_feeds_are_not_registered() -> None:
    for feed in FEEDS:
        for word in LEFT_OUT:
            assert word not in feed.method and word not in feed.name


def test_strip_identity_removes_names_contacts_locations_serials_and_credentials() -> None:
    payload = {
        "displayName": "x",
        "fullName": "x",
        "userProfilePK": 1,
        "nested": [
            {"ownerDisplayName": "x", "ownerProfileImageUrlSmall": "u", "value": 41},
            {"contact": "someone@example.invalid", "kept": "plain text"},
        ],
        "deviceSerialNumber": "s",
        "location": {"lat": 1.0},
        "weatherLocationName": "x",
        "accessToken": "t",
        "emails": ["someone@example.invalid", "not an email"],
        "calendarDate": "2030-01-02",
        "trainingStatus": {"LoadFocus": 3, "userName": "x"},
    }
    assert feeds.strip_identity(payload) == {
        "nested": [{"value": 41}, {"kept": "plain text"}],
        "calendarDate": "2030-01-02",
        "trainingStatus": {"LoadFocus": 3},
    }
    assert feeds.strip_identity([1, "a"]) == [1, "a"]
    assert feeds.strip_identity(None) is None


def test_account_and_device_ids_go_and_device_map_keys_become_placeholders() -> None:
    day = date(2030, 1, 2)
    old = gs.status_record(day - timedelta(days=1), device=gs.OTHER_DEVICE)
    raw = gs.training_status(
        day, gs.status_record(day), gs.balance_record(day), gs.vo2max_entry(day, run=52.3),
        other_status=old,
    )  # fmt: skip
    stripped = feeds.strip_identity(raw)
    status = stripped["mostRecentTrainingStatus"]
    # The primary training device is "device" in every map of the payload, the other one
    # "device_2"; ids are gone wherever they were.
    assert list(status["latestTrainingStatusData"]) == ["device", "device_2"]
    primary = status["latestTrainingStatusData"]["device"]
    assert primary["primaryTrainingDevice"] is True and "deviceId" not in primary
    assert primary["acuteTrainingLoadDTO"]["dailyAcuteChronicWorkloadRatio"] == 1.1
    balance = stripped["mostRecentTrainingLoadBalance"]["metricsTrainingLoadBalanceDTOMap"]
    assert list(balance) == ["device"] and "deviceId" not in balance["device"]
    assert "userId" not in stripped and "userId" not in status
    assert stripped["mostRecentVO2Max"]["generic"]["vo2MaxPreciseValue"] == 52.3
    assert all("deviceId" not in d for d in status["recordedDevices"])
    assert status["recordedDevices"][0]["deviceName"] == "Watch"
    text = repr(stripped)
    assert str(gs.DEVICE) not in text and str(gs.OTHER_DEVICE) not in text
    assert str(gs.USER) not in text
    # Stripping twice changes nothing.
    assert feeds.strip_identity(stripped) == stripped

    # The history: reportData.<DEVICE_ID>[] with records of both devices.
    history = gs.training_status_history(
        day, day, [gs.status_record(day), gs.status_record(day, device=gs.OTHER_DEVICE)]
    )
    report = feeds.strip_identity(history)["reportData"]
    assert sorted(report) == ["device", "device_2"]
    assert report["device"][0]["primaryTrainingDevice"] is True

    # Lists of records lose the account and device ids; their other keys stay.
    readiness = feeds.strip_identity([gs.readiness_record(day, 60)])
    assert "userProfilePK" not in readiness[0] and "deviceId" not in readiness[0]
    assert readiness[0]["primaryActivityTracker"] is True and readiness[0]["score"] == 60
    ftp = feeds.strip_identity(gs.lactate_threshold(day, 170, 0.34, 300))
    assert "userProfilePk" not in ftp["power"] and ftp["power"]["weight"] == 70.0

    # A map under another name counts as keyed by device id only when every entry says so.
    other = {"byDevice": {"77": {"deviceId": 77, "x": 1}}, "zones": {"1": {"low": 100}}}
    assert feeds.strip_identity(other) == {"byDevice": {"device": {"x": 1}},
                                           "zones": {"1": {"low": 100}}}  # fmt: skip
    assert feeds.device_labels(other) == {"77": "device"}
    # Weather keeps its coordinates and station: the activity's own track is stored anyway.
    w = gs.weather(day, 50, 41, 70)
    assert feeds.strip_identity(w) == w


def test_parse_names_and_select() -> None:
    assert feeds.parse_names(None) is None
    assert feeds.parse_names("all") is None and feeds.parse_names(" ") is None
    assert feeds.parse_names("stress, devices ,stress") == ("stress", "devices")
    with pytest.raises(ValueError, match="unknown Garmin feed"):
        feeds.parse_names("stress,nope")
    assert [f.name for f in feeds.select(("devices", "stress"))] == ["stress", "devices"]
    opt_in = [f for f in FEEDS if f.opt_in]
    assert len(feeds.select(None, ("stress",))) == len(FEEDS) - 1 - len(opt_in)
    everything = feeds.select(None, (), feeds.opt_in_settings())
    assert len(everything) == len(FEEDS)
    assert feeds.method_for("training_status_history") == "get_weekly_training_status"
    with pytest.raises(ValueError):
        feeds.method_for("get_user_profile")


def test_opt_in_feeds_are_left_out_of_all_and_refused_by_name() -> None:
    cycle = {f.name for f in feeds.opt_in_feeds(feeds.CYCLE_TRACKING)}
    assert cycle == {"menstrual", "pregnancy_summary"}
    assert set(feeds.opt_in_settings()) == {feeds.CYCLE_TRACKING, feeds.LIFESTYLE_TRACKING}
    lifestyle = {f.name for f in feeds.opt_in_feeds(feeds.LIFESTYLE_TRACKING)}
    assert lifestyle == {"lifestyle_logging", "nutrition_food_log", "hydration", "glucose"}
    assert "health_snapshots" in {f.name for f in feeds.select()}
    assert not cycle & {f.name for f in feeds.select()}
    assert cycle <= {f.name for f in feeds.select(opted_in=(feeds.CYCLE_TRACKING,))}
    with pytest.raises(feeds.OptInError, match="menstrual is fetched only with COACH_CYCLE"):
        feeds.select(("stress", "menstrual"))
    assert [f.name for f in feeds.select(("menstrual",), opted_in={feeds.CYCLE_TRACKING})] == [
        "menstrual"
    ]
    # The cycle-tracking settings inside the user settings go while tracking is off, and a
    # day's log of sexual activity is never stored.
    profile = feeds.get("user_profile")
    raw = {"userData": {"weight": 1}, "userMenstrualCycleSettings": {"x": 1}}
    assert feeds.strip_identity(raw, profile.drop_keys_for()) == {"userData": {"weight": 1}}
    assert feeds.strip_identity(raw, profile.drop_keys_for({feeds.CYCLE_TRACKING})) == raw
    day = {"daySummary": {"dayInCycle": 3}, "dayLog": {"sexualActivity": "X", "flow": "LIGHT"}}
    kept = feeds.strip_identity(day, feeds.get("menstrual").drop_keys_for({feeds.CYCLE_TRACKING}))
    assert kept == {"daySummary": {"dayInCycle": 3}, "dayLog": {"flow": "LIGHT"}}


def test_activity_feeds_apply_by_sport_family_type_and_required_columns() -> None:
    def act(sport: str, type_key: str = "x", **columns) -> dict:
        return {"sport": sport, "type": type_key, "avg_hr": 140, "avg_power_w": None, **columns}

    sets = feeds.get("exercise_sets")
    assert sets.applies_to(act("strength")) and sets.applies_to(act("cardio", "hiit"))
    assert sets.applies_to(act("other", "fitness_equipment")) and not sets.applies_to(act("run"))
    rounds = feeds.get("rounds")
    assert rounds.applies_to(act("other", "boxing")) and not rounds.applies_to(act("strength"))
    power = feeds.get("power_time_in_zones")
    assert not power.applies_to(act("ride")) and power.applies_to(act("ride", avg_power_w=180))
    assert not feeds.get("hr_time_in_zones").applies_to(act("swim", avg_hr=None))
    assert feeds.get("typed_splits").applies_to(act("other"))
    assert not feeds.get("stress").applies_to(act("run"))


def test_activity_feed_sports_are_sport_families() -> None:
    for feed in FEEDS:
        if feed.scope != "activity":
            assert feed.sports is None and not feed.extra_types and not feed.requires
            continue
        assert feed.sports is None or feed.sports <= set(SPORTS), feed.name
        # An extra type is only needed when its family is not listed already.
        assert all(sport_of(t) not in (feed.sports or ()) for t in feed.extra_types), feed.name


def test_cost_estimates() -> None:
    day = feeds.requests_per_day([f for f in FEEDS if f.scope != "activity"])
    assert 50 < day < 400
    assert feeds.requests_per_day([feeds.get("activity")], activities_per_day=2) == 2
    assert feeds.history_requests_per_year(FEEDS) == sum(
        14 * f.requests for f in FEEDS if f.history
    )


# Through the real library, offline ------------------------------------------------------------


@pytest.fixture
def offline(monkeypatch) -> OfflineGarmin:
    test = OfflineGarmin(monkeypatch)

    def no_network(*_args, **_kwargs):
        raise AssertionError("a feed method left the Connect API GET path")

    monkeypatch.setattr(Client, "request", no_network)
    monkeypatch.setattr(Client, "post", no_network)
    monkeypatch.setattr(Client, "put", no_network)
    monkeypatch.setattr(Client, "delete", no_network)
    return test


@pytest.fixture
def client(offline) -> ConnectClient:
    garmin = garminconnect.Garmin()
    garmin.display_name = "synthetic-user"
    garmin.unit_system = "metric"
    return ConnectClient(garmin)


def every_call() -> list[tuple[str, tuple, dict]]:
    calls = []
    for feed in FEEDS:
        args, kwargs = feed.call(CTX)
        calls.append((feed.name, args, kwargs))
        if feed.history is not None:
            args, kwargs = feed.history_call(D, date(2030, 1, 29))
            calls.append((feed.history_name, args, kwargs))
    return calls


@pytest.mark.parametrize(("name", "args", "kwargs"), every_call(), ids=lambda v: str(v)[:40])
def test_every_feed_call_reaches_only_connect_api_paths(offline, client, name, args, kwargs):
    offline.routes["/"] = []  # also ends the paging of list methods
    client.fetch_feed(name, *args, **kwargs)
    paths = offline.paths()
    assert paths, f"{name} made no request"
    for path in paths:
        assert path.startswith("/") and "//" not in path, path  # connectapi.garmin.com only
    # No hidden extra requests. The time zone lookup of methods that need the athlete's
    # today (only lactate_threshold) happens once per client.
    expected = feeds.BY_NAME[name].requests if name in feeds.BY_NAME else 1
    lookups = [p for p in paths if p.startswith("/userprofile-service/userprofile/personal-")]
    assert len(paths) - len(lookups) == expected, paths
    assert len(lookups) <= (1 if name == "lactate_threshold" else 0), paths


def test_fetch_feed_refuses_unregistered_names(client) -> None:
    with pytest.raises(ValueError, match="unknown Garmin feed"):
        client.fetch_feed("delete_activity", 1)


def test_fetch_feed_translates_errors_and_empties(offline, client) -> None:
    offline.routes["/"] = api_error(403)
    with pytest.raises(GarminError) as info:
        client.fetch_feed("hill_score", "2030-01-02")
    assert "403" in str(info.value) and not isinstance(info.value, GarminNotFound)
    offline.routes["/"] = api_error(404)
    with pytest.raises(GarminNotFound):
        client.fetch_feed("hill_score", "2030-01-02")
    offline.routes["/"] = {}
    assert client.fetch_feed("hill_score", "2030-01-02") is None


# The fake ---------------------------------------------------------------------------------------


def test_fake_serves_payloads_by_argument_prefix_and_counts_calls() -> None:
    fake = FakeGarminClient()
    fake.set_feed("user_profile", {"weight": 70})
    fake.set_feed("stress", {"avg": 30})
    fake.set_feed("stress", {"avg": 40}, D)
    assert fake.fetch_feed("user_profile") == {"weight": 70}
    assert fake.fetch_feed("stress", "2030-01-02") == {"avg": 40}
    assert fake.fetch_feed("stress", "2030-01-03") == {"avg": 30}
    assert fake.fetch_feed("spo2", "2030-01-03") is None
    fake.fail_feed("stress", api_error(500), args=(D,))
    with pytest.raises(garminconnect.GarminConnectConnectionError):
        fake.fetch_feed("stress", "2030-01-02")
    assert fake.fetch_feed("stress", "2030-01-02") == {"avg": 40}
    assert fake.feed_calls("stress") == [("2030-01-02",), ("2030-01-03",)] + [("2030-01-02",)] * 2
    assert fake.call_count("fetch_feed") == 6
    with pytest.raises(ValueError):
        fake.fetch_feed("nope")

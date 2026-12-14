"""thresy.sports, and its database twin thresy_sport() from migration 0006."""

from __future__ import annotations

import pytest

from thresy import sports, store

OLD_RUN_TYPES = {
    "running",
    "trail_running",
    "treadmill_running",
    "track_running",
    "indoor_running",
    "ultra_run",
    "virtual_run",
    "street_running",
}

# (typeKey, typeId, parentTypeId, family): type keys as they appear in Garmin data.
REAL_TYPES = [
    ("running", 1, 17, "run"),
    ("track_running", 8, 1, "run"),
    ("trail_running", 6, 1, "run"),
    ("treadmill_running", 18, 1, "run"),
    ("cycling", 2, 17, "ride"),
    ("road_biking", 10, 2, "ride"),
    ("gravel_cycling", 143, 2, "ride"),
    ("indoor_cycling", 25, 2, "ride"),
    ("lap_swimming", 27, 26, "swim"),
    ("open_water_swimming", 28, 26, "swim"),
    ("hiking", 3, 17, "walk"),
    ("walking", 9, 17, "walk"),
    ("mountaineering", 37, 4, "walk"),
    ("multi_sport", 89, 17, "multisport"),
    ("resort_skiing", 251, 165, "ski"),
    ("strength_training", 13, 29, "strength"),
    ("bouldering", 174, 29, "climb"),
    ("breathwork", 164, 4, "mobility"),
]

# (typeKey, parentTypeId, family) for keys the table does not know: keyword rules, their order,
# and the parent fallback.
RULE_CASES = [
    ("motorbike_trail", 2, "other"),  # "motor" before "bik"
    ("motorcycling_v2", None, "other"),  # "motor" before "cycl"
    ("swim_to_bike_transition", 26, "multisport"),  # multisport before swim and ride
    ("swimtobiketransition", None, "multisport"),
    ("swimToBikeTransition", None, "multisport"),  # keys compare in lower case
    ("bike_to_run_transition", None, "multisport"),
    ("triathlon_race", None, "multisport"),
    ("trail_run", None, "run"),  # suffix _run
    ("Trail_Running_V2", None, "run"),
    ("run", 2, "ride"),  # no "_run" suffix, no keyword: parent type
    ("open_water_swim_v2", None, "swim"),
    ("e_bike_road", None, "ride"),
    ("cyclocross_race", None, "ride"),
    ("virtual_ride_v2", None, "ride"),
    ("water_skiing", None, "other"),  # not snow
    ("jet_skiing", None, "other"),
    ("ski_mountaineering", None, "ski"),  # ski before walk
    ("indoor_skiing", None, "ski"),
    ("splitboarding_snowboard", None, "ski"),
    ("indoor_rowing_v2", None, "row"),
    ("whitewater_kayaking", None, "paddle"),
    ("canoeing", None, "paddle"),
    ("stand_up_paddling", None, "paddle"),
    ("stair_stepper", None, "cardio"),  # not climb
    ("floor_climbing_v2", None, "cardio"),
    ("gym_cardio", None, "cardio"),
    ("hiit_v2", 29, "cardio"),
    ("ice_climbing", None, "climb"),
    ("indoor_bouldering", 29, "climb"),
    ("nordic_walking", None, "walk"),
    ("snowshoeing", None, "walk"),
    ("snow_shoe", 165, "walk"),
    ("hiking_v2", None, "walk"),
    ("strength_v2", 29, "strength"),
    ("stretching", None, "mobility"),
    ("meditation_v2", None, "mobility"),
    ("breathing", None, "mobility"),
    ("pilates_mat", None, "mobility"),
    ("kitesurfing", 228, "other"),
    ("skating_ws", 165, "other"),  # no keyword, and winter sports is no family
    ("golf", 17, "other"),
    ("something_new", 1, "run"),
    ("something_new", 2, "ride"),
    ("something_new", 26, "swim"),
    ("something_new", 17, "other"),  # "all"
    ("something_new", 29, "other"),  # fitness equipment: strength and bouldering alike
    ("something_new", 4, "other"),
    ("something_new", None, "other"),
    ("unknown", 1, "run"),  # what activity_row stores without a type key
    ("", 2, "ride"),
    (None, 26, "swim"),
    (None, None, "other"),
    ("hiking", 2, "walk"),  # the table beats the parent
    ("new_walk_mode", 1, "walk"),  # a keyword beats the parent
]


def keyword_cases() -> list[tuple[str, str]]:
    """Every keyword of every rule, alone in an otherwise neutral key: no earlier rule takes
    a word that belongs to a later one."""
    return [(f"zz_{word}_zz", sport) for sport, words in sports.KEYWORD_RULES for word in words]


def test_families() -> None:
    assert sports.SPORTS == (
        "run", "ride", "swim", "walk", "ski", "row", "paddle", "climb", "strength", "cardio",
        "mobility", "multisport", "other",
    )  # fmt: skip
    assert set(sports.TYPE_SPORTS.values()) <= set(sports.SPORTS)
    assert {s for s, _ in sports.KEYWORD_RULES} <= set(sports.SPORTS)
    assert set(sports.PARENT_SPORTS.values()) <= set(sports.SPORTS)
    assert all(key == key.lower() for key in sports.TYPE_SPORTS)


def test_table_maps_every_key_to_its_family() -> None:
    for key, sport in sports.TYPE_SPORTS.items():
        assert sports.sport_of(key) == sport, key
        assert sports.sport_of(key.upper()) == sport, key


def test_old_run_types_are_still_runs() -> None:
    assert OLD_RUN_TYPES <= sports.RUN_TYPES
    assert store.RUN_TYPES == sports.RUN_TYPES
    assert {k for k, s in sports.TYPE_SPORTS.items() if s == "run"} == sports.RUN_TYPES
    for key in OLD_RUN_TYPES:
        assert sports.is_run(key) and sports.sport_of(key) == "run"


@pytest.mark.parametrize(("key", "type_id", "parent", "sport"), REAL_TYPES)
def test_real_garmin_types(key: str, type_id: int, parent: int, sport: str) -> None:
    assert sports.sport_of(key, parent) == sport
    assert key in sports.TYPE_SPORTS
    assert sports.is_run(key, parent) == (sport == "run")


@pytest.mark.parametrize(("key", "parent", "sport"), RULE_CASES)
def test_keyword_rules_and_parent_fallback(key: str | None, parent: int | None, sport: str) -> None:
    assert sports.sport_of(key, parent) == sport


def test_no_rule_shadows_a_later_one() -> None:
    for key, sport in keyword_cases():
        assert sports.sport_of(key) == sport, key


def test_display_metric_and_format_speed() -> None:
    assert sports.display_metric("run") == sports.display_metric("walk") == "pace_per_km"
    assert {sports.display_metric(s) for s in ("ride", "ski", "paddle")} == {"speed_kmh"}
    assert sports.display_metric("swim") == "pace_per_100m"
    assert sports.display_metric("row") == "pace_per_500m"
    assert sports.display_metric("strength") == sports.display_metric("other") == "time"
    assert sports.format_speed(10 / 3, "run") == "5:00/km"
    assert sports.format_speed(1000 / 359.9, "walk") == "5:59/km"  # cut, like the runs view
    # 1180 s over 5 km: 1000 / (5000 / 1180) is 235.99999999999997 in floating point
    assert sports.format_speed(5000 / 1180, "run") == "3:56/km"
    assert sports.format_speed(100 / 105, "swim") == "1:45/100m"
    assert sports.format_speed(500 / 121, "row") == "2:01/500m"
    assert sports.format_speed(25 / 3.6, "ride") == "25.0 km/h"
    assert sports.format_speed(1.0, "swim") == "1:40/100m"
    assert sports.format_speed(4.0, "row") == "2:05/500m"
    assert sports.format_speed(3.0, "strength") is None
    assert sports.format_speed(None, "run") is None
    assert sports.format_speed(0.0, "ride") is None
    assert sports.format_speed(float("nan"), "run") is None


def test_activity_parent_type_id() -> None:
    def parent(value: object) -> int | None:
        return store.activity_parent_type_id({"activityType": {"parentTypeId": value}})

    assert parent(17) == 17 and parent(17.0) == 17 and parent("26") == 26
    assert parent(2.5) is None and parent("x") is None and parent(True) is None
    assert parent(None) is None and parent(10**12) is None
    assert store.activity_parent_type_id({}) is None
    assert store.activity_parent_type_id({"activityType": "running"}) is None
    assert (
        store.activity_parent_type_id({"activityType": {}, "activityTypeDTO": {"parentTypeId": 2}})
        == 2
    )


# The database twin --------------------------------------------------------------------------

PARENT_PAYLOADS = [
    {"activityType": {"typeKey": "x", "parentTypeId": 17}},
    {"activityType": {"parentTypeId": 17.0}},
    {"activityType": {"parentTypeId": "26"}},
    {"activityType": {"parentTypeId": -3}},
    {"activityType": {"parentTypeId": 2.5}},
    {"activityType": {"parentTypeId": "two"}},
    {"activityType": {"parentTypeId": True}},
    {"activityType": {"parentTypeId": None}},
    {"activityType": {"parentTypeId": 10**12}},
    {"activityType": {"parentTypeId": [1]}},
    {"activityType": {}, "activityTypeDTO": {"parentTypeId": 2}},
    {"activityTypeDTO": {"parentTypeId": 1}},
    {"activityType": "running"},
    {"activityType": None},
    {},
]


@pytest.mark.db
def test_sql_mapping_matches_python(conn) -> None:
    cases: list[tuple[str | None, int | None]] = [(k, None) for k in sports.TYPE_SPORTS]
    cases += [(k.upper(), 2) for k in sports.TYPE_SPORTS]
    cases += [(k, p) for k, _, p, _ in REAL_TYPES]
    cases += [(k, p) for k, p, _ in RULE_CASES]
    cases += [(k, None) for k, _ in keyword_cases()]
    cases += [(k, p) for k, _ in keyword_cases() for p in (1, 2, 26, 17)]
    rows = conn.execute(
        "SELECT k, p, thresy_sport(k, p) AS sport FROM unnest(%s::text[], %s::int[]) AS t(k, p)",
        ([k for k, _ in cases], [p for _, p in cases]),
    ).fetchall()
    assert len(rows) == len(cases)
    mismatches = [
        (r["k"], r["p"], r["sport"], sports.sport_of(r["k"], r["p"]))
        for r in rows
        if r["sport"] != sports.sport_of(r["k"], r["p"])
    ]
    assert mismatches == []


@pytest.mark.db
def test_sql_parent_type_id_matches_python(conn) -> None:
    for payload in PARENT_PAYLOADS:
        found = conn.execute(
            "SELECT thresy_parent_type_id(%s) AS p", (store.to_jsonb(payload),)
        ).fetchone()["p"]
        assert found == store.activity_parent_type_id(payload), payload


@pytest.mark.db
def test_migration_backfills_stored_history(fresh_db, tmp_path) -> None:
    """Activities stored before 0006 get the same sport, is_run and summary columns from their
    raw payload as thresy.store.activity_row gives a new upsert."""
    import shutil

    from tests import synthetic
    from tests.test_store import RIDE_SUMMARY, STRENGTH_SUMMARY, SWIM_SUMMARY
    from thresy import db, migrate

    before = tmp_path / "before"
    before.mkdir()
    for m in migrate.discover():
        if m.version < 6:
            shutil.copy(m.path, before / m.filename)

    def payload(activity_id: int, key: str, parent: int | None, **extra: object) -> dict:
        p = synthetic.activity(activity_id, type_key=key, **extra)
        if parent is None:
            del p["activityType"]["parentTypeId"]
        else:
            p["activityType"]["parentTypeId"] = parent
        return p

    payloads = [
        payload(1, "running", 17),
        payload(2, "obstacle_run", 1),  # a run now, not before
        payload(3, "road_biking", 2, **RIDE_SUMMARY),
        payload(4, "lap_swimming", 26, **SWIM_SUMMARY),
        payload(5, "indoor_rowing", 29, strokes=850.0),
        payload(6, "strength_training", 29, **STRENGTH_SUMMARY),
        payload(7, "brand_new_type", 26, averageSpeed="1.0"),  # a string is no number
        payload(8, "brand_new_type", None),
        {**payload(9, "x", None), "activityType": "virtual_ride"},
    ]
    with db.connect(fresh_db.app_url) as conn:
        migrate.migrate(conn, before)
        with conn.cursor() as cur:
            for p in payloads:
                row = store.activity_row(p)
                cur.execute(
                    "INSERT INTO activities (id, local_date, type, is_run, raw, source)"
                    " VALUES (%s, %s, %s, %s, %s, 'legacy')",
                    (row["id"], row["local_date"], row["type"], row["type"] in OLD_RUN_TYPES,
                     store.to_jsonb(p)),
                )  # fmt: skip
        cur_row = conn.execute("SELECT is_run FROM activities WHERE id = 2").fetchone()
        assert cur_row == {"is_run": False}
        runs_columns = (
            "SELECT column_name, data_type, ordinal_position FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = 'runs'"
            " ORDER BY ordinal_position"
        )
        runs_before = conn.execute(runs_columns).fetchall()

        applied = [m.version for m in migrate.migrate(conn)]
        assert applied == [m.version for m in migrate.discover() if m.version >= 6]
        assert conn.execute(runs_columns).fetchall() == runs_before  # names, order, types
        stored = {r["id"]: r for r in conn.execute("SELECT * FROM activities")}
        columns = list(store.ACTIVITY_COLUMNS)
        new_columns = [*columns[columns.index("sport") :], "is_run"]  # those of 0006
        for p in payloads:
            expected = store.activity_row(p)
            got = stored[expected["id"]]
            for column in new_columns:
                if isinstance(expected[column], float):
                    assert got[column] == pytest.approx(expected[column], rel=1e-6), column
                else:
                    assert got[column] == expected[column], (expected["id"], column)
        assert [stored[i]["sport"] for i in range(1, 10)] == [
            "run", "run", "ride", "swim", "row", "strength", "swim", "other", "ride",
        ]  # fmt: skip
        assert stored[2]["is_run"] is True
        assert stored[4]["pool_length_m"] == 25.0 and stored[3]["strokes"] is None
        # the runs view did not change its columns, and follows is_run
        assert [r["id"] for r in conn.execute("SELECT id FROM runs ORDER BY id")] == [1, 2]

"""coach chat search: read-only search of the chat log, on synthetic messages."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from thresy.tools import chat

from .test_send import coach

ZONE = "Europe/Berlin"  # UTC+1 in January
KNEE = "My left knee hurts after the long run"

LONG = (
    "Morning: today stays easy because of the knee, and we look again tomorrow. "
    + "Some more words follow here so that the message is much longer than one snippet. " * 3
)
MESSAGES = [
    # (UTC time, direction, kind, text)
    (datetime(2030, 1, 1, 18, 0, tzinfo=UTC), "in", "text", KNEE),
    (datetime(2030, 1, 2, 7, 0, tzinfo=UTC), "out", "text", LONG),
    (datetime(2030, 1, 3, 12, 0, tzinfo=UTC), "in", "choice_answer", "Easy 8 km"),
    (datetime(2030, 1, 4, 9, 0, tzinfo=UTC), "in", "text", "Knie tut weh, ÜBELKEIT auch"),
    (datetime(2030, 1, 5, 9, 0, tzinfo=UTC), "out", "text", "Pace 4:05 at 100% effort, plan_b"),
    (datetime(2030, 1, 6, 9, 0, tzinfo=UTC), "in", "photo", None),
]


@pytest.fixture
def messages(conn) -> None:
    for ts, direction, kind, text in MESSAGES:
        conn.execute(
            "INSERT INTO messages (ts, chat_id, direction, kind, text, transport)"
            " VALUES (%s, '1', %s, %s, %s, 'telegram')",
            (ts, direction, kind, text),
        )


@pytest.fixture
def ro_env(test_db, tmp_path, monkeypatch) -> dict[str, str]:
    monkeypatch.chdir(tmp_path)
    return {"COACH_DATABASE_URL_RO": test_db.ro_url, "COACH_TZ": ZONE}


def _search(env: dict[str, str], *args: str) -> dict:
    result = coach(["chat", "search", *args, "--json"], env)
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


@pytest.mark.db
def test_search_both_directions_newest_first(messages, ro_env) -> None:
    data = _search(ro_env, "KNEE")
    assert [h["direction"] for h in data["hits"]] == ["out", "in"]
    out, inbound = data["hits"]
    assert out["local"] == "2030-01-02T08:00:00" and inbound["local"] == "2030-01-01T19:00:00"
    assert out["ts"] == "2030-01-02T07:00:00+00:00" and data["time_zone"] == ZONE
    assert inbound["text"] == KNEE
    assert out["text"] == LONG and "knee" in out["snippet"] and len(out["snippet"]) < 180
    assert data["count"] == 2 and data["truncated"] is False and data["since"] is None
    text = coach(["chat", "search", "knee"], ro_env).output.splitlines()
    assert text[0] == (
        f'2 messages containing "knee" in the whole chat log, newest first (times {ZONE}):'
    )
    assert text[1].startswith("2030-01-02 08:00 coach: Morning: today stays easy")
    assert text[2] == f"2030-01-01 19:00 athlete: {KNEE}"


@pytest.mark.db
def test_every_word_must_occur_and_phrases_stay_together(messages, ro_env) -> None:
    assert [h["text"] for h in _search(ro_env, "run", "knee")["hits"]] == [MESSAGES[0][3]]
    assert _search(ro_env, "knee long")["hits"] == []  # a phrase: not in that order
    assert len(_search(ro_env, "long run")["hits"]) == 1
    assert _search(ro_env, "knee", "--direction", "in")["count"] == 1
    assert _search(ro_env, "knee", "--direction", "out")["hits"][0]["direction"] == "out"


@pytest.mark.db
def test_case_insensitive_beyond_ascii_and_wildcards_are_literal(messages, ro_env) -> None:
    (hit,) = _search(ro_env, "übelkeit")["hits"]
    assert hit["text"].startswith("Knie")
    assert [h["text"] for h in _search(ro_env, "100%")["hits"]] == [MESSAGES[4][3]]
    assert [h["text"] for h in _search(ro_env, "%")["hits"]] == [MESSAGES[4][3]]
    assert _search(ro_env, "n_b")["count"] == 1 and _search(ro_env, "_")["count"] == 1
    (answer,) = _search(ro_env, "easy 8")["hits"]
    assert answer["kind"] == "choice_answer"
    lines = coach(["chat", "search", "easy 8"], ro_env).output.splitlines()
    assert lines[1] == "2030-01-03 13:00 athlete [choice_answer]: Easy 8 km"


@pytest.mark.db
def test_limit_and_no_hits(messages, ro_env) -> None:
    data = _search(ro_env, "e", "--limit", "2")
    assert data["count"] == 2 and data["truncated"] is True
    assert [h["local"][:10] for h in data["hits"]] == ["2030-01-05", "2030-01-04"]
    text = coach(["chat", "search", "e", "-n", "2"], ro_env).output
    assert "only the newest 2 shown; there are more" in text
    none = coach(["chat", "search", "marathon", "--direction", "in"], ro_env)
    assert none.exit_code == 0
    assert none.output.strip() == (
        'no messages from the athlete containing "marathon" in the whole chat log'
    )


@pytest.mark.db
def test_days_counts_local_days(messages, ro_conn) -> None:
    zone = ZoneInfo(ZONE)
    now = datetime(2030, 1, 5, 12, 0, tzinfo=UTC)
    result = chat.search(ro_conn, ["e"], zone=zone, days=2, now=now)
    assert result.since == date(2030, 1, 4)
    assert [h.local.date() for h in result.hits] == [date(2030, 1, 5), date(2030, 1, 4)]
    assert "since 2030-01-04" in result.text()
    # the knee message at 19:00 local on 1 January counts for the 1st, the first of 5 days
    knee = chat.search(ro_conn, ["knee"], zone=zone, days=5, now=now)
    assert [h.direction for h in knee.hits] == ["out", "in"]
    four = chat.search(ro_conn, ["knee"], zone=zone, days=4, now=now)
    assert [h.direction for h in four.hits] == ["out"]


def test_terms_and_snippets() -> None:
    assert chat.clean_terms(["  long   run ", "", "knee"]) == ["long run", "knee"]
    with pytest.raises(ValueError):
        chat.clean_terms([" ", ""])
    assert chat.like_pattern("100%_a\\b") == "%100\\%\\_a\\\\b%"
    text = "one two three four five six seven eight nine ten"
    assert chat.snippet(text, "FIVE", context=8) == "…four five six…"
    assert chat.snippet(text, "one", context=8) == "one two…"
    assert chat.snippet("short\nmessage", "message") == "short message"


@pytest.mark.db
def test_needs_the_read_only_url(test_db, tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = coach(["chat", "search", "knee"], {"COACH_DATABASE_URL": test_db.app_url})
    assert result.exit_code == 1 and "COACH_DATABASE_URL_RO" in result.output
    empty = coach(["chat", "search", " "], {"COACH_DATABASE_URL_RO": test_db.ro_url})
    assert empty.exit_code == 1 and "at least one word" in empty.output

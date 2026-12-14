"""Every setting the bridge reads, or hands to the agent, can be set in production and is
discoverable: the bridge service in compose.yml passes it, .env.example names it."""

from __future__ import annotations

from pathlib import Path

from thresy.bridge.settings import BridgeSettings
from thresy.config import Settings

ROOT = Path(__file__).resolve().parents[2]
HANDED_TO_AGENT = (
    "tz",
    "language",
    "name",
    "athlete_sex",
    "sports",
    "debrief_sports",
    "cycle_tracking",
    "lifestyle_tracking",
)
"""Core settings the bridge hands to the agent (``Bridge.agent_env``) for the coach's commands."""


def test_every_bridge_setting_reaches_the_container_and_the_example() -> None:
    """Like the guard of the sync settings (tests/sync/test_config.py). The example may list
    rarer bridge settings by suffix (`_CONTEXT_HOURS`) in its "also" note."""
    compose = (ROOT / "compose.yml").read_text("utf-8")
    block = compose.split("\n  bridge:\n", 1)[1].split("\n  backup:\n", 1)[0]
    example = (ROOT / ".env.example").read_text("utf-8")
    assert all(field in Settings.model_fields for field in HANDED_TO_AGENT)
    names = [f"COACH_{field.upper()}" for field in (*BridgeSettings.model_fields, *HANDED_TO_AGENT)]
    assert "COACH_BRIDGE_QUIET_HOURS" in names and "COACH_ATHLETE_SEX" in names
    assert "COACH_CYCLE_TRACKING" in names and "COACH_LIFESTYLE_TRACKING" in names
    assert "COACH_SPORTS" in names and "COACH_DEBRIEF_SPORTS" in names
    missing_compose = [n for n in names if f"\n      {n}:" not in block]
    missing_example = [
        n for n in names if n not in example and n.removeprefix("COACH_BRIDGE") not in example
    ]
    assert missing_compose == [] and missing_example == []

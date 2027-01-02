"""The list ``coach apply`` works through: its form, its bounds and the allowed commands.

No database here, and cheap to import: the command's help lists :data:`ALLOWED`.
:mod:`thresy.tools.apply` runs the changes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

MAX_INPUT_BYTES = 1_000_000
MAX_CHANGES = 50
MAX_WORDS = 64
MAX_WORD_CHARS = 2_000
MAX_COMMAND_CHARS = 8_000
BUDGET_RESERVE_S = 5.0
"""No change starts with less than this (at most half the budget) left."""

_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

HANGBOARD_PLAN = ("hangboard", "plan")
"""Changes something only with ``--save``."""

ALLOWED: frozenset[tuple[str, ...]] = frozenset(
    tuple(path.split())
    for path in (
        "plan add",
        "plan change",
        "plan move",
        "plan done",
        "plan skip",
        "plan link",
        "plan delete",
        "races add",
        "races change",
        "races result",
        "races delete",
        "manual add",
        "manual change",
        "manual delete",
        "athlete thresholds set",
        "athlete thresholds delete",
        "athlete cycle log",
        "athlete cycle delete",
        "athlete log add",
        "athlete log delete",
        "hangboard my-board add",
        "hangboard my-board default",
        "hangboard my-board remove",
        "hangboard test",
        "hangboard log",
        "hangboard delete",
        "hangboard plan",
    )
)
"""The commands that only change the athlete's own records in the database. None of them reads or
writes a file or uses the network (tests/tools/test_apply.py holds them to it)."""


class InputError(ValueError):
    """The input is not the documented form."""


@dataclass
class Result:
    """What became of one entry of the list."""

    id: str | None
    status: str
    """``done``, ``failed``, ``already``, ``refused``, ``unknown`` or ``waiting``."""
    exit_code: int | None = None
    output: str = ""
    outcome: str | None = None
    """With ``already``: how the first run ended, ``done`` or ``failed``."""

    def as_dict(self) -> dict[str, Any]:
        data = {
            "id": self.id,
            "status": self.status,
            "exit_code": self.exit_code,
            "output": self.output,
        }
        if self.outcome is not None:
            data["outcome"] = self.outcome
        return data

    def line(self) -> str:
        """One line of text, whatever the command printed."""
        status = f"{self.status} ({self.outcome})" if self.outcome else self.status
        said = " ".join(self.output.split())
        return f"{self.id or '-'}  {status}" + (f"  {said}" if said else "")


def parse(raw: bytes) -> list[Any]:
    """The entries of ``{"changes": [...]}``, not checked one by one yet."""
    if len(raw) > MAX_INPUT_BYTES:
        raise InputError(f"the input is longer than {MAX_INPUT_BYTES:,} bytes")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise InputError("the input is not JSON in UTF-8") from exc
    if not isinstance(data, dict) or not isinstance(data.get("changes"), list):
        raise InputError(
            'the input must be an object with a list "changes":'
            ' {"changes": [{"id": "c-1", "do": ["plan", "skip", "12"]}]}'
        )
    return data["changes"]


def _unusable(char: str) -> bool:
    code = ord(char)
    return (code < 32 and char not in "\n\r\t") or code == 127 or 0xD800 <= code <= 0xDFFF


def usable_id(entry: Any) -> str | None:
    """The entry's id when it has a proper one."""
    given = entry.get("id") if isinstance(entry, dict) else None
    return given if isinstance(given, str) and _ID.fullmatch(given) else None


@dataclass(frozen=True)
class Change:
    id: str
    words: tuple[str, ...]
    path: tuple[str, ...]


def check(entry: Any) -> Change | Result:
    """The change an entry asks for, or the refusal that says what is wrong with it."""
    change_id = usable_id(entry)

    def refuse(why: str) -> Result:
        return Result(change_id, "refused", output=why)

    if not isinstance(entry, dict):
        return refuse('an entry must be an object with "id" and "do"')
    if change_id is None:
        return refuse('"id" must be 1 to 64 letters, digits, dots, underscores or hyphens')
    words = entry.get("do")
    if not isinstance(words, list) or not all(isinstance(w, str) for w in words):
        return refuse('"do" must be a list of strings, the words of one coach command')
    if words[:1] == ["coach"]:
        words = words[1:]
    if not words:
        return refuse('"do" names no command')
    if len(words) > MAX_WORDS:
        return refuse(f"a command has at most {MAX_WORDS} words")
    if any(len(w) > MAX_WORD_CHARS for w in words) or sum(map(len, words)) > MAX_COMMAND_CHARS:
        return refuse(
            f"a word has at most {MAX_WORD_CHARS:,} characters, a command {MAX_COMMAND_CHARS:,}"
        )
    if any(_unusable(c) for w in words for c in w):
        return refuse("a word holds a control character")
    path = next((p for n in (2, 3) if (p := tuple(words[:n])) in ALLOWED), None)
    if path is None:
        return refuse(
            "not a command coach apply runs: only those that change the athlete's own records"
            " (coach apply --help lists them)"
        )
    if "--help" in words:
        return refuse("--help changes nothing")
    if path == HANGBOARD_PLAN and "--save" not in words:
        return refuse("coach hangboard plan changes nothing without --save")
    if off := _switched_off(path):
        return refuse(off)
    return Change(change_id, tuple(words), path)


def _switched_off(path: tuple[str, ...]) -> str | None:
    """The note of an opt-in that is off. The command itself would print it and exit 0, which
    would use up the id as done although nothing was stored."""
    from thresy.analysis import cycle, lifestyle
    from thresy.config import get_settings

    if path[:2] == ("athlete", "cycle") and not get_settings().cycle_tracking:
        return cycle.OFF_NOTE
    if path[:2] == ("athlete", "log") and not get_settings().lifestyle_tracking:
        return lifestyle.OFF_NOTE
    return None

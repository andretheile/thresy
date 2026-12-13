"""The evaluation catalog: which tested ``coach`` command answers which question.

The coach agent looks a question up here (``coach analysis catalog --search WORDS``) before it
writes SQL or a script. Every entry names a command line, the one question it answers, its
group, the sport families it is meant for, its main JSON keys and where its numbers are
defined. Entries are registered next to their command, by the package that owns it::

    from thresy import catalog

    @catalog.evaluation(
        "coach analysis activity [ACTIVITY] [--plot]",
        question="How did one run go: splits, halves, heart-rate drift, climbs and stops?",
        group="session",
        sports=("run", "walk"),
        outputs=("totals", "splits", "halves", "drift", "climbs", "stops"),
        doc="docs/analysis/session.md#activity",
    )
    @app.command()
    def activity(...): ...

or, where a decorator does not fit, with the same arguments as a call:
``catalog.register("coach sql QUERY", question=..., group="helpers", ...)``. One command may
have several entries (a second question it answers, with the options that answer it); each
``name`` is unique.

The registry fills when the modules that define the commands are imported. :func:`load`
imports all of them (every plugin of ``coach``), so :func:`entries` is complete after it.

Standard library only (plus :mod:`thresy.sports`), so every package can register without
importing pandas, and ``coach analysis catalog`` runs without it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, TypeVar

from thresy.sports import SPORTS

GROUPS: tuple[str, ...] = ("session", "recovery", "load", "fitness", "sport", "helpers")
"""Catalog groups, in the order they are listed. Each analysis group has its own command module
(``thresy.analysis.commands.<group>``) and docs file (``docs/analysis/<group>.md``)."""

GROUP_HELP: dict[str, str] = {
    "session": "one session in detail: splits, laps, reps, drift, the sensor check",
    "recovery": "sleep, HRV, resting heart rate, readiness",
    "load": "volume and training load over days and weeks",
    "fitness": "markers over months: segments, courses, bests, efficiency",
    "sport": "what only one sport has: swim lengths, ride power, ...",
    "helpers": "finding activities, the schema, raw SQL, the plan, the chat log, thresholds",
}

ALL = "all"
"""``sports`` value of an entry that is meant for every family (or for none, like sleep)."""

_COMMAND_WORD = re.compile(r"^[a-z][a-z0-9-]*$")
_OPTION = re.compile(r"--[a-z][a-z0-9-]*")
_DOC = re.compile(r"^docs/[A-Za-z0-9_./-]+\.md#[a-z0-9-]+$")
_SPLIT = re.compile(r"[\s_/-]+")


@dataclass(frozen=True)
class Entry:
    """One catalog entry. Build it with :func:`register` or :func:`evaluation`."""

    name: str
    """The command line with its main options, e.g. ``coach analysis activity [ACTIVITY]``."""
    question: str
    """The question it answers, one sentence ending in a question mark."""
    group: str
    """One of :data:`GROUPS`."""
    sports: tuple[str, ...]
    """Families from :data:`thresy.sports.SPORTS`, or ``("all",)``."""
    outputs: tuple[str, ...]
    """The main keys of its ``--json`` output."""
    doc: str
    """Where its numbers are defined: ``docs/<file>.md#<anchor>``."""

    @property
    def path(self) -> tuple[str, ...]:
        """The command words after ``coach``: ``("analysis", "activity")``."""
        words = []
        for word in self.name.split()[1:]:
            if not _COMMAND_WORD.match(word):
                break
            words.append(word)
        return tuple(words)

    @property
    def command(self) -> str:
        """The command without arguments and options: ``coach analysis activity``."""
        return " ".join(("coach", *self.path))

    @property
    def options(self) -> tuple[str, ...]:
        """The long options named in :attr:`name`, e.g. ``("--plot",)``."""
        return tuple(dict.fromkeys(_OPTION.findall(self.name)))

    def for_sport(self, sport: str) -> bool:
        """Whether the entry is meant for ``sport`` (``all`` keeps only entries for every
        family)."""
        return ALL in self.sports or sport in self.sports

    def matches(self, words: Iterable[str]) -> bool:
        """Whether every word occurs in the name, question or outputs (see :func:`search_words`).

        Case does not matter, and ``_``, ``-`` and ``/`` count as spaces on both sides. A word
        ending in ``s`` also matches without it, so ``zones`` finds ``zone``."""
        haystack = " ".join(_SPLIT.split(" ".join((self.name, self.question, *self.outputs))))
        haystack = f" {haystack.lower()} "
        for word in words:
            if word in haystack:
                continue
            if len(word) > 3 and word.endswith("s") and word[:-1] in haystack:
                continue
            return False
        return True

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "command": self.command,
            "question": self.question,
            "group": self.group,
            "sports": list(self.sports),
            "outputs": list(self.outputs),
            "doc": self.doc,
        }


ENTRY_KEYS: tuple[str, ...] = ("name", "command", "question", "group", "sports", "outputs", "doc")
"""The keys of :meth:`Entry.as_dict`, in order (the JSON shape of the catalog)."""

_REGISTRY: dict[str, Entry] = {}


def _sports(value: str | Iterable[str]) -> tuple[str, ...]:
    items = (value,) if isinstance(value, str) else tuple(value)
    if not items:
        raise ValueError("sports is empty: give families or 'all'")
    if ALL in items:
        if len(items) > 1:
            raise ValueError("sports: 'all' stands alone")
        return (ALL,)
    unknown = [s for s in items if s not in SPORTS]
    if unknown:
        raise ValueError(f"unknown sport families {unknown}; use {', '.join(SPORTS)} or 'all'")
    return tuple(dict.fromkeys(items))


def make_entry(
    name: str,
    *,
    question: str,
    group: str,
    outputs: Iterable[str],
    doc: str,
    sports: str | Iterable[str] = ALL,
) -> Entry:
    """Check the arguments and build an :class:`Entry` (without registering it)."""
    name = " ".join(name.split())
    question = " ".join(question.split())
    entry = Entry(
        name=name,
        question=question,
        group=group,
        sports=_sports(sports),
        outputs=tuple(outputs),
        doc=doc,
    )
    if not name.startswith("coach ") or not entry.path:
        raise ValueError(f"catalog name must start with 'coach <command>': {name!r}")
    if not question.endswith("?"):
        raise ValueError(f"catalog question must be one question ending in '?': {question!r}")
    if group not in GROUPS:
        raise ValueError(f"unknown catalog group {group!r}; use one of {', '.join(GROUPS)}")
    if not entry.outputs or not all(isinstance(k, str) and k for k in entry.outputs):
        raise ValueError(f"catalog outputs of {name!r} must name its main JSON keys")
    if not _DOC.match(doc):
        raise ValueError(f"catalog doc must look like docs/<file>.md#<anchor>: {doc!r}")
    return entry


def register(
    name: str,
    *,
    question: str,
    group: str,
    outputs: Iterable[str],
    doc: str,
    sports: str | Iterable[str] = ALL,
) -> Entry:
    """Add an entry. Registering the same entry again (a module imported twice) is a no-op; a
    different entry under a name already taken raises ``ValueError``."""
    entry = make_entry(
        name, question=question, group=group, outputs=outputs, doc=doc, sports=sports
    )
    known = _REGISTRY.get(entry.name)
    if known is not None and known != entry:
        raise ValueError(f"catalog entry {entry.name!r} is registered twice, differently")
    _REGISTRY[entry.name] = entry
    return entry


F = TypeVar("F", bound=Callable[..., Any])


def evaluation(
    name: str,
    *,
    question: str,
    group: str,
    outputs: Iterable[str],
    doc: str,
    sports: str | Iterable[str] = ALL,
) -> Callable[[F], F]:
    """Decorator form of :func:`register`; returns the command function unchanged, so it
    stacks with ``@app.command()`` in either order."""
    register(name, question=question, group=group, outputs=outputs, doc=doc, sports=sports)

    def decorate(function: F) -> F:
        return function

    return decorate


def search_words(text: str | None) -> list[str]:
    """``--search`` text as the words :meth:`Entry.matches` looks for (lower case, ``_``, ``-``
    and ``/`` split like spaces)."""
    if not text:
        return []
    return [w for w in _SPLIT.split(text.lower()) if w]


def entries(
    *, group: str | None = None, sport: str | None = None, search: str | None = None
) -> list[Entry]:
    """Registered entries, filtered, in :data:`GROUPS` order and by name within a group.

    ``sport`` keeps entries for that family or for all (``all`` keeps those for every family);
    ``search`` keeps entries in which every word occurs."""
    if group is not None and group not in GROUPS:
        raise ValueError(f"unknown group {group!r}; use one of {', '.join(GROUPS)}")
    if sport is not None and sport != ALL and sport not in SPORTS:
        raise ValueError(f"unknown sport {sport!r}; use one of {', '.join(SPORTS)} or all")
    words = search_words(search)
    found = [
        e
        for e in _REGISTRY.values()
        if (group is None or e.group == group)
        and (sport is None or e.for_sport(sport))
        and e.matches(words)
    ]
    return sorted(found, key=lambda e: (GROUPS.index(e.group), e.name))


def load() -> None:
    """Import every module that registers entries: the plugins of ``coach``."""
    from thresy.cli import get_app

    get_app()


def text(found: list[Entry]) -> str:
    """One line per entry: the command line, then the question."""
    return "\n".join(f"{e.name}  — {e.question}" for e in found)


__all__ = [
    "ALL",
    "ENTRY_KEYS",
    "GROUPS",
    "GROUP_HELP",
    "Entry",
    "entries",
    "evaluation",
    "load",
    "make_entry",
    "register",
    "search_words",
    "text",
]

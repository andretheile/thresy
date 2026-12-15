"""``coach hangboard boards | board KEY | grips KEY --grade G``: hangboards, their grips and
the grips' approximate grades (read-only, no database). The athlete's side (``my-board``,
``test``, ``log``, ``plan``, ``list``, ``delete``) is in :mod:`thresy.hangboard.athlete_cli`,
registered on the same app at the end of this module.

The library is in :mod:`thresy.hangboard`; docs/hangboard.md defines every number. The help
texts are written for the agent, which learns the commands from ``--help``.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from thresy.cli import JsonOption, emit, fail


def _help(*paragraphs: str) -> str:
    """One line per paragraph, so the terminal wraps it cleanly. No square brackets: the help
    renderer would read them as markup."""
    return "\n\n".join(" ".join(p.split()) for p in paragraphs)


app = typer.Typer(
    help=_help(
        """Hangboards for finger-strength training: the grips of a board, each with a load
        factor and an approximate climbing grade, and the grips around a grade (boards, board,
        grips: read-only). The athlete's side: their boards (my-board), finger-strength tests
        (test), logged hangs (log, list, delete) and a plan with loads from the last test
        (plan); coach analysis finger-strength shows the progress.""",
        """A grip is a hold (or a pair of holds, one per hand) x fingers (4F, 3F, 2F-IM index
        and middle, 2F-MR middle and ring, mono) x grip type (open, half crimp; full crimp is
        listed as unsafe). Monos and full crimp are never prescribed; no maximal hangs for
        climbers under 16.""",
        "Definitions, sources and assumptions: docs/hangboard.md.",
    ),
    no_args_is_help=True,
)

ScaleOption = Annotated[
    str,
    typer.Option(
        "--scale",
        help="Grade scale: font, v, french, uiaa or yds.",
        show_default=True,
    ),
]
KeyArg = Annotated[
    str,
    typer.Argument(
        metavar="KEY",
        help="The board, e.g. beastmaker-2000 (coach hangboard boards lists them).",
        show_default=False,
    ),
]

FINGERS_TEXT = {"4F": "4F", "3F": "3F", "2F-IM": "2F-IM", "2F-MR": "2F-MR", "mono": "mono"}
FLAG_TEXT = {
    "not-prescribed": "not prescribed",
    "unsafe": "unsafe",
    "one-arm": "one arm",
    "uneven": "uneven",
    "open-question": "open question",
    "extrapolated": "beyond data",
}
GRIP_JSON = (
    "{key, name, label, holds, hands, use, fingers, grip, depth_mm, angle_deg, load_factor,"
    " factors: {hold, fingers, grip, hands}, required_s20_pct, grade: {ircra, label, band,"
    " s20_pct}, prescribed, flags}"
)


def _board(key: str, json_out: bool) -> Any:
    from thresy.hangboard import catalogue

    try:
        return catalogue.board(key)
    except KeyError as exc:
        raise fail(exc.args[0], as_json=json_out, code=2) from exc
    except catalogue.BoardError as exc:
        raise fail(str(exc), as_json=json_out) from exc


def _scale(scale: str, json_out: bool) -> str:
    from thresy.hangboard import grades

    try:
        return grades.check_scale(scale)
    except grades.GradeError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc


def _num(value: float | None, unit: str = "") -> str:
    if value is None:
        return "-"
    return f"{value:g}{unit}"


def _size(grip: Any) -> str:
    depths = [h.depth_mm for h in grip.holds]
    angles = [h.angle_deg for h in grip.holds]
    parts = []
    if any(d is not None for d in depths):
        unique = list(dict.fromkeys(_num(d) for d in depths))
        parts.append("/".join(unique) + " mm")
    if any(a for a in angles):
        parts.append(_num(angles[0], "°"))
    return " ".join(parts) or "-"


def _rows(board: Any, scale: str) -> list[dict[str, Any]]:
    """Every grip of ``board`` as a JSON object, easiest first."""
    from thresy.hangboard import catalogue, grades, model

    rows = []
    for order, grip in enumerate(catalogue.grips(board)):
        load = model.load(grip)
        estimate = grades.grip_grade(load.factor)
        rows.append(
            {
                "key": grip.key,
                "name": grip.name,
                "label": grip.label,
                "holds": [h.id for h in grip.holds],
                "hands": grip.hands,
                "use": grip.use,
                "fingers": grip.fingers,
                "grip": grip.grip,
                "depth_mm": [h.depth_mm for h in grip.holds],
                "angle_deg": [h.angle_deg for h in grip.holds],
                "load_factor": round(load.factor, 3),
                "factors": {
                    "hold": round(load.hold, 3),
                    "fingers": load.fingers,
                    "grip": load.grip,
                    "hands": load.hands,
                },
                "required_s20_pct": round(grades.required_s20(load.factor), 1),
                "grade": estimate.as_dict(scale),
                "prescribed": grip.prescribed,
                "flags": [*grip.flags, *load.flags],
                "_size": _size(grip),
                "_factor": load.factor,
                "_order": order,
            }
        )
    # easiest first; equal factors in the board's order (open, half crimp, full crimp)
    rows.sort(key=lambda r: (-round(r["_factor"], 9), r["_order"]))
    return rows


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def _table(rows: list[dict[str, Any]], *, intensity: bool = False) -> str:
    from thresy.analysis.fmt import table

    cells = []
    for r in rows:
        cells.append(
            {
                "grip": r["label"],
                "size": r["_size"],
                "fingers": FINGERS_TEXT[r["fingers"]],
                "type": r["grip"].replace("-", " "),
                "hands": r["use"],
                "factor": f"{r['load_factor']:.2f}",
                "grade": r["grade"]["label"],
                "load": f"{r['intensity_pct']:.0f}%" if intensity else "",
                "flags": ", ".join(FLAG_TEXT[f] for f in r["flags"]),
            }
        )
    columns = [
        ("grip", "grip"),
        ("size", "size"),
        ("fingers", "fingers"),
        ("type", "grip type"),
        ("hands", "hands"),
        ("factor", "factor"),
        ("grade", "grade"),
    ]
    if intensity:
        columns.append(("load", "load"))
    columns.append(("flags", "flags"))
    return table(cells, columns)


def _fit(scale: str) -> dict[str, Any]:
    from thresy.hangboard import grades, model

    fitted = grades.line()
    return {
        "intercept": round(fitted.intercept, 2),
        "slope": round(fitted.slope, 3),
        "residual_sd_pct": round(fitted.residual_sd, 1),
        "anchors": fitted.n,
        "ircra_low": fitted.low,
        "ircra_high": fitted.high,
        "low_label": grades.label(fitted.low, scale),
        "high_label": grades.label(fitted.high, scale),
        "margin": round(model.MARGIN, 3),
    }


def _board_info(board: Any) -> dict[str, Any]:
    from thresy.hangboard import catalogue

    return {
        "key": board.key,
        "name": board.name,
        "maker": board.maker,
        "size_mm": list(board.size_mm),
        "holds": len(board.holds),
        "grips": len(catalogue.grips(board)),
        "level": board.level,
        "level_grade": board.level_grade,
        "level_scale": board.level_scale,
    }


def _size_text(size: list[float]) -> str:
    return " x ".join(f"{v:g}" for v in size) + " mm"


def _notes(scale: str) -> list[str]:
    from thresy.hangboard import grades

    fit = _fit(scale)
    name = grades.SCALE_NAMES[scale]
    return [
        "factor: the share of the athlete's S20 they can hang on the grip; S20 is the two-arm"
        " maximum on a 20 mm edge, four fingers, half crimp, 10 s (1.00 = that reference).",
        "grade: approximate, about +-3 grades. The grade at which a typical climber hangs the"
        " grip at body weight for 10 s with about 3 s in reserve."
        f" < {fit['low_label']}: easier than the lowest grade the data cover"
        f" ({name} {fit['low_label']}); > {fit['high_label']}: harder than the highest.",
        "Monos and full crimp are listed, never prescribed. No maximal hangs under 16.",
    ]


@app.command(
    "boards",
    help=_help(
        "The boards thresy knows: size, holds, grips and the level each suits.",
        """--json: a list of {key, name, maker, size_mm (width, height, depth), holds, grips,
        level, level_grade, level_scale}.""",
    ),
)
def boards_command(json_out: JsonOption = False) -> None:
    from thresy.analysis.fmt import table
    from thresy.hangboard import catalogue

    try:
        found = catalogue.boards()
    except catalogue.BoardError as exc:
        raise fail(str(exc), as_json=json_out) from exc
    data = [_board_info(b) for b in found]
    rows = [
        {
            "key": d["key"],
            "name": d["name"],
            "size": _size_text(d["size_mm"]),
            "holds": d["holds"],
            "grips": d["grips"],
            "level": d["level"],
        }
        for d in data
    ]
    columns = [
        ("key", "key"),
        ("name", "board"),
        ("size", "size"),
        ("holds", "holds"),
        ("grips", "grips"),
        ("level", "level"),
    ]
    emit(data, as_json=json_out, text=table(rows, columns))


@app.command(
    "board",
    help=_help(
        """Every grip of a board, easiest first: hold, depth or angle, fingers, grip type,
        hands (pair: one hand on each of two mirrored holds; both: both hands on one wide hold;
        one: a one-arm hang), load factor, approximate grade and flags. Example: coach
        hangboard board beastmaker-2000 --scale french.""",
        """The load factor is the share of the athlete's S20 (two-arm maximum on a 20 mm edge,
        four fingers, half crimp, 10 s) they can hang on the grip. The grade is the grade at
        which a typical climber hangs the grip at body weight for 10 s with about 3 s in
        reserve: approximate, about +-3 grades, from published group means. < LOWEST and
        > TOP mark grips outside the grades the data cover: easier than the lowest grade
        they can place, or harder than the highest.""",
        """Flags: not prescribed (monos, full crimp), unsafe (full crimp), one arm, uneven (a
        pair of holds of different depth, graded by the harder), open question (the board
        file is unsure about the hold; ask the athlete), beyond data (a slope steeper than
        measured).""",
        f"""--json: {{board: {{key, name, maker, size_mm, holds, grips, level, level_grade,
        level_scale}}, scale, fit: {{intercept, slope, residual_sd_pct, anchors, ircra_low,
        ircra_high, low_label, high_label, margin}}, grips: [{GRIP_JSON}], open_questions:
        [{{id, holds, text}}], tests: [{{id, holds, hands, style, use}}]}}.""",
    ),
)
def board_command(
    key: KeyArg,
    scale: ScaleOption = "font",
    json_out: JsonOption = False,
) -> None:
    from thresy.hangboard import grades

    board = _board(key, json_out)
    scale = _scale(scale, json_out)
    rows = _rows(board, scale)
    info = _board_info(board)
    data = {
        "board": info,
        "scale": scale,
        "fit": _fit(scale),
        "grips": [_public(r) for r in rows],
        "open_questions": [
            {"id": q.id, "holds": list(q.holds), "text": q.text} for q in board.open_questions
        ],
        "tests": [
            {"id": t.id, "holds": list(t.holds), "hands": t.hands, "style": t.style, "use": t.use}
            for t in board.tests
        ],
    }
    lines = [
        f"{board.name} ({board.maker}): {_size_text(info['size_mm'])}, {info['holds']} holds,"
        f" {info['grips']} grips. Grades in {grades.SCALE_NAMES[scale]}, easiest grip first.",
        f"Level: {board.level}.",
        "",
        _table(rows),
        "",
        *_notes(scale),
    ]
    if board.open_questions:
        lines += ["", "Open questions:"]
        lines += [f"- {q.id}: {q.text}" for q in board.open_questions]
    if board.tests:
        lines += ["", "Strength tests on this board:"]
        lines += [f"- {t.id}: {t.use}" for t in board.tests]
    emit(data, as_json=json_out, text="\n".join(lines))


@app.command(
    "grips",
    help=_help(
        """The grips of a board around a climbing grade: the seed for combining grips into a
        session at the athlete's level. Example: coach hangboard grips beastmaker-2000
        --grade 6C --scale font.""",
        """--grade reads 7a (French), 6C+ (Font), V5, VIII+ (UIAA) or 5.12a (YDS); case tells
        Font from French. --scale names the scale (then the case does not matter) and the
        scale of the output; without it the grade's own scale is used. --spread N keeps grips
        whose grade lies within N IRCRA steps (about one grade each) of G.""",
        """load: body weight on the grip as % of what a typical climber at G can hang on it
        for 10 s, so 100% is a maximal 10 s hang at body weight, and above 100% needs
        assistance. Grips not prescribed (monos, full crimp) are left out. Grades are
        approximate, about +-3 grades: they describe a typical climber, not the
        athlete.""",
        f"""--json: {{board, scale, grade: {{input, ircra, label, s20_pct, within_data}},
        spread, grips: [{GRIP_JSON} plus intensity_pct], easier, harder, not_prescribed}}.""",
    ),
)
def grips_command(
    key: KeyArg,
    grade: Annotated[
        str,
        typer.Option("--grade", help="The climbing grade, e.g. 6C, 7a, V5.", show_default=False),
    ],
    scale: Annotated[
        str | None,
        typer.Option(
            "--scale",
            help="font, v, french, uiaa or yds. Default: the scale of --grade.",
            show_default=False,
        ),
    ] = None,
    spread: Annotated[
        float,
        typer.Option("--spread", min=0.5, max=10, help="IRCRA steps either side of the grade."),
    ] = 2.0,
    json_out: JsonOption = False,
) -> None:
    from thresy.hangboard import grades

    board = _board(key, json_out)
    try:
        target = grades.parse(grade, scale)
    except grades.GradeError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    shown = target.scale
    fitted = grades.line()
    typical = grades.s20_for_grade(target.ircra)
    within = fitted.low <= target.ircra <= fitted.high
    rows, easier, harder, not_prescribed = [], 0, 0, 0
    for r in _rows(board, shown):
        if "not-prescribed" in r["flags"]:
            not_prescribed += 1
            continue
        ircra = r["grade"]["ircra"]
        if ircra < target.ircra - spread:
            easier += 1
        elif ircra > target.ircra + spread:
            harder += 1
        else:
            r["intensity_pct"] = round(100.0 * 100.0 / (r["_factor"] * typical), 1)
            rows.append(r)
    rows.sort(key=lambda r: (r["grade"]["ircra"], r["_order"]))
    name = grades.SCALE_NAMES[shown]
    data = {
        "board": board.key,
        "scale": shown,
        "grade": {
            "input": grade,
            "ircra": target.ircra,
            "label": target.label,
            "s20_pct": round(typical, 1),
            "within_data": within,
        },
        "spread": spread,
        "grips": [_public(r) for r in rows],
        "easier": easier,
        "harder": harder,
        "not_prescribed": not_prescribed,
    }
    lines = [
        f"{board.name}: grips around {name} {target.label} (IRCRA {target.ircra:g}, +-{spread:g})."
        f" A typical {target.label} climber's S20 is about {typical:.0f}% of body weight.",
    ]
    if not within:
        lines.append(
            f"Note: {target.label} lies outside the grades the data cover"
            f" ({name} {grades.label(fitted.low, shown)} to {grades.label(fitted.high, shown)}):"
            " the numbers are extrapolated."
        )
    lines += ["", _table(rows, intensity=True) if rows else "(no grip in this range)", ""]
    lines.append(
        f"{easier} easier grips (use them with added weight), {harder} harder ones (with"
        f" assistance); {not_prescribed} not prescribed (monos, full crimp) left out."
    )
    lines.append(
        f"load: body weight on the grip as % of a typical {target.label} climber's 10 s maximum"
        " on it. grade: approximate, about +-3 grades."
    )
    emit(data, as_json=json_out, text="\n".join(lines))


# The athlete's side registers its commands on ``app``.
from thresy.hangboard import athlete_cli as _athlete_cli  # noqa: E402, F401

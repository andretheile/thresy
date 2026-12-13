"""``coach analysis`` commands of the recovery group: sleep, HRV and resting heart rate.

``night`` (one night in detail) and ``wellness`` (the trend over N days). Definitions:
docs/analysis/recovery.md.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from thresy import catalog
from thresy.analysis.commands import common as c
from thresy.analysis.commands.common import PlotOption
from thresy.cli import JsonOption

app = typer.Typer()


def _band(day: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    return f"{fmt.num(day['hrv_balanced_low'])}-{fmt.num(day['hrv_balanced_high'])}"


# night, wellness -----------------------------------------------------------------------------

RHR_PROVISIONAL = " (provisional: Garmin recomputes it during the day, it can still change)"


@catalog.evaluation(
    "coach analysis night [--date WAKE_DATE] [--plot]",
    question=(
        "How was last night (or the night to a given wake date): sleep stages, awake periods,"
        " HRV while asleep and in the first 3 h, resting heart rate?"
    ),
    group="recovery",
    sports="all",
    outputs=("sleep", "hrv", "garmin_hrv", "resting_hr", "resting_hr_provisional", "awake_periods"),
    doc="docs/analysis/recovery.md#night",
)
@app.command()
def night(
    wake_date: Annotated[
        str | None,
        typer.Option("--date", help="Wake date YYYY-MM-DD: the night that ended that morning."),
    ] = None,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """One night's sleep stages, awake periods and HRV readings (default: last night).

    The night is keyed by wake date: --date 2030-01-02 is the night that ended that morning.
    HRV: average overall, while asleep (awake periods excluded), over the first 3 h of sleep,
    minimum and maximum with times, and per stage. The resting heart rate is the wake date's;
    today's is provisional (Garmin recomputes it during the day) until the sync has read the
    day's stats again after the day ended.
    """
    from thresy.analysis import fmt
    from thresy.analysis import night as nt

    settings = c.settings()
    day = c.parse_date(wake_date) or c.today()
    with c.session(json_out) as conn:
        result = nt.night(conn, day, settings.zone)
    path = None
    if plot and result.get("readings"):
        from thresy.analysis import plots

        path = plots.plot_night(
            f"{day.isoformat()}", result, lang=settings.language, name=f"night-{day.isoformat()}"
        )
        result["plot"] = str(path)

    def text() -> str:
        r = result
        if "hrv" not in r:
            latest = r.get("latest_synced")
            hint = f"; latest synced night: {latest} (use --date {latest})" if latest else ""
            return f"night with wake date {day}: not synced yet{hint}"
        s, h, g = r["sleep"], r["hrv"], r["garmin_hrv"]
        lines = [
            f"night with wake date {day}: {fmt.clock(s['start_local'])}-{fmt.clock(s['end_local'])}"
            f" · sleep {fmt.duration(s['sleep_s'])} · score {fmt.num(s['score'])} · deep "
            f"{fmt.duration(s['deep_s'])}, light {fmt.duration(s['light_s'])}, REM "
            f"{fmt.duration(s['rem_s'])}, awake {fmt.duration(s['awake_s'])}",
            f"Garmin HRV {fmt.num(g['night_avg'])} ms ({g['status'] or '-'}, 7-day "
            f"{fmt.num(g['weekly_avg'])}, balanced {fmt.num(g['balanced_low'])}-"
            f"{fmt.num(g['balanced_high'])}) · resting HR {fmt.num(r['resting_hr'])}"
            + (RHR_PROVISIONAL if r.get("resting_hr_provisional") else ""),
            f"HRV readings: {h['n']} · avg all {fmt.num(h['avg_all'], 1)} · asleep (without "
            f"{h['n_awake']} awake) {fmt.num(h['avg_asleep'], 1)} · first 3 h "
            f"{fmt.num(h['avg_first_3h'], 1)} ({h['n_first_3h']} readings)",
        ]
        if h["min"]:
            lines.append(
                f"min {h['min']['value_ms']:.0f} at {fmt.clock(h['min']['local'])} · max "
                f"{h['max']['value_ms']:.0f} at {fmt.clock(h['max']['local'])} · per stage: "
                + ", ".join(f"{k} {fmt.num(v, 1)}" for k, v in h["per_stage"].items())
            )
        if r["awake_periods"]:
            lines.append(
                "awake: "
                + ", ".join(
                    f"{fmt.clock(a['start_local'])}-{fmt.clock(a['end_local'])} "
                    f"({fmt.duration(a['duration_s'])})"
                    for a in r["awake_periods"]
                )
            )
        else:
            lines.append("awake: none recorded")
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


@catalog.evaluation(
    "coach analysis wellness [--days N] [--end WAKE_DATE] [--plot]",
    question=(
        "How have HRV against its balanced range, resting heart rate and sleep developed over the"
        " last days and weeks?"
    ),
    group="recovery",
    sports="all",
    outputs=("daily", "summary", "nights_below_range", "last7", "prev7"),
    doc="docs/analysis/recovery.md#wellness",
)
@app.command()
def wellness(
    days: Annotated[int, typer.Option(help="Number of days (wake dates).")] = 28,
    end: Annotated[str | None, typer.Option(help="Last wake date (default: today).")] = None,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """HRV against its balanced range, resting HR, sleep duration and score over N days.

    Also compares the last 7 days with the 7 before and counts nights below the range. A
    resting HR marked * is provisional: Garmin recomputes it during the day, so today's (and a
    recent day's until the sync has read its stats again after the day ended) can still change.
    """
    from thresy.analysis import fmt
    from thresy.analysis import wellness as wl

    last = c.parse_date(end) or c.today()
    with c.session(json_out) as conn:
        result = wl.trend(conn, last, days, zone=c.settings().zone)
    path = None
    if plot:
        from thresy.analysis import plots

        path = plots.plot_wellness(
            f"{result['from']} – {result['to']}",
            result["daily"],
            lang=c.settings().language,
            name=f"wellness-{last.isoformat()}",
        )
        result["plot"] = str(path)

    def text() -> str:
        s = result["summary"]

        def blk(b: dict[str, Any]) -> str:
            return (
                f"HRV {fmt.num(b['hrv'], 1)}, resting HR {fmt.num(b['resting_hr'], 1)}, sleep "
                f"{fmt.duration(b['sleep_s'])}, score {fmt.num(b['sleep_score'])} "
                f"({b['nights']} nights)"
            )

        lines = [
            f"wake dates {result['from']} to {result['to']}",
            f"last 7 days: {blk(s['last7'])}",
            f"7 days before: {blk(s['prev7'])}",
            f"nights below balanced range: {s['nights_below_range']}, above: "
            f"{s['nights_above_range']}, without sleep data: {s['days_without_sleep']}",
            fmt.table(
                [
                    {
                        "date": d["wake_date"].isoformat(),
                        "hrv": fmt.num(d["hrv_night_avg"]),
                        "week": fmt.num(d["hrv_weekly_avg"]),
                        "range": _band(d) if d["hrv_balanced_low"] is not None else "-",
                        "flag": "below"
                        if d["below_range"]
                        else ("above" if d["above_range"] else ""),
                        "status": d["hrv_status"] or "-",
                        "rhr": fmt.num(d["resting_hr"])
                        + ("*" if d["resting_hr_provisional"] else ""),
                        "sleep": fmt.duration(d["sleep_s"]),
                        "score": fmt.num(d["sleep_score"]),
                        "steps": fmt.num(d["steps"]),
                    }
                    for d in result["daily"]
                ],
                [
                    ("date", "wake date"),
                    ("hrv", "HRV"),
                    ("week", "7d"),
                    ("range", "balanced"),
                    ("flag", ""),
                    ("status", "status"),
                    ("rhr", "RHR"),
                    ("sleep", "sleep"),
                    ("score", "score"),
                    ("steps", "steps"),
                ],
            ),
        ]
        if s["provisional_resting_hr"]:
            dates = ", ".join(d.isoformat() for d in s["provisional_resting_hr"])
            lines.append(
                f"* resting HR provisional ({dates}): Garmin recomputes it during the day, so it"
                " can still change"
            )
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)

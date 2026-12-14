"""The picture of ``coach analysis load --plot``: daily load with its acute and chronic EWMA,
and both acute:chronic ratios, over the last :data:`thresy.analysis.load_rolling.PLOT_DAYS`
days. In the style of :mod:`thresy.analysis.plots`; labels in ``COACH_LANGUAGE``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from thresy.analysis import plots

LABELS: dict[str, dict[str, str]] = {
    "en": {
        "title": "Training load up to {date} ({sport})",
        "load": "Load per day",
        "daily": "Daily load",
        "acute": "Acute (EWMA 7 d)",
        "chronic": "Chronic (EWMA 28 d)",
        "ratio": "Acute:chronic",
        "ratio_rolling": "Rolling 7:28",
        "ratio_ewma": "EWMA 7:28",
        "date": "Date",
        "all": "every sport",
    },
    "de": {
        "title": "Trainingslast bis {date} ({sport})",
        "load": "Last pro Tag",
        "daily": "Tageslast",
        "acute": "Akut (EWMA 7 T)",
        "chronic": "Chronisch (EWMA 28 T)",
        "ratio": "Akut:chronisch",
        "ratio_rolling": "Gleitend 7:28",
        "ratio_ewma": "EWMA 7:28",
        "date": "Datum",
        "all": "alle Sportarten",
    },
}


def plot_load(
    result: dict[str, Any], *, lang: str | None, out_dir: Path | None = None
) -> Path | None:
    """Two panels sharing the date axis; None when there is no series to draw."""
    series = result.get("_series")
    if not series or not series["dates"]:
        return None
    lab = LABELS.get((lang or "en").lower()[:2], LABELS["en"])
    plt = plots.pyplot()
    fig, (ax_l, ax_r) = plt.subplots(
        2, 1, figsize=(11, 7), sharex=True, gridspec_kw={"height_ratios": [2, 1]}
    )
    dates = series["dates"]
    ax_l.bar(
        dates, series["load"], color=plots.BAND, edgecolor=plots.AXIS, width=0.8, label=lab["daily"]
    )
    ax_l.plot(dates, series["acute"], color=plots.SERIES[0], label=lab["acute"])
    ax_l.plot(dates, series["chronic"], color=plots.SERIES[1], label=lab["chronic"])
    ax_l.set_ylabel(lab["load"])
    plots.legend(ax_l)

    def values(key: str) -> list[float]:
        return [v if v is not None else float("nan") for v in series[key]]

    ax_r.plot(dates, values("ratio_rolling"), color=plots.SERIES[2], label=lab["ratio_rolling"])
    ax_r.plot(dates, values("ratio_ewma"), color=plots.SERIES[0], label=lab["ratio_ewma"])
    ax_r.axhline(1.0, color=plots.MUTED, linewidth=0.8)
    ax_r.set_ylabel(lab["ratio"])
    ax_r.set_xlabel(lab["date"])
    plots.legend(ax_r)
    fig.autofmt_xdate()
    sport = lab["all"] if result["sport"] == "all" else ", ".join(result["sport"])
    plots.suptitle(fig, lab["title"].format(date=result["date"], sport=sport))
    fig.tight_layout()
    suffix = "" if result["sport"] == "all" else "-" + "-".join(result["sport"])
    return plots.save(fig, f"load-{result['date'].isoformat()}{suffix}", out_dir)

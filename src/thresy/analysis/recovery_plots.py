"""PNG figures of the recovery evaluations (``hrv --plot``, ``rhr --plot``), in the style of
:mod:`thresy.analysis.plots` and with its helpers; labels in ``COACH_LANGUAGE`` (en, de)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis import plots

LABELS: dict[str, dict[str, str]] = {
    "en": {
        "rolling7": "7-night mean",
        "normal": "Own normal range (7-night mean)",
        "rhr_day": "Resting HR",
        "rhr_base": "60-day mean ± 1 SD",
        "provisional": "provisional",
    },
    "de": {
        "rolling7": "7-Nächte-Mittel",
        "normal": "Eigener Normalbereich (7-Nächte-Mittel)",
        "rhr_day": "Ruhepuls",
        "rhr_base": "60-Tage-Mittel ± 1 SD",
        "provisional": "vorläufig",
    },
}


def _labels(lang: str) -> dict[str, str]:
    return {**plots.labels(lang), **LABELS.get((lang or "en").lower()[:2], LABELS["en"])}


def _col(rows: Sequence[dict[str, Any]], key: str) -> np.ndarray:
    return np.array([r[key] if r.get(key) is not None else np.nan for r in rows], dtype=float)


def plot_hrv(
    title: str,
    nights: Sequence[dict[str, Any]],
    *,
    lang: str,
    name: str,
    out_dir: Path | None = None,
) -> Path:
    """Nightly HRV, its 7-night mean, Garmin's balanced range and the own normal range."""
    plt = plots.pyplot()
    lab = _labels(lang)
    fig, ax = plt.subplots(figsize=(11, 5))
    dates = [pd.Timestamp(n["wake_date"]) for n in nights]
    low, high = _col(nights, "balanced_low"), _col(nights, "balanced_high")
    if np.isfinite(low).any():
        ax.fill_between(
            dates, low, high, color=plots.BAND, step="mid", label=lab["balanced"], linewidth=0
        )
    nlow, nhigh = _col(nights, "normal_low_ms"), _col(nights, "normal_high_ms")
    if np.isfinite(nlow).any():
        ax.plot(dates, nlow, color=plots.MUTED, linewidth=1, linestyle="--", label=lab["normal"])
        ax.plot(dates, nhigh, color=plots.MUTED, linewidth=1, linestyle="--")
    ax.plot(
        dates,
        _col(nights, "hrv_ms"),
        "o-",
        color=plots.SERIES[0],
        label=lab["hrv_night"],
        markersize=5,
    )
    ax.plot(dates, _col(nights, "rolling7_ms"), color=plots.SERIES[1], label=lab["rolling7"])
    ax.set_ylabel(lab["hrv"])
    ax.set_xlabel(lab["wake_date"])
    plots.legend(ax)
    fig.autofmt_xdate()
    plots.suptitle(fig, title)
    fig.tight_layout()
    return plots.save(fig, name, out_dir)


def plot_rhr(
    title: str, days: Sequence[dict[str, Any]], *, lang: str, name: str, out_dir: Path | None = None
) -> Path:
    """Daily resting heart rate against its 60-day mean ± 1 SD; provisional values hollow."""
    plt = plots.pyplot()
    lab = _labels(lang)
    fig, ax = plt.subplots(figsize=(11, 4.5))
    dates = [pd.Timestamp(d["wake_date"]) for d in days]
    mean, sd = _col(days, "baseline_60_bpm"), _col(days, "sd_60_bpm")
    if np.isfinite(mean).any():
        ax.fill_between(
            dates, mean - sd, mean + sd, color=plots.BAND, step="mid", label=lab["rhr_base"],
            linewidth=0,
        )  # fmt: skip
    values = _col(days, "resting_hr")
    pending = np.array([bool(d.get("provisional")) for d in days])
    final = np.where(pending, np.nan, values)
    ax.plot(dates, final, "o-", color=plots.SERIES[0], label=lab["rhr_day"], markersize=5)
    if pending.any():
        ax.plot(
            [x for x, p in zip(dates, pending, strict=True) if p],
            values[pending],
            "o",
            markerfacecolor="none",
            color=plots.SERIES[0],
            label=lab["provisional"],
            markersize=7,
        )
    ax.set_ylabel(lab["rhr"])
    ax.set_xlabel(lab["wake_date"])
    plots.legend(ax)
    fig.autofmt_xdate()
    plots.suptitle(fig, title)
    fig.tight_layout()
    return plots.save(fig, name, out_dir)

"""PNG figures of the session evaluations, in the style of :mod:`thresy.analysis.plots` (one
y-scale per panel, the fixed series colours, a legend for two or more series), with their own
labels in ``COACH_LANGUAGE`` (en, de)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis import plots

LABELS: dict[str, dict[str, str]] = {
    "en": {
        "drift_title": "Heart rate and breathing within the blocks (30 s mean)",
        "minutes": "Timer time since the block start [min]",
        "hr": "Heart rate [bpm]",
        "resp": "Breathing rate [/min]",
        "skip": "skipped",
    },
    "de": {
        "drift_title": "Herz- und Atemfrequenz in den Blöcken (30-s-Mittel)",
        "minutes": "Timerzeit seit Blockbeginn [min]",
        "hr": "Herzfrequenz [bpm]",
        "resp": "Atemfrequenz [/min]",
        "skip": "übersprungen",
    },
}


def labels(lang: str | None) -> dict[str, str]:
    return LABELS.get((lang or "en").lower()[:2], LABELS["en"])


def _colours(n: int) -> list[str]:
    if n <= len(plots.SERIES) - 1:
        return list(plots.SERIES[:n])  # blue, orange, aqua (yellow only next to aqua)
    step = max(1, len(plots.RAMP) // n)
    return [plots.RAMP[min(k * step, len(plots.RAMP) - 1)] for k in range(n)]


def _rolling(values: np.ndarray, window: int) -> np.ndarray:
    return pd.Series(values).rolling(window, center=True, min_periods=window // 3).mean().to_numpy()


def plot_drift(
    blocks: Sequence[dict[str, Any]],
    *,
    skip_s: float,
    window: int,
    lang: str,
    name: str,
    out_dir: Path | None = None,
) -> Path:
    """Heart rate and breathing (centred rolling mean over ``window`` samples) over timer
    minutes from each block's start, one line per block; the skipped start is shaded."""
    plt = plots.pyplot()
    lab = labels(lang)
    has_resp = any(np.isfinite(b["_series"]["resp"]).any() for b in blocks)
    panels = ["hr", "resp"] if has_resp else ["hr"]
    fig, axes = plt.subplots(len(panels), 1, figsize=(10, 2.8 * len(panels) + 0.6), sharex=True)
    axes = np.atleast_1d(axes)
    colours = _colours(len(blocks))
    for block, colour in zip(blocks, colours, strict=True):
        series = block["_series"]
        start = block["start_local"]
        label = (
            f"{block['activity_id']} {block['local_date']} {start:%H:%M}"
            if start
            else str(block["block"])
        )
        for ax, panel in zip(axes, panels, strict=True):
            ax.plot(series["minutes"], _rolling(series[panel], window), color=colour, label=label)
    for ax, panel in zip(axes, panels, strict=True):
        ax.axvspan(0, skip_s / 60, color=plots.BAND, linewidth=0)
        ax.set_ylabel(lab[panel])
        plots.legend(ax)
    axes[-1].set_xlabel(lab["minutes"])
    plots.suptitle(fig, lab["drift_title"])
    fig.tight_layout()
    return plots.save(fig, name, out_dir)

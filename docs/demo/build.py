"""Build the static GitHub Pages demo site (Telegram showcase + full synthetic dashboard).

Everything generated here is invented and deterministic (no database, no personal data).

Usage::

    uv run python docs/demo/build.py --out _site
    uv run python docs/demo/build.py --readme-images docs/images
"""

from __future__ import annotations

import argparse
import random
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from thresy.analysis import plots, sensor
from thresy.web.demo import DemoSource
from thresy.web.export import export_pages
from thresy.web.render import STATIC

DEMO_DIR = Path(__file__).resolve().parent
SEED = 20300418


def synthetic_segment_efforts() -> list[dict[str, Any]]:
    """Five years (2026-2030) of invented efforts on synthetic Quarry Hill (1.15 km, +68 m)."""
    rng = random.Random(SEED)
    year_offset = {2026: 27.0, 2027: 19.0, 2028: 12.0, 2029: 5.0, 2030: 0.0}
    dist_m = 1150.0
    efforts: list[dict[str, Any]] = []
    for year in range(2026, 2031):
        count = 8 if year < 2030 else 6
        max_day = 340 if year < 2030 else 106
        for day in sorted(rng.sample(range(12, max_day), count)):
            dt = datetime(year, 1, 1, 7, 30, tzinfo=UTC) + timedelta(days=day)
            avg_hr = round(rng.uniform(146, 171), 1)
            pace = 308.0 + year_offset[year] - 2.25 * (avg_hr - 158.0) + rng.gauss(0, 4.0)
            dur_s = round(pace * (dist_m / 1000.0), 1)
            efforts.append(
                {
                    "start_local": dt.replace(tzinfo=None),
                    "duration_s": dur_s,
                    "dist_m": dist_m,
                    "gain_m": 68.0,
                    "avg_hr": avg_hr,
                    "pace_s_per_km": round(dur_s / (dist_m / 1000.0), 1),
                }
            )
    efforts.append(
        {
            "start_local": datetime(2029, 9, 14, 7, 40),
            "duration_s": 318.0,
            "dist_m": dist_m,
            "gain_m": 68.0,
            "avg_hr": 173.4,
            "pace_s_per_km": round(318.0 / 1.15, 1),
        }
    )
    efforts.sort(key=lambda e: e["start_local"])
    return efforts


def render_plots(out_dir: Path, *, segment_name: str, sensor_name: str) -> tuple[Path, Path]:
    """Render the synthetic 5-year segment and cadence-lock sensor plots."""
    out_dir.mkdir(parents=True, exist_ok=True)
    p_segment = plots.plot_segment(
        "Quarry Hill (1.15 km, +68 m) — 2026–2030",
        synthetic_segment_efforts(),
        lang="en",
        name=segment_name,
        out_dir=out_dir,
    )

    src = DemoSource("full", "en")
    easy_run = [a for a in src.runs() if a.has_records and a.name == "Easy run"][-1]
    df = src.records(easy_run.id).copy()
    mask = (df["t"] >= 1080) & (df["t"] <= 1560)
    rng = np.random.default_rng(42)
    df.loc[mask, "hr"] = np.round(df.loc[mask, "cad"] + rng.normal(0, 0.7, int(mask.sum())))
    checked = sensor.check(df)
    p_sensor = plots.plot_sensor(
        f"Heart-rate sensor check — Easy run ({easy_run.local_date})",
        df,
        checked,
        lang="en",
        name=sensor_name,
        out_dir=out_dir,
    )
    return p_segment, p_sensor


def build_site(out: Path, *, lang: str = "en") -> None:
    """Assemble the complete static site at ``out``."""
    out.mkdir(parents=True, exist_ok=True)
    export_pages(out / "dashboard", lang=lang, scenario="full")
    render_plots(
        out / "plots",
        segment_name="segment-quarry-5y",
        sensor_name="sensor-cadence-lock",
    )
    shutil.copyfile(DEMO_DIR / "index.html", out / "index.html")
    shutil.copyfile(STATIC / "favicon.svg", out / "favicon.svg")
    (out / ".nojekyll").write_text("", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the static Thresy demo site.")
    parser.add_argument("--out", type=Path, help="Output directory for the GitHub Pages site.")
    parser.add_argument("--lang", default="en", choices=("en", "de"), help="Dashboard language.")
    parser.add_argument(
        "--readme-images",
        type=Path,
        help="Write the synthetic README plot PNGs into this directory (e.g. docs/images).",
    )
    args = parser.parse_args()
    if not args.out and not args.readme_images:
        parser.error("pass --out DIR and/or --readme-images DIR")
    if args.out:
        build_site(args.out, lang=args.lang)
        print(f"wrote demo site to {args.out} (open {args.out / 'index.html'})")
    if args.readme_images:
        p_seg, p_sen = render_plots(
            args.readme_images,
            segment_name="plot-segment-5y",
            sensor_name="plot-sensor-lock",
        )
        print(f"wrote {p_seg} and {p_sen}")


if __name__ == "__main__":
    main()

""" Slide figure: test-set AUROC, AUPRC and calibration slope for the models on the slide.

Reads p09's aggregate metrics.csv (no patient-level data) and writes images/performance.png.

Usage:
    python make_performance_figure.py <path to metrics.csv>
"""
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

# ==== SETTINGS ====
OUTPUT = Path(__file__).resolve().parent / "images" / "performance.png"

# Models in display order (top to bottom), with their slide labels
MODELS: dict[str, str] = {
    "prevalence": "Prevalence reference",
    "spo2_only": "Baseline: SpO₂ only",
    "logistic": "Logistic regression",
    "xgboost_sao2": "XGBoost → SaO₂ (selected)",
}
HIGHLIGHT = "logistic"

# Deck colors (final/presentation/theme.scss)
INK, MUTED, ACCENT, SURFACE, GRID = "#14213D", "#4A5568", "#B04A17", "#F7F6F2", "#D9D6CE"

# Panels: metric column, CI columns, title, x-range, reference line and its label
PANELS = [
    ("auroc", "auroc_ci_lower", "auroc_ci_upper", "AUROC", (0.4, 1.0), 0.5, "chance"),
    ("auprc", "auprc_ci_lower", "auprc_ci_upper", "AUPRC (average precision)", (0.0, 0.5), None, "chance = prevalence"),
    ("calibration_slope", None, None, "Calibration slope", (0.0, 1.7), 1.0, "ideal"),
]


# ==== DATA ====
def load_metrics(path: Path) -> pd.DataFrame:
    """ Test-set metrics, random split, models without race, overall group, in display order. """
    metrics = pd.read_csv(path)
    keep = metrics["split"].eq("random") & ~metrics["with_race"] & metrics["group"].eq("Overall")
    metrics = metrics.loc[keep & metrics["model"].isin(MODELS)].set_index("model")
    return metrics.loc[list(MODELS)]


# ==== FIGURE ====
def draw(metrics: pd.DataFrame) -> None:
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 13, "text.color": INK,
                         "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": INK})
    fig, axes = plt.subplots(1, len(PANELS), figsize=(15, 3.9), sharey=True, facecolor=SURFACE)
    rows = list(range(len(MODELS)))[::-1]  # first model at the top

    for ax, (metric, low, high, title, xlim, reference, ref_label) in zip(axes, PANELS):
        ax.set_facecolor(SURFACE)
        # --- Reference line: chance, prevalence or the ideal value ---
        ref = metrics.loc["prevalence", "observed_rate"] if reference is None else reference
        ax.axvline(ref, color=MUTED, linestyle=(0, (4, 3)), linewidth=1.2)
        ax.text(ref, len(MODELS) - 0.35, f" {ref_label}", color=MUTED, fontsize=11, va="bottom", ha="left")

        # --- One row per model: CI whisker, dot and a direct value label ---
        for y, model in zip(rows, MODELS):
            value = metrics.loc[model, metric]
            color = ACCENT if model == HIGHLIGHT else MUTED
            if pd.isna(value):
                ax.text(xlim[0] + 0.02 * (xlim[1] - xlim[0]), y, "n/a (constant)", color=MUTED,
                        fontsize=11, va="center")
                continue
            right, gap = value, 0.03  # label clears the dot when there is no whisker
            if low and model != "prevalence":
                ax.hlines(y, metrics.loc[model, low], metrics.loc[model, high], color=color, linewidth=2.5)
                right, gap = metrics.loc[model, high], 0.015
            ax.scatter(value, y, s=110, color=color, edgecolor=SURFACE, linewidth=2, zorder=3)
            ax.text(right + gap * (xlim[1] - xlim[0]), y, f"{value:.2f}", va="center", fontsize=12,
                    color=INK, fontweight="bold" if model == HIGHLIGHT else "normal")

        # --- Recessive axes ---
        ax.set_title(title, loc="left", fontsize=14, fontweight="bold", color=INK, pad=22)
        ax.set_xlim(*xlim)
        ax.set_ylim(-0.6, len(MODELS) - 0.4)
        ax.grid(axis="x", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(GRID)
        ax.tick_params(axis="y", length=0)

    axes[0].set_yticks(rows, list(MODELS.values()))
    for label, model in zip(axes[0].get_yticklabels(), MODELS):
        label.set_fontweight("bold" if model == HIGHLIGHT else "normal")

    fig.tight_layout(w_pad=2.5)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT, dpi=200, facecolor=SURFACE)
    plt.close(fig)
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    draw(load_metrics(Path(sys.argv[1])))

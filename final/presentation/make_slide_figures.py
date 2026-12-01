""" Slide figures from p09's aggregate outputs (no patient-level data):

images/performance.png    test-set AUROC, AUPRC and calibration slope for the models on the slide
images/odds_ratios.png    what drives the logistic regression's risk (odds ratios)

Usage:
    python make_slide_figures.py <p09 prediction results folder (metrics.csv, coefficients.csv)>
"""
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# ==== SETTINGS ====
IMAGES = Path(__file__).resolve().parent / "images"

# Deck colors (final/presentation/theme.scss); RAISES/LOWERS validated as a pair (dataviz validator)
INK, MUTED, ACCENT, SURFACE, GRID = "#14213D", "#4A5568", "#B04A17", "#F7F6F2", "#D9D6CE"
RAISES, LOWERS = ACCENT, "#2563A8"

# --- Performance figure: models in display order (top to bottom), with their slide labels ---
MODELS: dict[str, str] = {
    "prevalence": "Prevalence reference",
    "spo2_only": "Baseline: SpO₂ only",
    "logistic": "Logistic regression",
    "xgboost_sao2": "XGBoost → SaO₂ (selected)",
}
HIGHLIGHT = "logistic"

# Panels: metric column, CI columns, title, x-range, reference line (None = prevalence) and its label
PANELS = [
    ("auroc", "auroc_ci_lower", "auroc_ci_upper", "AUROC", (0.4, 1.0), 0.5, "chance"),
    ("auprc", "auprc_ci_lower", "auprc_ci_upper", "AUPRC (average precision)", (0.0, 0.5), None, "chance = prevalence"),
    ("calibration_slope", None, None, "Calibration slope", (0.0, 1.7), 1.0, "ideal"),
]

# --- Odds-ratio figure: the logistic regression's largest effects, with readable labels ---
# Individual vasopressor flags are left out: they overlap with any_vasopressor and split its
# credit (signs flip). Missing-value flags are left out too. Binary predictors are shown as
# yes vs no (the coefficient per SD divided by the SD), continuous ones per 1 SD.
ODDS_RATIO_TERMS: dict[str, tuple[str, str]] = {
    "spo2": ("SpO₂", "per {sd:.1f} points higher"),
    "prev_sao2": ("Previous SaO₂", "per {sd:.1f} points higher"),
    "prev_error": ("Previous pair's error", "per {sd:.1f} points larger"),
    "fio2": ("FiO₂", "per {sd:.0f}% higher"),
    "hemoglobin": ("Hemoglobin", "per {sd:.1f} g/dL higher"),
    "age_at_abg": ("Age", "per {sd:.0f} years older"),
    "any_vasopressor": ("Any vasopressor", "yes vs no"),
    "invasive_ventilation": ("Invasive ventilation", "yes vs no"),
}
BINARY_TERMS = {"any_vasopressor", "invasive_ventilation"}


def style() -> None:
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 13, "text.color": INK,
                         "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": INK})


def recessive_axes(ax) -> None:
    """ Light vertical grid, no box: the data carries the figure. """
    ax.set_facecolor(SURFACE)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(axis="y", length=0)


def save(fig, name: str) -> None:
    IMAGES.mkdir(parents=True, exist_ok=True)
    fig.savefig(IMAGES / name, dpi=200, facecolor=SURFACE)
    plt.close(fig)
    print(f"Wrote {IMAGES / name}")


# ==== PERFORMANCE ====
def load_metrics(path: Path) -> pd.DataFrame:
    """ Test-set metrics, random split, models without race, overall group, in display order. """
    metrics = pd.read_csv(path)
    keep = metrics["split"].eq("random") & ~metrics["with_race"] & metrics["group"].eq("Overall")
    return metrics.loc[keep & metrics["model"].isin(MODELS)].set_index("model").loc[list(MODELS)]


def draw_performance(metrics: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, len(PANELS), figsize=(15, 3.9), sharey=True, facecolor=SURFACE)
    rows = list(range(len(MODELS)))[::-1]  # first model at the top

    for ax, (metric, low, high, title, xlim, reference, ref_label) in zip(axes, PANELS):
        recessive_axes(ax)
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

        ax.set_title(title, loc="left", fontsize=14, fontweight="bold", color=INK, pad=22)
        ax.set_xlim(*xlim)
        ax.set_ylim(-0.6, len(MODELS) - 0.4)

    axes[0].set_yticks(rows, list(MODELS.values()))
    for label, model in zip(axes[0].get_yticklabels(), MODELS):
        label.set_fontweight("bold" if model == HIGHLIGHT else "normal")
    fig.tight_layout(w_pad=2.5)
    save(fig, "performance.png")


# ==== ODDS RATIOS ====
def load_odds_ratios(path: Path) -> pd.DataFrame:
    """ Odds ratio per row of ODDS_RATIO_TERMS: per 1 SD, or yes vs no for binary terms. """
    coefficients = pd.read_csv(path).set_index("term").loc[list(ODDS_RATIO_TERMS)]
    rows = []
    for term, (name, unit) in ODDS_RATIO_TERMS.items():
        coefficient, sd = coefficients.loc[term, ["coefficient_per_sd", "development_sd"]]
        per_unit = term in BINARY_TERMS
        odds_ratio = float(np.exp(coefficient / sd)) if per_unit else float(np.exp(coefficient))
        rows.append({"label": f"{name}\n{unit.format(sd=sd)}", "odds_ratio": odds_ratio})
    return pd.DataFrame(rows).sort_values("odds_ratio").reset_index(drop=True)


def draw_odds_ratios(odds: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(6.6, 6.0), facecolor=SURFACE)
    recessive_axes(ax)
    ax.set_xscale("log")
    ax.axvline(1, color=MUTED, linestyle=(0, (4, 3)), linewidth=1.2)

    for y, row in odds.iterrows():
        color = RAISES if row["odds_ratio"] > 1 else LOWERS
        ax.hlines(y, 1, row["odds_ratio"], color=color, linewidth=3)
        ax.scatter(row["odds_ratio"], y, s=130, color=color, edgecolor=SURFACE, linewidth=2, zorder=3)
        side = 1.07 if row["odds_ratio"] > 1 else 1 / 1.07
        ax.text(row["odds_ratio"] * side, y, f"{row['odds_ratio']:.2f}", va="center", fontsize=15,
                ha="left" if row["odds_ratio"] > 1 else "right", color=INK)

    ax.set_yticks(odds.index, odds["label"], fontsize=14)
    ticks = [0.3, 0.5, 0.7, 1, 1.5, 2]
    ax.tick_params(axis="x", labelsize=14)
    ax.set_xticks(ticks, [f"{t:g}" for t in ticks])
    ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())  # log scale adds unlabeled-looking minors
    ax.set_xlim(0.28, 2.6)
    ax.set_ylim(-0.7, len(odds) - 0.3)
    ax.text(0.30, len(odds) - 0.05, "← lowers risk", color=LOWERS, fontsize=15, fontweight="bold", va="bottom")
    ax.text(2.5, len(odds) - 0.05, "raises risk →", color=RAISES, fontsize=15, fontweight="bold",
            va="bottom", ha="right")
    ax.set_xlabel("Odds ratio (log scale; 1 = no effect)", fontsize=14)
    fig.tight_layout()
    save(fig, "odds_ratios.png")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    results = Path(sys.argv[1])
    style()
    draw_performance(load_metrics(results / "metrics.csv"))
    draw_odds_ratios(load_odds_ratios(results / "coefficients.csv"))

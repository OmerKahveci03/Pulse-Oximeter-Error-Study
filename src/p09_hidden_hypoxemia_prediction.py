"""
Aim 2: predict hidden hypoxemia (SpO2 >= 88% with SaO2 < 88%; Wong2021) at the bedside.

Data
----
The primary cohort from p07 (every pair with the SpO2 <= 10 min before the ABG), all races.
Predictors are the columns whose role is `bedside`: known before the ABG is drawn. Values
from the ABG's own specimen (`from_abg`), discharge codes (`after_abg`, e.g. COVID-19) and
the outcomes are never predictors. Splits are by patient (p07): models are fit on train,
tuned and thresholded on validation, and evaluated once on test. The random split is the
primary analysis; the temporal split (later years as test) is a robustness check.

Models (literature/models.md)
------
spo2_only            logistic regression on SpO2 alone: the baseline the others must beat
logistic             logistic regression on every predictor (L2, sklearn's default)
elastic_net          penalized logistic regression, tuned
random_forest        tuned (SaO2Prediction2025)
xgboost              gradient boosting, tuned (best model in Sato2025)
Each model except the baseline is fit without and with race as a predictor, to show how
much race adds. The linear models fill missing values with the training median plus a
missing-value indicator; the tree models use missing values directly. No class weights or
resampling, so predicted probabilities stay calibrated (literature/models.md).

Evaluation (test set)
----------
AUROC; AUPRC (the outcome is rare); Brier score; calibration slope and mean predicted vs
observed rate (Sato2025 reports calibration); sensitivity, specificity and PPV at the
threshold that gives SENSITIVITY_TARGET on validation. 95% CIs by bootstrapping patients
(pairs of one patient are resampled together). Every metric overall and by race group
(Martins2024, Wong2021).

Outputs (prediction_dir from config/paths.yml; reads cohorts_dir)
-------
predictors.csv, tuning.csv, metrics.csv, test_predictions.parquet, curves.png,
run_settings.json
"""

from __future__ import annotations

import argparse
import os
from itertools import product
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, precision_recall_curve, roc_auc_score, roc_curve
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from consts import pid
from data_utilities.Analysis import plot_style
from data_utilities.FileHandling.io import load_df, write_df
from p07_build_cohorts import RACE_ORDER, UNKNOWN_RACE
from pipeline_utils import delete, fingerprint, is_current, save_fingerprint
from project_config import load_paths


# ==== SETTINGS ====
OUTCOME: str = "hidden_hypoxemia"
SPLITS: dict[str, str] = {"random": "random_split", "temporal": "temporal_split"}  # primary first

# Threshold chosen on validation so that this share of cases is flagged (reasoned: a
# screening tool should catch most cases; no paper fixes a target)
SENSITIVITY_TARGET: float = 0.80

N_BOOTSTRAP: int = 1000
SEED: int = 5720
N_JOBS: int = int(os.environ.get("SLURM_CPUS_PER_TASK", "4"))

# Hyperparameters tried on the validation set (chosen by validation AUPRC)
GRIDS: dict[str, list[dict[str, object]]] = {
    "spo2_only": [{}],
    "logistic": [{}],
    "elastic_net": [{"C": c, "l1_ratio": r} for c, r in product([0.01, 0.1, 1.0], [0.2, 0.5, 0.8])],
    "random_forest": [{"min_samples_leaf": leaf, "max_features": features}
                      for leaf, features in product([5, 20, 50], ["sqrt", 0.3])],
    "xgboost": [{"max_depth": depth, "learning_rate": rate}
                for depth, rate in product([3, 5], [0.03, 0.1])],
}

# Every model without and with race as a predictor (the SpO2 baseline has no other predictors)
VARIANTS: list[tuple[str, bool]] = [("spo2_only", False)] + [
    (name, with_race) for name in GRIDS if name != "spo2_only" for with_race in (False, True)
]

EVALUATION_GROUPS: list[str] = ["Overall", *RACE_ORDER, UNKNOWN_RACE]


# ==== DATA ====
def predictor_columns(dictionary: pd.DataFrame) -> list[str]:
    """ Every bedside column except race, which is added separately (with/without race). """
    bedside = dictionary.loc[dictionary["role"].eq("bedside"), "column"]
    return [column for column in bedside if column != "race_group"]


def design_matrix(frame: pd.DataFrame, predictors: list[str], with_race: bool) -> pd.DataFrame:
    """ Numeric predictors (missing values kept as NaN) plus, optionally, race as one 0/1
    column per group other than White, the reference. """
    X = frame[predictors].astype(float)
    if with_race:
        for race in [*RACE_ORDER, UNKNOWN_RACE]:
            if race != "White":
                X[f"race_{race.lower()}"] = frame["race_group"].eq(race).astype(float)
    return X


# ==== MODELS ====
def make_model(name: str, params: dict[str, object]):
    """ An unfitted model. Linear models impute the training median and add missing-value
    indicators, then standardize; tree models take missing values as they are. """
    linear_steps = [SimpleImputer(strategy="median", add_indicator=True), StandardScaler()]

    if name in ("spo2_only", "logistic"):
        return make_pipeline(*linear_steps, LogisticRegression(max_iter=5000))
    if name == "elastic_net":
        # A fractional l1_ratio (in params) makes it an elastic net; saga is the solver for it
        return make_pipeline(*linear_steps, LogisticRegression(solver="saga", max_iter=5000, **params))
    if name == "random_forest":
        return RandomForestClassifier(n_estimators=500, n_jobs=N_JOBS, random_state=SEED, **params)
    if name == "xgboost":
        return XGBClassifier(n_estimators=300, subsample=0.8, colsample_bytree=0.8,
                             n_jobs=N_JOBS, random_state=SEED, **params)
    raise ValueError(f"Unknown model: {name}")


def tune(name: str, X_train: pd.DataFrame, y_train: np.ndarray, X_val: pd.DataFrame,
         y_val: np.ndarray) -> tuple[object, dict[str, object], list[dict[str, object]]]:
    """ Fit every setting in GRIDS[name] on train; keep the one with the best validation
    AUPRC. Returns that fitted model, its settings, and one row per setting tried. """
    best, best_params, best_score, tried = None, {}, -np.inf, []
    for params in GRIDS[name]:
        model = make_model(name, params).fit(X_train, y_train)
        score = average_precision_score(y_val, model.predict_proba(X_val)[:, 1])
        tried.append({"params": str(params), "validation_auprc": score})
        if score > best_score:
            best, best_params, best_score = model, params, score
    return best, best_params, tried


# ==== METRICS ====
def threshold_for_sensitivity(y: np.ndarray, p: np.ndarray, target: float) -> float:
    """ The highest threshold that flags at least `target` of the cases: the probability of
    the k-th highest-scoring case, where k cases make up the target share. """
    case_probabilities = np.sort(p[y == 1])[::-1]
    k = int(np.ceil(target * len(case_probabilities)))
    return float(case_probabilities[k - 1])


def calibration_slope(y: np.ndarray, p: np.ndarray) -> float:
    """ Slope of the outcome's log-odds on the predicted log-odds; 1 is perfect, below 1
    means predictions are too extreme. """
    p = np.clip(p, 1e-6, 1 - 1e-6)
    logit = np.log(p / (1 - p)).reshape(-1, 1)
    return float(LogisticRegression(C=np.inf).fit(logit, y).coef_[0, 0])  # C=inf: no penalty


def headline_metrics(y: np.ndarray, p: np.ndarray, threshold: float) -> dict[str, float]:
    """ The metrics that get bootstrap CIs; NaN where a group lacks cases or non-cases. """
    flagged = p >= threshold
    cases = y == 1
    both_classes = cases.any() and (~cases).any()
    return {
        "auroc": roc_auc_score(y, p) if both_classes else np.nan,
        "auprc": average_precision_score(y, p) if both_classes else np.nan,
        "sensitivity": flagged[cases].mean() if cases.any() else np.nan,
        "ppv": y[flagged].mean() if flagged.any() else np.nan,
    }


def point_metrics(y: np.ndarray, p: np.ndarray, threshold: float) -> dict[str, float]:
    """ Every metric for one set of predictions. """
    non_cases = y == 0
    both_classes = (y == 1).any() and non_cases.any()
    return {
        **headline_metrics(y, p, threshold),
        "specificity": (p[non_cases] < threshold).mean() if non_cases.any() else np.nan,
        "brier": brier_score_loss(y, p),
        "calibration_slope": calibration_slope(y, p) if both_classes else np.nan,
        "observed_rate": y.mean(),
        "mean_predicted": p.mean(),
    }


def bootstrap_ci(y: np.ndarray, p: np.ndarray, patients: np.ndarray, threshold: float,
                 rng: np.random.Generator) -> dict[str, float]:
    """ 95% CIs for the headline metrics, resampling patients (each with all their pairs). """
    rows_by_patient = list(pd.Series(np.arange(len(y))).groupby(patients).indices.values())
    draws = []
    for _ in range(N_BOOTSTRAP):
        chosen = rng.integers(0, len(rows_by_patient), len(rows_by_patient))
        rows = np.concatenate([rows_by_patient[i] for i in chosen])
        draws.append(headline_metrics(y[rows], p[rows], threshold))
    draws = pd.DataFrame(draws)

    ci = {}
    for name in draws.columns:
        values = draws[name].dropna()
        ci[f"{name}_ci_lower"] = values.quantile(0.025) if len(values) else np.nan
        ci[f"{name}_ci_upper"] = values.quantile(0.975) if len(values) else np.nan
    return ci


def evaluate(test: pd.DataFrame, p: np.ndarray, threshold: float, rng: np.random.Generator) -> list[dict[str, object]]:
    """ Metrics with CIs, overall and for each race group. """
    rows = []
    for group in EVALUATION_GROUPS:
        keep = np.ones(len(test), bool) if group == "Overall" else test["race_group"].eq(group).to_numpy()
        y, patients = test.loc[keep, OUTCOME].to_numpy(int), test.loc[keep, pid].to_numpy()
        if not len(y):
            continue
        rows.append({"group": group, "pairs": len(y), "patients": len(np.unique(patients)), "cases": int(y.sum()),
                     **point_metrics(y, p[keep], threshold), **bootstrap_ci(y, p[keep], patients, threshold, rng)})
    return rows


# ==== FIGURE ====
def plot_curves(predictions: pd.DataFrame) -> plt.Figure:
    """ ROC and precision-recall curves on the random split's test set, models without race. """
    shown = predictions.loc[predictions["split"].eq("random") & ~predictions["with_race"]]
    fig, (roc_ax, pr_ax) = plt.subplots(1, 2, figsize=(12, 5), facecolor=plot_style.SURFACE)

    for color, (model, rows) in zip(plot_style.SERIES, shown.groupby("model", sort=False)):
        y, p = rows[OUTCOME].to_numpy(int), rows["probability"].to_numpy()
        fpr, tpr, _ = roc_curve(y, p)
        precision, recall, _ = precision_recall_curve(y, p)
        roc_ax.plot(fpr, tpr, color=color, label=f"{model} ({roc_auc_score(y, p):.2f})")
        pr_ax.plot(recall, precision, color=color, label=f"{model} ({average_precision_score(y, p):.2f})")

    roc_ax.plot([0, 1], [0, 1], color=plot_style.BASELINE, linewidth=1)
    pr_ax.axhline(shown[OUTCOME].mean(), color=plot_style.BASELINE, linewidth=1)
    for ax, x_label, y_label, title in ((roc_ax, "False positive rate", "Sensitivity", "ROC (AUROC)"),
                                        (pr_ax, "Sensitivity (recall)", "PPV (precision)", "Precision-recall (AUPRC)")):
        ax.set_xlabel(x_label)
        ax.set_ylabel(y_label)
        plot_style.style_axes(ax, grid="both", value_axis=None)
        plot_style.set_titles(ax, title, "Test set, random split, models without race")
        ax.legend(loc="lower right" if ax is roc_ax else "upper right", frameon=False, fontsize=9,
                  labelcolor=plot_style.TEXT_SECONDARY)
    fig.tight_layout()
    return fig


# ==== PIPELINE ====
def run_prediction(table: pd.DataFrame, dictionary: pd.DataFrame) -> tuple[dict[str, pd.DataFrame], plt.Figure]:
    """ Every p09 output table (keyed by file name) and the curves figure. """
    rng = np.random.default_rng(SEED)
    cohort = table.loc[table["primary_cohort"].eq(1)].reset_index(drop=True)
    predictors = predictor_columns(dictionary)

    tuning_rows, metric_rows, prediction_frames = [], [], []
    for split_name, split_column in SPLITS.items():
        parts = {part: cohort.loc[cohort[split_column].eq(part)].reset_index(drop=True)
                 for part in ("train", "validation", "test")}
        y = {part: frame[OUTCOME].to_numpy(int) for part, frame in parts.items()}

        for name, with_race in VARIANTS:
            print(f"{split_name}: {name}{' with race' if with_race else ''}", flush=True)
            columns = ["spo2"] if name == "spo2_only" else predictors
            X = {part: design_matrix(frame, columns, with_race) for part, frame in parts.items()}

            # --- Tune on validation, then set the threshold there ---
            model, params, tried = tune(name, X["train"], y["train"], X["validation"], y["validation"])
            threshold = threshold_for_sensitivity(y["validation"], model.predict_proba(X["validation"])[:, 1],
                                                  SENSITIVITY_TARGET)
            labels = {"split": split_name, "model": name, "with_race": with_race}
            tuning_rows += [{**labels, **row, "chosen": row["params"] == str(params)} for row in tried]

            # --- Evaluate once on test ---
            p_test = model.predict_proba(X["test"])[:, 1]
            metric_rows += [{**labels, "params": str(params), "threshold": threshold, **row}
                            for row in evaluate(parts["test"], p_test, threshold, rng)]
            prediction_frames.append(parts["test"][[pid, "hadm_id", "specimen_id", "race_group", OUTCOME]]
                                     .assign(**labels, probability=p_test))

    predictions = pd.concat(prediction_frames, ignore_index=True)
    missing = cohort[predictors].isna().mean().mul(100).round(2)
    outputs = {"predictors.csv": pd.DataFrame({"predictor": predictors, "missing_pct": missing.to_numpy()}),
               "tuning.csv": pd.DataFrame(tuning_rows),
               "metrics.csv": pd.DataFrame(metric_rows),
               "test_predictions.parquet": predictions}
    return outputs, plot_curves(predictions)


def p09_hidden_hypoxemia_prediction(overwrite: bool = False) -> None:
    """ Fit, tune and evaluate every model, skipped when run on the same code and inputs.
    `overwrite=True` deletes all previous p09 outputs first. """

    # --- Paths (every directory comes from config/paths.yml) ---
    all_paths: dict[str, Path] = load_paths()
    cohorts_dir: Path = all_paths["cohorts_dir"]
    out_dir: Path = all_paths["prediction_dir"]
    settings_fp: Path = out_dir / "run_settings.json"

    if overwrite and out_dir.exists():
        delete(out_dir)

    # --- Skip when run on the same code and inputs ---
    current = fingerprint(hashed=[Path(__file__)],
                          inputs=[cohorts_dir / "analysis_table.parquet", cohorts_dir / "column_dictionary.csv"])
    if is_current(settings_fp, current):
        print(f"Prediction skipped, current: {out_dir}", flush=True)
        return
    if out_dir.exists():
        print("Rerunning: p09's code or its inputs changed", flush=True)
        delete(out_dir)

    # --- Models ---
    outputs, figure = run_prediction(load_df(files=str(cohorts_dir / "analysis_table.parquet")),
                                     load_df(files=str(cohorts_dir / "column_dictionary.csv")))

    # --- Write (run settings last: marks completion) ---
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, frame in outputs.items():
        write_df(df=frame, write_fp=str(out_dir / name))
    figure.savefig(out_dir / "curves.png", dpi=150)
    plt.close(figure)
    save_fingerprint(settings_fp, current)

    # --- Report: overall test metrics ---
    overall = outputs["metrics.csv"].query("group == 'Overall'")
    print(overall[["split", "model", "with_race", "auroc", "auroc_ci_lower", "auroc_ci_upper", "auprc",
                   "calibration_slope", "sensitivity", "ppv"]].round(3).to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overwrite", action="store_true", help="Delete previous p09 outputs and rerun")
    args = parser.parse_args()

    if not (load_paths()["status_dir"] / "p07_success.txt").is_file():
        parser.error("p07 has not completed successfully; build the cohorts first")

    p09_hidden_hypoxemia_prediction(overwrite=args.overwrite)
    print("p09 completed successfully.", flush=True)

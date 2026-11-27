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
xgboost_sao2         gradient boosting that predicts SaO2 itself, turned into the
                     probability that SaO2 is below 88% (SaO2Prediction2025). It learns from
                     every pair's SaO2, not only the rare positive labels
Each model except the baseline is fit without and with race as a predictor, to show how
much race adds. The linear models fill missing values with the training median plus a
missing-value indicator; the tree models use missing values directly. No class weights or
resampling, so predicted probabilities stay calibrated (literature/models.md).

Evaluation (test set)
----------
AUROC; AUPRC (the outcome is rare); Brier score; calibration slope and mean predicted vs
observed rate (Sato2025 reports calibration); sensitivity, specificity and PPV at the
threshold that gives SENSITIVITY_TARGET on validation. 95% CIs by bootstrapping patients
(pairs of one patient are resampled together). Every metric overall and by race group.

Fairness by race (cross-validated)
---------------------------------
The test set holds too few cases per race group to compare groups (e.g. 5 in Black
patients). So every model is also fit in CV_FOLDS-fold cross-validation over the whole
primary cohort, by patient, with the settings chosen on the random split: each pair gets a
prediction from a model that never saw its patient. These out-of-fold predictions are
evaluated by race group (Martins2024, Wong2021), with one threshold for all groups (the
one that flags SENSITIVITY_TARGET of all cases), so groups are compared at the same cut-off.

Outputs (prediction_dir from config/paths.yml; reads cohorts_dir)
-------
predictors.csv, tuning.csv, metrics.csv (test set), test_predictions.parquet,
cv_metrics.csv (out-of-fold, by race), cv_predictions.parquet, curves.png, run_settings.json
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
from scipy.stats import norm
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, precision_recall_curve, roc_auc_score, roc_curve
from sklearn.model_selection import StratifiedGroupKFold, cross_val_predict
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier, XGBRegressor

from consts import pid
from data_utilities.Analysis import plot_style
from data_utilities.FileHandling.io import load_df, write_df
from p06_generate_variables_outcomes import HIDDEN_HYPOXEMIA_SAO2_BELOW, HIDDEN_HYPOXEMIA_SPO2_MIN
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
CV_FOLDS: int = 5
SEED: int = 5720
N_JOBS: int = int(os.environ.get("SLURM_CPUS_PER_TASK", "4"))

# Hyperparameters tried on the validation set (chosen by validation AUPRC)
BOOSTING_GRID: list[dict[str, object]] = [{"max_depth": depth, "learning_rate": rate}
                                          for depth, rate in product([3, 5], [0.03, 0.1])]
GRIDS: dict[str, list[dict[str, object]]] = {
    "spo2_only": [{}],
    "logistic": [{}],
    "elastic_net": [{"C": c, "l1_ratio": r} for c, r in product([0.01, 0.1, 1.0], [0.2, 0.5, 0.8])],
    "random_forest": [{"min_samples_leaf": leaf, "max_features": features}
                      for leaf, features in product([5, 20, 50], ["sqrt", 0.3])],
    "xgboost": BOOSTING_GRID,
    "xgboost_sao2": BOOSTING_GRID,
}

# Models trained on SaO2 itself; every other model is trained on the 0/1 outcome
SAO2_MODELS: frozenset[str] = frozenset({"xgboost_sao2"})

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


def model_columns(name: str, predictors: list[str]) -> list[str]:
    """ The SpO2 baseline sees SpO2 only; every other model sees every predictor. """
    return ["spo2"] if name == "spo2_only" else predictors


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
class SaO2Threshold:
    """ Predicts SaO2 with gradient boosting, then gives the probability of hidden hypoxemia:
    P(SaO2 < 88%), taking the prediction error as normal, and 0 when SpO2 < 88% (not hidden
    hypoxemia by definition). The error SD is measured on out-of-fold predictions of the
    training data, so it reflects unseen data rather than the training fit; those folds are
    not split by patient, so it may be slightly small (calibration on test shows whether that
    matters). Needs `spo2` among the predictors. """

    def __init__(self, **params: object) -> None:
        self.regressor = XGBRegressor(n_estimators=300, subsample=0.8, colsample_bytree=0.8,
                                      n_jobs=N_JOBS, random_state=SEED, **params)
        self.error_sd = np.nan

    def fit(self, X: pd.DataFrame, sao2: np.ndarray) -> SaO2Threshold:
        out_of_fold = cross_val_predict(self.regressor, X, sao2, cv=3)
        self.error_sd = float(np.std(sao2 - out_of_fold))
        self.regressor.fit(X, sao2)
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        below = norm.cdf((HIDDEN_HYPOXEMIA_SAO2_BELOW - self.regressor.predict(X)) / self.error_sd)
        probability = np.where(X["spo2"].to_numpy() >= HIDDEN_HYPOXEMIA_SPO2_MIN, below, 0.0)
        return np.column_stack([1 - probability, probability])


def training_target(name: str, frame: pd.DataFrame) -> np.ndarray:
    """ What a model is fit on: SaO2 for the SaO2 models, the 0/1 outcome otherwise. """
    return frame["sao2"].to_numpy(float) if name in SAO2_MODELS else frame[OUTCOME].to_numpy(int)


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
    if name == "xgboost_sao2":
        return SaO2Threshold(**params)
    raise ValueError(f"Unknown model: {name}")


def tune(name: str, X_train: pd.DataFrame, target_train: np.ndarray, X_val: pd.DataFrame,
         y_val: np.ndarray) -> tuple[object, dict[str, object], list[dict[str, object]]]:
    """ Fit every setting in GRIDS[name] on train (on `target_train`: SaO2 or the outcome);
    keep the one with the best validation AUPRC for the outcome `y_val`. Returns that fitted
    model, its settings, and one row per setting tried. """
    best, best_params, best_score, tried = None, {}, -np.inf, []
    for params in GRIDS[name]:
        model = make_model(name, params).fit(X_train, target_train)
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


# ==== FAIRNESS BY RACE (CROSS-VALIDATED) ====
PREDICTION_COLUMNS: list[str] = [pid, "hadm_id", "specimen_id", "race_group", OUTCOME]


def cross_validated_predictions(cohort: pd.DataFrame, predictors: list[str],
                                chosen: dict[tuple[str, bool], dict[str, object]]) -> pd.DataFrame:
    """ Out-of-fold predictions for every pair and every variant, using the settings chosen
    on the random split. Folds are by patient and keep the share of cases about equal. """
    folds = list(StratifiedGroupKFold(n_splits=CV_FOLDS, shuffle=True, random_state=SEED)
                 .split(cohort, cohort[OUTCOME].to_numpy(int), groups=cohort[pid]))

    frames = []
    for name, with_race in VARIANTS:
        print(f"cross-validation: {name}{' with race' if with_race else ''}", flush=True)
        X = design_matrix(cohort, model_columns(name, predictors), with_race)
        target = training_target(name, cohort)

        probability = np.empty(len(cohort))
        for train_rows, held_out in folds:
            model = make_model(name, chosen[(name, with_race)]).fit(X.iloc[train_rows], target[train_rows])
            probability[held_out] = model.predict_proba(X.iloc[held_out])[:, 1]

        frames.append(cohort[PREDICTION_COLUMNS].assign(model=name, with_race=with_race, probability=probability))
    return pd.concat(frames, ignore_index=True)


def evaluate_by_race(cv_predictions: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """ Out-of-fold metrics, overall and by race group, for each variant. One threshold per
    variant for all groups (the one that flags SENSITIVITY_TARGET of all cases), so the groups
    are compared at the same cut-off. """
    rows = []
    for (name, with_race), frame in cv_predictions.groupby(["model", "with_race"], sort=False):
        frame = frame.reset_index(drop=True)
        p = frame["probability"].to_numpy()
        threshold = threshold_for_sensitivity(frame[OUTCOME].to_numpy(int), p, SENSITIVITY_TARGET)
        rows += [{"model": name, "with_race": with_race, "threshold": threshold, **row}
                 for row in evaluate(frame, p, threshold, rng)]
    return pd.DataFrame(rows)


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

    # --- 1. Train / validation / test, for each split ---
    tuning_rows, metric_rows, prediction_frames = [], [], []
    chosen: dict[tuple[str, bool], dict[str, object]] = {}  # settings chosen on the random split
    for split_name, split_column in SPLITS.items():
        parts = {part: cohort.loc[cohort[split_column].eq(part)].reset_index(drop=True)
                 for part in ("train", "validation", "test")}
        y = {part: frame[OUTCOME].to_numpy(int) for part, frame in parts.items()}

        for name, with_race in VARIANTS:
            print(f"{split_name}: {name}{' with race' if with_race else ''}", flush=True)
            columns = model_columns(name, predictors)
            X = {part: design_matrix(frame, columns, with_race) for part, frame in parts.items()}

            # Tune on validation, then set the threshold there
            model, params, tried = tune(name, X["train"], training_target(name, parts["train"]),
                                        X["validation"], y["validation"])
            threshold = threshold_for_sensitivity(y["validation"], model.predict_proba(X["validation"])[:, 1],
                                                  SENSITIVITY_TARGET)
            labels = {"split": split_name, "model": name, "with_race": with_race}
            tuning_rows += [{**labels, **row, "chosen": row["params"] == str(params)} for row in tried]
            if split_name == "random":
                chosen[(name, with_race)] = params

            # Evaluate once on test
            p_test = model.predict_proba(X["test"])[:, 1]
            metric_rows += [{**labels, "params": str(params), "threshold": threshold, **row}
                            for row in evaluate(parts["test"], p_test, threshold, rng)]
            prediction_frames.append(parts["test"][PREDICTION_COLUMNS].assign(**labels, probability=p_test))

    # --- 2. Fairness by race: out-of-fold predictions for the whole cohort ---
    cv_predictions = cross_validated_predictions(cohort, predictors, chosen)

    predictions = pd.concat(prediction_frames, ignore_index=True)
    missing = cohort[predictors].isna().mean().mul(100).round(2)
    outputs = {"predictors.csv": pd.DataFrame({"predictor": predictors, "missing_pct": missing.to_numpy()}),
               "tuning.csv": pd.DataFrame(tuning_rows),
               "metrics.csv": pd.DataFrame(metric_rows),
               "test_predictions.parquet": predictions,
               "cv_metrics.csv": evaluate_by_race(cv_predictions, rng),
               "cv_predictions.parquet": cv_predictions}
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

    # --- Report: overall test metrics, then out-of-fold metrics by race ---
    overall = outputs["metrics.csv"].query("group == 'Overall'")
    print(overall[["split", "model", "with_race", "auroc", "auroc_ci_lower", "auroc_ci_upper", "auprc",
                   "calibration_slope", "sensitivity", "ppv"]].round(3).to_string(index=False), flush=True)
    print(outputs["cv_metrics.csv"][["model", "with_race", "group", "cases", "auroc", "auprc", "sensitivity",
                                     "ppv"]].round(3).to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overwrite", action="store_true", help="Delete previous p09 outputs and rerun")
    args = parser.parse_args()

    if not (load_paths()["status_dir"] / "p07_success.txt").is_file():
        parser.error("p07 has not completed successfully; build the cohorts first")

    p09_hidden_hypoxemia_prediction(overwrite=args.overwrite)
    print("p09 completed successfully.", flush=True)

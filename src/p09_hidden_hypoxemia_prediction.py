"""
Aim 2: predict hidden hypoxemia (SpO2 >= 88% with SaO2 < 88%; Wong2021) at the bedside.

Positive class: hidden hypoxemia (1). Unit of analysis: one SpO2-SaO2 pair. Index time: the
ABG draw; every predictor is known before it.

Data
----
The primary cohort from p07 (every pair with the SpO2 <= 10 min before the ABG), all races,
restricted to a displayed SpO2 >= 88%: only those readings can be hidden hypoxemia, and the
question is whether such a reassuring reading can be trusted (Wong2021). Predictors are the columns whose role is `bedside`. Values from the ABG's own specimen
(`from_abg`), discharge codes (`after_abg`, e.g. COVID-19) and the outcomes are never
predictors. Splits are by patient (p07): development = train + validation, test held out.
The random split is the primary analysis; the temporal split (later years as test) is a
robustness check.

Models (literature/models.md)
------
prevalence           reference: every pair gets the development prevalence
spo2_only            logistic regression on SpO2 alone: the clinical baseline
logistic             logistic regression on every predictor (L2, sklearn's default): the
                     simple interpretable model
elastic_net          penalized logistic regression
random_forest        (SaO2Prediction2025)
xgboost              gradient boosting (best model in Sato2025)
xgboost_sao2         gradient boosting that predicts SaO2, turned into P(SaO2 < 88%)
                     (SaO2Prediction2025); learns from every pair's SaO2, not only the labels
Learned models other than the SpO2 baseline are fit without and with race as a predictor:
the planned sensitivity analysis. Linear models fill missing values with the development
median plus a missing-value indicator, then standardize; tree models use missing values
directly. All of it is fit inside each training fold. No class weights or resampling, so
probabilities stay calibrated.

Selection (development data only; test untouched until fixed)
---------
Every setting in GRIDS is scored by CV_FOLDS-fold cross-validation within development,
folds by patient; the setting with the best mean fold AUPRC is kept. Its out-of-fold
predictions set the threshold (the one that flags SENSITIVITY_TARGET of development cases).
The model is then refit on all of development. The selected model is the variant with the
best development AUPRC (excluding the reference and the SpO2 baseline).

Evaluation (test set, once)
----------
AUROC; AUPRC computed as average precision; Brier score; calibration slope, mean predicted
vs observed rate, calibration curve; confusion matrix, sensitivity, specificity and PPV at
the development threshold. 95% CIs by bootstrapping test patients (all of a patient's pairs
together). Overall and by race group.

Interpretation (random split)
--------------
- Logistic regression coefficients (log-odds per 1 SD of each predictor; White reference)
- Permutation importance of the selected model: the drop in test AUPRC when one predictor's
  values are shuffled
- Three test examples explained by the logistic model's per-predictor contributions: the
  most confident true positive, the most confident false positive, and the most missed case
- Error patterns: the selected model's true/false positives/negatives compared
- Race groups within development (out-of-fold), where there are more cases than in test

Outputs (prediction_dir from config/paths.yml; reads cohorts_dir)
-------
predictors.csv, tuning.csv, metrics.csv, test_predictions.parquet, development_by_race.csv,
coefficients.csv, permutation_importance.csv, example_explanations.csv, error_patterns.csv,
curves.png, calibration.png, run_settings.json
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
from sklearn.calibration import calibration_curve
from sklearn.dummy import DummyClassifier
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

# Threshold chosen in development so that this share of cases is flagged (reasoned: a
# screening tool should catch most cases; no paper fixes a target)
SENSITIVITY_TARGET: float = 0.80

CV_FOLDS: int = 5
N_BOOTSTRAP: int = 1000
PERMUTATION_REPEATS: int = 10
SEED: int = 5720
N_JOBS: int = int(os.environ.get("SLURM_CPUS_PER_TASK", "4"))

# Settings tried in development cross-validation (kept small: 1-6 per model)
BOOSTING_GRID: list[dict[str, object]] = [{"max_depth": depth, "learning_rate": rate}
                                          for depth, rate in product([3, 5], [0.03, 0.1])]
GRIDS: dict[str, list[dict[str, object]]] = {
    "prevalence": [{}],
    "spo2_only": [{}],
    "logistic": [{}],
    "elastic_net": [{"C": c, "l1_ratio": r} for c, r in product([0.01, 0.1, 1.0], [0.2, 0.8])],
    "random_forest": [{"min_samples_leaf": leaf, "max_features": features}
                      for leaf, features in product([5, 20, 50], ["sqrt", 0.3])],
    "xgboost": BOOSTING_GRID,
    "xgboost_sao2": BOOSTING_GRID,
}
REFERENCE_MODELS: frozenset[str] = frozenset({"prevalence", "spo2_only"})  # never "selected"
SAO2_MODELS: frozenset[str] = frozenset({"xgboost_sao2"})                   # trained on SaO2 itself

# Every model, and each learned model with all predictors also with race as a predictor
VARIANTS: list[tuple[str, bool]] = [("prevalence", False), ("spo2_only", False)] + [
    (name, with_race) for name in GRIDS if name not in REFERENCE_MODELS for with_race in (False, True)
]

EVALUATION_GROUPS: list[str] = ["Overall", *RACE_ORDER, UNKNOWN_RACE]

# Compared across true/false positives/negatives (those present in the table)
ERROR_PATTERN_NUMERIC: list[str] = ["spo2", "prev_sao2", "prev_error", "mean_arterial_pressure", "heart_rate",
                                    "temperature", "fio2", "hemoglobin", "age_at_abg"]
ERROR_PATTERN_FLAGS: list[str] = ["any_vasopressor", "invasive_ventilation", "female"]


# ==== DATA ====
def predictor_columns(dictionary: pd.DataFrame) -> list[str]:
    """ Every bedside column except race, which is added separately (with/without race). """
    bedside = dictionary.loc[dictionary["role"].eq("bedside"), "column"]
    return [column for column in bedside if column != "race_group"]


def model_columns(name: str, predictors: list[str]) -> list[str]:
    """ The references see SpO2 only (the prevalence model ignores it); the rest see all. """
    return ["spo2"] if name in REFERENCE_MODELS else predictors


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

    if name == "prevalence":
        return DummyClassifier(strategy="prior")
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


# ==== SELECTION IN DEVELOPMENT DATA ====
def patient_folds(development: pd.DataFrame) -> list[tuple[np.ndarray, np.ndarray]]:
    """ CV_FOLDS folds of development data by patient, keeping the share of cases similar. """
    splitter = StratifiedGroupKFold(n_splits=CV_FOLDS, shuffle=True, random_state=SEED)
    return list(splitter.split(development, development[OUTCOME].to_numpy(int), groups=development[pid]))


def out_of_fold(name: str, params: dict[str, object], X: pd.DataFrame, target: np.ndarray,
                folds: list[tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
    """ For every development pair, the prediction of a model fit on the other folds. """
    probability = np.empty(len(X))
    for train_rows, held_out in folds:
        model = make_model(name, params).fit(X.iloc[train_rows], target[train_rows])
        probability[held_out] = model.predict_proba(X.iloc[held_out])[:, 1]
    return probability


def tune(name: str, X: pd.DataFrame, target: np.ndarray, y: np.ndarray,
         folds: list[tuple[np.ndarray, np.ndarray]]) -> tuple[dict[str, object], np.ndarray, list[dict[str, object]]]:
    """ Score every setting in GRIDS[name] by cross-validated AUPRC on development data; keep
    the best mean over folds. Returns its settings, its out-of-fold predictions, and one row
    per setting tried (the fold spread is variability, not a CI for the test result). """
    best_params, best_p, best_score, tried = {}, None, -np.inf, []
    for params in GRIDS[name]:
        p = out_of_fold(name, params, X, target, folds)
        fold_auprc = [average_precision_score(y[held_out], p[held_out]) for _, held_out in folds]
        tried.append({"params": str(params), "cv_auprc_mean": np.mean(fold_auprc),
                      "cv_auprc_sd": np.std(fold_auprc), "cv_auroc": roc_auc_score(y, p)})
        if np.mean(fold_auprc) > best_score:
            best_params, best_p, best_score = params, p, np.mean(fold_auprc)
    return best_params, best_p, tried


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
    """ Every metric for one set of predictions, with the confusion matrix at `threshold`. """
    flagged = p >= threshold
    cases, non_cases = y == 1, y == 0
    can_calibrate = cases.any() and non_cases.any() and np.ptp(p) > 0  # not for a constant prediction
    return {
        **headline_metrics(y, p, threshold),
        "specificity": (~flagged[non_cases]).mean() if non_cases.any() else np.nan,
        "true_positives": int((flagged & cases).sum()), "false_positives": int((flagged & non_cases).sum()),
        "true_negatives": int((~flagged & non_cases).sum()), "false_negatives": int((~flagged & cases).sum()),
        "brier": brier_score_loss(y, p),
        "calibration_slope": calibration_slope(y, p) if can_calibrate else np.nan,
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


def evaluate(frame: pd.DataFrame, p: np.ndarray, threshold: float, rng: np.random.Generator,
             with_ci: bool = True) -> list[dict[str, object]]:
    """ Metrics, overall and for each race group, with patient-bootstrap CIs if `with_ci`. """
    rows = []
    for group in EVALUATION_GROUPS:
        keep = np.ones(len(frame), bool) if group == "Overall" else frame["race_group"].eq(group).to_numpy()
        y, patients = frame.loc[keep, OUTCOME].to_numpy(int), frame.loc[keep, pid].to_numpy()
        if not len(y):
            continue
        ci = bootstrap_ci(y, p[keep], patients, threshold, rng) if with_ci else {}
        rows.append({"group": group, "pairs": len(y), "patients": len(np.unique(patients)), "cases": int(y.sum()),
                     **point_metrics(y, p[keep], threshold), **ci})
    return rows


# ==== INTERPRETATION ====
def logistic_coefficients(model, feature_names: list[str]) -> pd.DataFrame:
    """ The logistic model's coefficients: change in log-odds per 1 SD of each predictor (SD
    and mean of the development data, after median imputation), and the matching odds ratio.
    `missingindicator_<x>` terms are 0/1 flags for a missing value. Race terms compare with
    White. """
    imputer, scaler, regression = model.steps[0][1], model.steps[1][1], model.steps[2][1]
    names = imputer.get_feature_names_out(feature_names)
    coefficient = regression.coef_[0]
    table = pd.DataFrame({"term": names, "coefficient_per_sd": coefficient, "odds_ratio_per_sd": np.exp(coefficient),
                          "development_mean": scaler.mean_, "development_sd": scaler.scale_})
    intercept = pd.DataFrame({"term": ["intercept"], "coefficient_per_sd": regression.intercept_})
    return pd.concat([intercept, table.sort_values("coefficient_per_sd", key=abs, ascending=False)], ignore_index=True)


def linear_contributions(model, X_row: pd.DataFrame) -> pd.DataFrame:
    """ Each term's contribution to one prediction of the logistic model, in log-odds:
    coefficient x standardized value. They add up (with the intercept) to the prediction's
    log-odds, so they explain this prediction exactly; they do not show causes. """
    imputer, scaler, regression = model.steps[0][1], model.steps[1][1], model.steps[2][1]
    standardized = scaler.transform(imputer.transform(X_row))[0]
    names = imputer.get_feature_names_out(list(X_row.columns))
    raw = imputer.transform(X_row)[0]
    return pd.DataFrame({"term": names, "value": raw, "contribution_log_odds": standardized * regression.coef_[0]})


def pick_examples(y: np.ndarray, p: np.ndarray, threshold: float) -> dict[str, int]:
    """ Row positions of contrasting test examples: the most confident true positive, the
    most confident false positive, and the case the model scored lowest (most missed). """
    flagged = p >= threshold
    candidates = {"most confident true positive": np.where(flagged & (y == 1))[0],
                  "most confident false positive": np.where(flagged & (y == 0))[0]}
    examples = {label: int(rows[np.argmax(p[rows])]) for label, rows in candidates.items() if len(rows)}
    missed = np.where(~flagged & (y == 1))[0]
    if len(missed):
        examples["most missed case (false negative)"] = int(missed[np.argmin(p[missed])])
    return examples


def explain_examples(test: pd.DataFrame, X_test: pd.DataFrame, model, threshold: float,
                     top: int = 8) -> pd.DataFrame:
    """ The examples of `pick_examples`, each with its largest logistic contributions. """
    y, p = test[OUTCOME].to_numpy(int), model.predict_proba(X_test)[:, 1]
    rows = []
    for label, position in pick_examples(y, p, threshold).items():
        contributions = linear_contributions(model, X_test.iloc[[position]])
        contributions = contributions.reindex(contributions["contribution_log_odds"].abs()
                                              .sort_values(ascending=False).index).head(top)
        rows.append(contributions.assign(example=label, observed=int(y[position]), predicted_probability=p[position],
                                         threshold=threshold, spo2=test["spo2"].iloc[position],
                                         sao2=test["sao2"].iloc[position] if "sao2" in test else np.nan))
    columns = ["example", "observed", "predicted_probability", "threshold", "spo2", "sao2", "term", "value",
               "contribution_log_odds"]
    return pd.concat(rows, ignore_index=True)[columns] if rows else pd.DataFrame(columns=columns)


def permutation_importance(model, X: pd.DataFrame, y: np.ndarray, rng: np.random.Generator) -> pd.DataFrame:
    """ For each predictor, the drop in AUPRC when its values are shuffled across pairs
    (mean and SD over PERMUTATION_REPEATS). Size only: it does not show direction or cause,
    and correlated predictors share credit (shuffling one leaves its partner intact). """
    baseline = average_precision_score(y, model.predict_proba(X)[:, 1])
    rows = []
    for column in X.columns:
        drops = []
        for _ in range(PERMUTATION_REPEATS):
            shuffled = X.copy()
            shuffled[column] = rng.permutation(shuffled[column].to_numpy())
            drops.append(baseline - average_precision_score(y, model.predict_proba(shuffled)[:, 1]))
        rows.append({"predictor": column, "auprc_drop_mean": np.mean(drops), "auprc_drop_sd": np.std(drops)})
    return pd.DataFrame(rows).sort_values("auprc_drop_mean", ascending=False, ignore_index=True)


def error_patterns(test: pd.DataFrame, p: np.ndarray, threshold: float) -> pd.DataFrame:
    """ True/false positives/negatives compared: counts, medians of key measurements, and
    shares of key 0/1 flags and of Black patients. """
    flagged, case = p >= threshold, test[OUTCOME].eq(1).to_numpy()
    outcome = np.select([flagged & case, ~flagged & case, flagged & ~case], ["true positive", "false negative",
                                                                             "false positive"], "true negative")
    numeric = [c for c in ERROR_PATTERN_NUMERIC if c in test]
    flags = [c for c in ERROR_PATTERN_FLAGS if c in test]
    grouped = test.assign(result=outcome, black=test["race_group"].eq("Black").astype(float)).groupby("result")

    table = grouped.size().rename("pairs").to_frame()
    table = table.join(grouped[numeric].median().add_prefix("median_"))
    table = table.join(grouped[[*flags, "black"]].mean().mul(100).round(1).add_suffix("_pct"))
    order = ["true positive", "false negative", "false positive", "true negative"]
    return table.reindex([o for o in order if o in table.index]).reset_index()


# ==== FIGURES ====
def plot_curves(predictions: pd.DataFrame) -> plt.Figure:
    """ ROC and precision-recall curves on the random split's test set, models without race. """
    shown = predictions.loc[predictions["split"].eq("random") & ~predictions["with_race"]]
    fig, (roc_ax, pr_ax) = plt.subplots(1, 2, figsize=(12, 5), facecolor=plot_style.SURFACE)

    prevalence = shown[OUTCOME].mean()
    for color, (model, rows) in zip(plot_style.SERIES, shown.groupby("model", sort=False)):
        y, p = rows[OUTCOME].to_numpy(int), rows["probability"].to_numpy()
        if model == "prevalence":
            # A constant prediction: the chance diagonal (ROC) and a flat line at the prevalence (PR)
            roc_ax.plot([0, 1], [0, 1], color=color, linestyle="--", linewidth=1, label=f"{model} (0.50)")
            pr_ax.plot([0, 1], [prevalence, prevalence], color=color, linestyle="--", linewidth=1,
                       label=f"{model} ({prevalence:.2f})")
            continue
        fpr, tpr, _ = roc_curve(y, p)
        precision, recall, _ = precision_recall_curve(y, p)
        roc_ax.plot(fpr, tpr, color=color, label=f"{model} ({roc_auc_score(y, p):.2f})")
        pr_ax.plot(recall, precision, color=color, label=f"{model} ({average_precision_score(y, p):.2f})")

    pairs = len(shown) // shown["model"].nunique()
    subtitle = f"Test set, random split, models without race; {pairs:,} pairs, prevalence {prevalence:.1%}"
    for ax, x_label, y_label, title in ((roc_ax, "False positive rate", "Sensitivity", "ROC (AUROC)"),
                                        (pr_ax, "Sensitivity (recall)", "PPV (precision)",
                                         "Precision-recall (average precision)")):
        ax.set_xlabel(x_label)
        ax.set_ylabel(y_label)
        plot_style.style_axes(ax, grid="both", value_axis=None)
        plot_style.set_titles(ax, title, subtitle)
        ax.legend(loc="lower right" if ax is roc_ax else "upper right", frameon=False, fontsize=9,
                  labelcolor=plot_style.TEXT_SECONDARY)
    fig.tight_layout()
    return fig


def plot_calibration(predictions: pd.DataFrame, shown_models: list[str]) -> plt.Figure:
    """ Calibration curves on the random split's test set: observed rate against mean
    predicted probability in 10 bins of equal size, models without race. """
    test = predictions.loc[predictions["split"].eq("random") & ~predictions["with_race"]]
    fig, ax = plot_style.new_figure(width=7, height=6)

    upper = 0.0
    for color, model in zip(plot_style.SERIES, shown_models):
        rows = test.loc[test["model"].eq(model)]
        observed, predicted = calibration_curve(rows[OUTCOME], rows["probability"], n_bins=10, strategy="quantile")
        ax.plot(predicted, observed, marker="o", color=color,
                label=f"{model} (Brier {brier_score_loss(rows[OUTCOME], rows['probability']):.4f})")
        upper = max(upper, predicted.max(), observed.max())

    ax.plot([0, upper], [0, upper], color=plot_style.BASELINE, linewidth=1, linestyle="--")
    ax.set_xlabel("Mean predicted probability (per bin)")
    ax.set_ylabel("Observed rate of hidden hypoxemia (per bin)")
    plot_style.style_axes(ax, grid="both", value_axis=None)
    plot_style.set_titles(ax, "Calibration (test set, random split)",
                          "10 bins of equal size; on the dashed line, predictions match observed rates")
    ax.legend(loc="upper left", frameon=False, fontsize=9, labelcolor=plot_style.TEXT_SECONDARY)
    fig.tight_layout()
    return fig


# ==== PIPELINE ====
PREDICTION_COLUMNS: list[str] = [pid, "hadm_id", "specimen_id", "race_group", OUTCOME]


def run_prediction(table: pd.DataFrame, dictionary: pd.DataFrame) -> tuple[dict[str, pd.DataFrame], dict[str, plt.Figure]]:
    """ Every p09 output table (keyed by file name) and figure. """
    rng = np.random.default_rng(SEED)

    # Only a reassuring reading (SpO2 >= 88%) can be hidden hypoxemia, and whether such a
    # reading can be trusted is the question (Wong2021 used the same restriction)
    primary = table.loc[table["primary_cohort"].eq(1)]
    cohort = primary.loc[primary["spo2"].ge(HIDDEN_HYPOXEMIA_SPO2_MIN)].reset_index(drop=True)
    print(f"Cohort: {len(cohort):,} of {len(primary):,} primary pairs have SpO2 >= {HIDDEN_HYPOXEMIA_SPO2_MIN:g}% "
          f"({cohort[pid].nunique():,} patients, {int(cohort[OUTCOME].sum()):,} cases)", flush=True)
    predictors = predictor_columns(dictionary)

    tuning_rows, metric_rows, development_rows, prediction_frames = [], [], [], []
    fitted = {}  # random split: (model, with_race) -> (fitted model, threshold, development AUPRC)
    for split_name, split_column in SPLITS.items():
        development = cohort.loc[cohort[split_column].isin(["train", "validation"])].reset_index(drop=True)
        test = cohort.loc[cohort[split_column].eq("test")].reset_index(drop=True)
        folds = patient_folds(development)
        y_dev = development[OUTCOME].to_numpy(int)

        for name, with_race in VARIANTS:
            print(f"{split_name}: {name}{' with race' if with_race else ''}", flush=True)
            columns = model_columns(name, predictors)
            X_dev, X_test = design_matrix(development, columns, with_race), design_matrix(test, columns, with_race)
            labels = {"split": split_name, "model": name, "with_race": with_race}

            # --- 1. Select settings and threshold in development (cross-validation by patient) ---
            params, p_dev, tried = tune(name, X_dev, training_target(name, development), y_dev, folds)
            threshold = threshold_for_sensitivity(y_dev, p_dev, SENSITIVITY_TARGET)
            tuning_rows += [{**labels, **row, "chosen": row["params"] == str(params)} for row in tried]
            development_auprc = average_precision_score(y_dev, p_dev)
            if split_name == "random":
                development_rows += [{**labels, "threshold": threshold, **row}
                                     for row in evaluate(development, p_dev, threshold, rng, with_ci=False)]

            # --- 2. Refit on all development data; evaluate once on test ---
            model = make_model(name, params).fit(X_dev, training_target(name, development))
            p_test = model.predict_proba(X_test)[:, 1]
            metric_rows += [{**labels, "params": str(params), "threshold": threshold,
                             "development_auprc": development_auprc, **row}
                            for row in evaluate(test, p_test, threshold, rng)]
            prediction_frames.append(test[PREDICTION_COLUMNS].assign(**labels, probability=p_test))
            if split_name == "random":
                fitted[(name, with_race)] = (model, threshold, development_auprc)

    # --- 3. Selected model: best development AUPRC among the learned models (random split) ---
    selected = max((key for key in fitted if key[0] not in REFERENCE_MODELS), key=lambda key: fitted[key][2])
    metrics = pd.DataFrame(metric_rows)
    metrics["selected"] = (metrics["split"].eq("random") & metrics["model"].eq(selected[0])
                           & metrics["with_race"].eq(selected[1]))

    # --- 4. Interpretation on the random split's test set ---
    test = cohort.loc[cohort["random_split"].eq("test")].reset_index(drop=True)
    y_test = test[OUTCOME].to_numpy(int)
    logistic, logistic_threshold, _ = fitted[("logistic", False)]
    X_test_logistic = design_matrix(test, predictors, with_race=False)
    selected_model, selected_threshold, _ = fitted[selected]
    X_test_selected = design_matrix(test, model_columns(selected[0], predictors), selected[1])
    p_selected = selected_model.predict_proba(X_test_selected)[:, 1]

    predictions = pd.concat(prediction_frames, ignore_index=True)
    missing = cohort[predictors].isna().mean().mul(100).round(2)
    outputs = {
        "predictors.csv": pd.DataFrame({"predictor": predictors, "missing_pct": missing.to_numpy()}),
        "tuning.csv": pd.DataFrame(tuning_rows),
        "metrics.csv": metrics,
        "test_predictions.parquet": predictions,
        "development_by_race.csv": pd.DataFrame(development_rows),
        "coefficients.csv": logistic_coefficients(logistic, list(X_test_logistic.columns)),
        "permutation_importance.csv": permutation_importance(selected_model, X_test_selected, y_test, rng)
            .assign(model=selected[0], with_race=selected[1]),
        "example_explanations.csv": explain_examples(test, X_test_logistic, logistic, logistic_threshold),
        "error_patterns.csv": error_patterns(test, p_selected, selected_threshold)
            .assign(model=selected[0], with_race=selected[1]),
    }
    figures = {"curves.png": plot_curves(predictions),
               "calibration.png": plot_calibration(predictions, ["spo2_only", "logistic", selected[0]])}
    return outputs, figures


def p09_hidden_hypoxemia_prediction(overwrite: bool = False) -> None:
    """ Select, fit and evaluate every model and explain the results, skipped when run on
    the same code and inputs. `overwrite=True` deletes all previous p09 outputs first. """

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

    # --- Models and interpretation ---
    outputs, figures = run_prediction(load_df(files=str(cohorts_dir / "analysis_table.parquet")),
                                      load_df(files=str(cohorts_dir / "column_dictionary.csv")))

    # --- Write (run settings last: marks completion) ---
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, frame in outputs.items():
        write_df(df=frame, write_fp=str(out_dir / name))
    for name, figure in figures.items():
        figure.savefig(out_dir / name, dpi=150)
        plt.close(figure)
    save_fingerprint(settings_fp, current)

    # --- Report: overall test metrics, then development results by race ---
    metrics = outputs["metrics.csv"]
    print(metrics.query("group == 'Overall'")[[
        "split", "model", "with_race", "selected", "development_auprc", "auroc", "auroc_ci_lower", "auroc_ci_upper",
        "auprc", "auprc_ci_lower", "auprc_ci_upper", "brier", "calibration_slope", "sensitivity", "specificity",
        "ppv", "true_positives", "false_positives", "false_negatives", "true_negatives"]].round(3).to_string(index=False),
          flush=True)
    print(outputs["development_by_race.csv"][["model", "with_race", "group", "cases", "auroc", "auprc",
                                              "sensitivity", "ppv"]].round(3).to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overwrite", action="store_true", help="Delete previous p09 outputs and rerun")
    args = parser.parse_args()

    if not (load_paths()["status_dir"] / "p07_success.txt").is_file():
        parser.error("p07 has not completed successfully; build the cohorts first")

    p09_hidden_hypoxemia_prediction(overwrite=args.overwrite)
    print("p09 completed successfully.", flush=True)

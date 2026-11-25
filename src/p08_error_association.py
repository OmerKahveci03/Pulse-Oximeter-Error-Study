"""
Aim 1: how clinical variables, race above all, relate to pulse oximeter error (SpO2 - SaO2).

Analyses (literature/models.md)
--------
1. Bland-Altman by race: mean bias and 95% limits of agreement, using the repeated-measures
   method for several pairs per patient (BlandAltman2007).
2. Hidden hypoxemia rate by race (Wong2021). Wilson 95% CIs on the Wong cohort, where each
   admission contributes one pair; plain counts on the primary cohort.
3. Error models, race (reference White) plus covariates:
   - linear regression: the naive baseline, treating pairs as independent
   - linear mixed model, random intercept per patient: the main model (BlandAltman2007)
   - GEE, exchangeable correlation within patient: population-averaged check
4. Hidden hypoxemia model: GEE logistic regression (odds ratios), linking Aim 1 to Aim 2.
   statsmodels has no frequentist mixed logistic model; GEE handles the repeated pairs.
5. Device noise by race: spread of the mixed model's residuals per race group, compared with
   a Brown-Forsythe test (Valbuena2022 reported more noise, not only bias, in Black patients).
6. COVID check: hidden hypoxemia by anchor_year_group with and without a COVID-19 admission
   (p07's covid_admission), which explains its rise in 2020-2022.

Covariates are the published candidates in CANDIDATE_COVARIATES that are missing in at most
30% of the primary cohort (Mettler2024's rule). pO2 is left out on purpose: it nearly
determines SaO2, so adjusting for it would remove the error being studied.

Cohorts (from p07's flags, race known)
-------
primary                  every pair with the SpO2 <= 10 min before the ABG
wong                     sensitivity: first pair per admission, SpO2 <= 5 min (Wong2021)
primary_without_covid    sensitivity: the primary cohort without COVID-19 admissions, which
                         hold over a quarter of the hidden hypoxemia cases (Fawzy2022)
Missing covariates: complete cases; the primary cohort is also fit with missing-value
indicators (Wong2021) as a sensitivity analysis.

Outputs (association_dir from config/paths.yml; reads cohorts_dir)
-------
covariates.csv, fit_sizes.csv (pairs, cases and COVID pairs each fit kept), bland_altman.csv,
bland_altman.png, hidden_hypoxemia_rates.csv, coefficients.csv, residual_spread_by_race.csv,
covid_check.csv, run_settings.json
"""

from __future__ import annotations

import argparse
import re
import warnings
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf
from scipy import stats
from statsmodels.stats.proportion import proportion_confint
from statsmodels.tools.sm_exceptions import ConvergenceWarning

from consts import pid
from data_utilities.Analysis import plot_style
from data_utilities.FileHandling.io import load_df, write_df
from p07_build_cohorts import RACE_ORDER
from pipeline_utils import delete, fingerprint, is_current, save_fingerprint
from project_config import load_paths


# ==== SETTINGS ====
REFERENCE_RACE: str = "White"
Z_95: float = 1.96

# Published covariate candidates and their evidence (literature/clinical_variables.md)
CANDIDATE_COVARIATES: dict[str, str] = {
    "age_at_abg": "Martins2024, Sato2025",
    "female": "Martins2024, Sato2025",
    "bmi": "Sato2025",
    "heart_rate": "Martins2024, Sato2025",
    "respiratory_rate": "Mettler2024, Martins2024, Sato2025",
    "mean_arterial_pressure": "Martins2024, Sato2025",
    "temperature": "Martins2024, Sato2025",
    "fio2": "Gottlieb2022",
    "hemoglobin": "Mettler2024, Martins2024",
    "creatinine": "Mettler2024, Martins2024",
    "lactate": "Martins2024",
    "albumin": "Martins2024",
    "bilirubin_total": "narrative reviews",
    "pco2": "Mettler2024",
    "ph": "Mettler2024",
    "any_vasopressor": "Sato2025",
    "invasive_ventilation": "Sato2025",
    "covid_admission": "Fawzy2022",
}

# Mettler2024 kept covariates missing in less than 30% of records
MAX_COVARIATE_MISSING_PCT: float = 30

RACE_TERM = f"C(race_group, Treatment(reference='{REFERENCE_RACE}'))"


# ==== DESCRIPTIVE ====
def bland_altman_repeated(error: pd.Series, patient: pd.Series) -> dict[str, float]:
    """ Bias and 95% limits of agreement when patients contribute different numbers of pairs
    (BlandAltman2007, "true value varies"). The spread of the error is split into a
    between-patient and a within-patient variance with a one-way ANOVA on patient. """

    # --- One-way ANOVA of the error on patient ---
    by_patient = pd.Series(error.to_numpy()).groupby(patient.to_numpy())
    sizes, means = by_patient.size(), by_patient.mean()
    n, k = len(error), len(sizes)
    bias = error.mean()

    within_ss = ((error.to_numpy() - by_patient.transform("mean").to_numpy()) ** 2).sum()
    between_ss = (sizes * (means - bias) ** 2).sum()
    within_ms = within_ss / (n - k) if n > k else 0.0
    between_ms = between_ss / (k - 1) if k > 1 else 0.0

    # --- Variance components (between-patient variance floored at 0) ---
    divisor = (n ** 2 - (sizes ** 2).sum()) / ((k - 1) * n) if k > 1 else 1.0
    between_var = max((between_ms - within_ms) / divisor, 0.0)
    sd_total = np.sqrt(between_var + within_ms)

    return {"pairs": n, "patients": k, "bias": bias,
            "sd_between_patient": np.sqrt(between_var), "sd_within_patient": np.sqrt(within_ms),
            "sd_total": sd_total,
            "loa_lower": bias - Z_95 * sd_total, "loa_upper": bias + Z_95 * sd_total}


def _race_groups(cohort: pd.DataFrame) -> list[tuple[str, pd.DataFrame]]:
    """ Overall, then each race group in RACE_ORDER. """
    return [("Overall", cohort), *[(race, cohort.loc[cohort["race_group"].eq(race)]) for race in RACE_ORDER]]


def bland_altman_by_race(cohorts: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = [{"cohort": name, "race_group": race, **bland_altman_repeated(group["error"], group[pid])}
            for name, cohort in cohorts.items()
            for race, group in _race_groups(cohort) if len(group)]
    return pd.DataFrame(rows)


def plot_bland_altman(agreement: pd.DataFrame) -> plt.Figure:
    """ Bias with its 95% limits of agreement for each race group, primary cohort. """
    rows = agreement.loc[agreement["cohort"].eq("primary") & agreement["race_group"].ne("Overall")]
    overall = agreement.loc[agreement["cohort"].eq("primary") & agreement["race_group"].eq("Overall")].iloc[0]

    fig, ax = plot_style.new_figure(width=8, height=5)
    x = np.arange(len(rows))
    ax.errorbar(x, rows["bias"], yerr=[rows["bias"] - rows["loa_lower"], rows["loa_upper"] - rows["bias"]],
                fmt="o", color=plot_style.ACCENT, ecolor=plot_style.ACCENT, capsize=6, markersize=7)
    ax.axhline(0, color=plot_style.BASELINE, linewidth=1)
    ax.axhline(overall["bias"], color=plot_style.TEXT_MUTED, linewidth=1, linestyle="--")

    ax.set_xticks(x, [f"{race}\n{pairs:,} pairs" for race, pairs in zip(rows["race_group"], rows["pairs"])])
    ax.set_ylabel("SpO2 - SaO2 (percentage points)")
    plot_style.style_axes(ax)
    plot_style.set_titles(ax, "Pulse oximeter bias by race",
                          f"Mean bias with 95% limits of agreement; dashed line: overall bias "
                          f"{overall['bias']:.2f}")
    fig.tight_layout()
    return fig


def hidden_hypoxemia_rates(cohorts: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """ Cases and rate per race group. Wilson CIs only for the Wong cohort, whose pairs are
    independent (one per admission); CIs on repeated pairs would be too narrow. """
    rows = []
    for name in ("wong", "primary"):
        for race, group in _race_groups(cohorts[name]):
            cases, pairs = int(group["hidden_hypoxemia"].sum()), len(group)
            low, high = proportion_confint(cases, pairs, method="wilson") if name == "wong" and pairs else (np.nan, np.nan)
            rows.append({"cohort": name, "race_group": race, "pairs": pairs, "cases": cases,
                         "rate_pct": 100 * cases / pairs if pairs else np.nan,
                         "ci_lower_pct": 100 * low, "ci_upper_pct": 100 * high})
    return pd.DataFrame(rows)


# ==== COVARIATES ====
def select_covariates(primary: pd.DataFrame) -> pd.DataFrame:
    """ Every candidate with its missingness in the primary cohort and whether it is used. """
    missing_pct = primary[list(CANDIDATE_COVARIATES)].isna().mean() * 100
    return pd.DataFrame({"covariate": list(CANDIDATE_COVARIATES),
                         "evidence": list(CANDIDATE_COVARIATES.values()),
                         "missing_pct": missing_pct.round(2).to_numpy(),
                         "included": (missing_pct <= MAX_COVARIATE_MISSING_PCT).astype(int).to_numpy()})


def model_frame(cohort: pd.DataFrame,
                covariates: list[str],
                missing_indicators: bool) -> tuple[pd.DataFrame, list[str]]:
    """ The rows and covariate terms a model is fit on.

    Complete cases drop every pair with a missing covariate. With `missing_indicators`, a
    missing value is filled with the cohort median and flagged by a `<covariate>_missing`
    0/1 term instead (Wong2021). """

    columns = [pid, "race_group", "error", "hidden_hypoxemia", *covariates]
    frame = cohort[columns].copy()
    terms = list(covariates)

    if missing_indicators:
        for column in covariates:
            missing = frame[column].isna()
            if missing.any():
                frame[f"{column}_missing"] = missing.astype(float)
                frame[column] = frame[column].fillna(frame[column].median())
                terms.append(f"{column}_missing")
    else:
        frame = frame.dropna(subset=covariates)

    # Nullable 0/1 columns and text ids as plain types for statsmodels
    frame[[*terms, "error", "hidden_hypoxemia"]] = frame[[*terms, "error", "hidden_hypoxemia"]].astype(float)
    frame["race_group"] = frame["race_group"].astype(str)

    # A term with a single value can't be estimated (covid_admission in the cohort without COVID)
    terms = [term for term in terms if frame[term].nunique() > 1]
    return frame.reset_index(drop=True), terms


# ==== MODELS ====
def _tidy_term(term: str) -> str:
    """ "C(race_group, Treatment(reference='White'))[T.Black]" -> "race: Black". """
    return re.sub(r"^C\(race_group.*\)\[T\.(.+)\]$", r"race: \1", term)


def _coefficients(params: pd.Series, conf_int: pd.DataFrame, pvalues: pd.Series, exponentiate: bool = False) -> pd.DataFrame:
    """ One row per term: estimate, 95% CI and p-value (odds ratios when `exponentiate`). """
    table = pd.DataFrame({"estimate": params, "ci_lower": conf_int.iloc[:, 0], "ci_upper": conf_int.iloc[:, 1],
                          "p_value": pvalues}).loc[params.index]
    if exponentiate:
        table[["estimate", "ci_lower", "ci_upper"]] = np.exp(table[["estimate", "ci_lower", "ci_upper"]])
    return table.rename(index=_tidy_term).rename_axis("term").reset_index()


def fit_models(frame: pd.DataFrame, terms: list[str]) -> tuple[pd.DataFrame, object]:
    """ The three error models and the hidden hypoxemia model on one model frame. Returns
    every coefficient and the fitted mixed model (its residuals measure device noise). """
    predictors = f"{RACE_TERM} + " + " + ".join(terms)
    groups = frame[pid]

    # --- Linear regression: the naive baseline ---
    ols = smf.ols(f"error ~ {predictors}", data=frame).fit()

    # --- Linear mixed model: random intercept per patient ---
    # With about one pair per patient (the Wong cohort) the patient variance is barely
    # identifiable and statsmodels warns; the warning is kept with the coefficients
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ConvergenceWarning)
        # statsmodels' default optimizer: lbfgs stopped at a zero patient variance on the real data
        mixed = smf.mixedlm(f"error ~ {predictors}", data=frame, groups=groups).fit(reml=True)
    mixed_warning = "; ".join(sorted({str(w.message) for w in caught if issubclass(w.category, ConvergenceWarning)}))
    fixed = mixed.fe_params.index

    # --- GEE: population-averaged, exchangeable correlation within patient ---
    gee = smf.gee(f"error ~ {predictors}", groups=groups, data=frame,
                  cov_struct=sm.cov_struct.Exchangeable(), family=sm.families.Gaussian()).fit()

    # --- GEE logistic on hidden hypoxemia: odds ratios ---
    gee_logit = smf.gee(f"hidden_hypoxemia ~ {predictors}", groups=groups, data=frame,
                        cov_struct=sm.cov_struct.Exchangeable(), family=sm.families.Binomial()).fit()

    fits = [
        ("linear_regression", "points", _coefficients(ols.params, ols.conf_int(), ols.pvalues)),
        ("mixed_model", "points", _coefficients(mixed.fe_params, mixed.conf_int().loc[fixed], mixed.pvalues.loc[fixed])),
        ("gee", "points", _coefficients(gee.params, gee.conf_int(), gee.pvalues)),
        ("gee_logistic", "odds ratio", _coefficients(gee_logit.params, gee_logit.conf_int(), gee_logit.pvalues,
                                                     exponentiate=True)),
    ]
    coefficients = pd.concat([table.assign(model=model, scale=scale) for model, scale, table in fits], ignore_index=True)

    # Random-intercept and residual SDs of the mixed model, as extra rows
    variance = pd.DataFrame({"term": ["sd_patient", "sd_residual"],
                             "estimate": [np.sqrt(mixed.cov_re.iloc[0, 0]), np.sqrt(mixed.scale)],
                             "model": "mixed_model", "scale": "points"})
    coefficients = pd.concat([coefficients, variance], ignore_index=True)
    coefficients["fit_warning"] = np.where(coefficients["model"].eq("mixed_model"), mixed_warning, "")
    return coefficients, mixed


def residual_spread_by_race(frame: pd.DataFrame, mixed) -> pd.DataFrame:
    """ SD of the mixed model's residuals (the error left after the covariates and each
    patient's own offset) per race group, and a Brown-Forsythe test that they are equal. """
    residuals = pd.Series(np.asarray(mixed.resid), index=frame.index)
    groups = [(race, residuals[frame["race_group"].eq(race)]) for race in RACE_ORDER]
    groups = [(race, values) for race, values in groups if len(values) > 1]

    statistic, p_value = stats.levene(*[values for _, values in groups], center="median")
    rows = [{"race_group": race, "pairs": len(values), "residual_sd": values.std()} for race, values in groups]
    rows.append({"race_group": "Brown-Forsythe test", "statistic": statistic, "p_value": p_value})
    return pd.DataFrame(rows)


# ==== COVID CHECK ====
def covid_check(table: pd.DataFrame) -> pd.DataFrame:
    """ Hidden hypoxemia in the primary cohort by anchor_year_group, split by whether the
    admission has a COVID-19 diagnosis. """
    counts = table.loc[table["primary_cohort"].eq(1)]\
        .groupby(["anchor_year_group", "covid_admission"])\
        .agg(pairs=(pid, "size"), patients=(pid, "nunique"), cases=("hidden_hypoxemia", "sum"))\
        .reset_index()
    counts["rate_pct"] = (100 * counts["cases"] / counts["pairs"]).round(2)
    return counts


# ==== PIPELINE ====
def analysis_cohorts(table: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """ The cohorts in the module docstring, each restricted to known race (race comparisons
    need it). """
    known = table.loc[table["race_known"].eq(1)]
    primary = known.loc[known["primary_cohort"].eq(1)]
    return {"primary": primary,
            "wong": known.loc[known["wong_cohort"].eq(1)],
            "primary_without_covid": primary.loc[primary["covid_admission"].eq(0)]}


def fit_size(frame: pd.DataFrame, cohort: str, analysis: str) -> dict[str, object]:
    """ What one model fit kept: pairs, patients, cases, and COVID-19 pairs and cases.
    Comparing complete cases with missing indicators shows which pairs complete cases drop. """
    covid = frame["covid_admission"].eq(1)
    return {"cohort": cohort, "analysis": analysis, "pairs": len(frame), "patients": frame[pid].nunique(),
            "cases": int(frame["hidden_hypoxemia"].sum()),
            "covid_pairs": int(covid.sum()), "covid_cases": int(frame.loc[covid, "hidden_hypoxemia"].sum())}


def run_association(table: pd.DataFrame) -> tuple[dict[str, pd.DataFrame], plt.Figure]:
    """ Every p08 output table (keyed by file name) and the Bland-Altman figure. """
    cohorts = analysis_cohorts(table)

    # --- 1-2. Descriptive ---
    agreement = bland_altman_by_race(cohorts)
    rates = hidden_hypoxemia_rates(cohorts)

    # --- 3-5. Models: same covariates in every cohort, chosen on the primary cohort ---
    covariates = select_covariates(cohorts["primary"])
    used = covariates.loc[covariates["included"].eq(1), "covariate"].tolist()

    fits = [(name, "complete_case", False) for name in cohorts] + [("primary", "missing_indicators", True)]
    coefficient_tables, sizes, spread = [], [], None
    for name, analysis, indicators in fits:
        frame, terms = model_frame(cohorts[name], used, missing_indicators=indicators)
        sizes.append(fit_size(frame, name, analysis))
        print(f"Fitting {name} ({analysis}): {len(frame):,} pairs, {frame[pid].nunique():,} patients", flush=True)

        coefficients, mixed = fit_models(frame, terms)
        coefficient_tables.append(coefficients.assign(cohort=name, analysis=analysis,
                                                      pairs=len(frame), patients=frame[pid].nunique()))
        if name == "primary" and analysis == "complete_case":
            spread = residual_spread_by_race(frame, mixed)

    first = ["cohort", "analysis", "model", "scale", "term"]
    coefficients = pd.concat(coefficient_tables, ignore_index=True)
    coefficients = coefficients[[*first, *[c for c in coefficients.columns if c not in first]]]

    outputs = {"covariates.csv": covariates,
               "fit_sizes.csv": pd.DataFrame(sizes),
               "bland_altman.csv": agreement,
               "hidden_hypoxemia_rates.csv": rates,
               "coefficients.csv": coefficients,
               "residual_spread_by_race.csv": spread,
               "covid_check.csv": covid_check(table)}
    return outputs, plot_bland_altman(agreement)


def p08_error_association(overwrite: bool = False) -> None:
    """ Run every Aim 1 analysis, skipped when run on the same inputs.
    `overwrite=True` deletes all previous p08 outputs first. """

    # --- Paths (every directory comes from config/paths.yml) ---
    all_paths: dict[str, Path] = load_paths()
    cohorts_dir: Path = all_paths["cohorts_dir"]
    out_dir: Path = all_paths["association_dir"]
    settings_fp: Path = out_dir / "run_settings.json"

    if overwrite and out_dir.exists():
        delete(out_dir)

    # --- Skip when run on the same code and inputs ---
    current = fingerprint(hashed=[Path(__file__)], inputs=[cohorts_dir / "analysis_table.parquet"])
    if is_current(settings_fp, current):
        print(f"Aim 1 skipped, current: {out_dir}", flush=True)
        return
    if out_dir.exists():
        print("Rerunning: p08's code or its inputs changed", flush=True)
        delete(out_dir)

    # --- Analyses ---
    outputs, figure = run_association(load_df(files=str(cohorts_dir / "analysis_table.parquet")))

    # --- Write (run settings last: marks completion) ---
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, frame in outputs.items():
        write_df(df=frame, write_fp=str(out_dir / name))
    figure.savefig(out_dir / "bland_altman.png", dpi=150)
    plt.close(figure)
    save_fingerprint(settings_fp, current)

    # --- Report ---
    race_rows = outputs["coefficients.csv"]["term"].str.startswith("race:")
    print(outputs["fit_sizes.csv"].to_string(index=False), flush=True)
    print(outputs["bland_altman.csv"].query("cohort == 'primary'").round(2).to_string(index=False), flush=True)
    print(outputs["coefficients.csv"].loc[race_rows].round(3).to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overwrite", action="store_true", help="Delete previous p08 outputs and rerun")
    args = parser.parse_args()

    if not (load_paths()["status_dir"] / "p07_success.txt").is_file():
        parser.error("p07 has not completed successfully; build the cohorts first")

    p08_error_association(overwrite=args.overwrite)
    print("p08 completed successfully.", flush=True)

"""
Define the analysis cohorts and the patient-level splits on the p06 analysis table.

Cohorts (0/1 columns; filter on them downstream)
-------
primary_cohort     every pair with the SpO2 at most PRIMARY_WINDOW_MINS (10) minutes before
                   the ABG (Sjoding2020, Valbuena2022, Fawzy2022, Sato2025). The main cohort
                   for both aims; repeated pairs per patient are handled in the models
wong_cohort        the first pair of each admission with an SpO2 >= 88% at most WONG_WINDOW_MINS
                   (5) minutes before the ABG, as Wong2021 defined it. Sensitivity analysis
race_known         race_group is not "Unknown". Required for every comparison between race
                   groups; Unknown is not a group (Wong2021, Sjoding2020)

COVID-19
--------
covid_admission    1 if the admission has a COVID-19 diagnosis (ICD-10 U07.1). About 2% of
                   patients but over a quarter of hidden hypoxemia cases (Fawzy2022).
                   Diagnosis codes are assigned at discharge, after the ABG, so its role is
                   `after_abg`: an Aim 1 covariate and a split stratum, never an Aim 2 predictor

Splits (one per patient, so no patient's pairs fall on both sides)
------
random_split       train / validation / test, random by patient and stratified by whether
                   the patient ever has hidden hypoxemia and ever has a COVID-19 admission,
                   so both are spread evenly across the splits. The primary split
temporal_split     by MIMIC's anchor_year_group, the only date information not shifted per
                   patient: earlier years train, later years test. A robustness check only;
                   the groups are coarse and 2020-2022 includes COVID (see literature/models.md)

Outputs (directories from config/paths.yml; reads variables_dir and cleaned_dir)
-------
cohorts_dir/analysis_table.parquet   the p06 table plus the cohort and split columns
cohorts_dir/column_dictionary.csv    p06's dictionary plus the new columns
cohorts_dir/patient_splits.csv       one row per patient with both splits
cohorts_dir/exclusion_flow.csv       pairs, patients and outcomes left after each step
cohorts_dir/literature_comparison.csv  our counts under published MIMIC-IV cohort definitions
cohorts_dir/table_one.csv            one row per patient (first primary pair), known race, by race
cohorts_dir/run_settings.json
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from consts import pid
from data_utilities.Analysis.table_one import table_one
from data_utilities.FileHandling.io import load_df, write_df
from p04_extract_study_cohort import TIMEDIFF_MINS
from p06_generate_variables_outcomes import ADMISSION, HIDDEN_HYPOXEMIA_SPO2_MIN, Dictionary, _flag
from pipeline_utils import delete, fingerprint, is_current, save_fingerprint
from project_config import load_paths


# ==== SETTINGS ====
# Sjoding2020, Valbuena2022, Fawzy2022, Sato2025: SpO2 within 10 minutes of the ABG, every pair
PRIMARY_WINDOW_MINS: float = 10

# Wong2021 and BOLD (Matos2024): the first ABG per admission with an SpO2 in the 5 minutes before
WONG_WINDOW_MINS: float = 5

UNKNOWN_RACE: str = "Unknown"
RACE_ORDER: list[str] = ["White", "Black", "Hispanic", "Asian", "Other"]

# ICD-10 COVID-19 (U07.1), stored without the dot in MIMIC
COVID_ICD10: str = "U071"

# Published MIMIC-IV cohort sizes to check ours against (literature/papers.md). Both papers
# used MIMIC-IV releases ending in 2019, so ours is also counted for anchor years to 2019.
WONG_RACES: list[str] = ["Asian", "Black", "Hispanic", "White"]
YEARS_TO_2019: list[str] = ["2008 - 2010", "2011 - 2013", "2014 - 2016", "2017 - 2019"]
PUBLISHED_MIMIC_IV: dict[str, tuple[str, int]] = {
    "Wong2021": ("hospital encounters: first ABG with an SpO2 >= 88% in the 5 min before; "
                 "Asian, Black, Hispanic or White (Table 1)", 4353),
    "Matos2024 (BOLD)": ("pairs: first per hospitalization, SpO2 in the 5 min before, saturations 70-100% "
                         "(breakdown from a summary of the paper)", 4921),
}

# Left out of Table 1: race is the grouping; the same-specimen co-oximetry values and blood
# gas hemoglobin are missing for about 95% of pairs or more (hematology hemoglobin is kept)
TABLE_ONE_EXCLUDED: frozenset[str] = frozenset({"race_group", "carboxyhemoglobin", "methemoglobin",
                                                "hemoglobin_blood_gas"})

# Random split by patient; the seed makes it reproducible
SPLIT_FRACTIONS: dict[str, float] = {"train": 0.70, "validation": 0.15, "test": 0.15}
SPLIT_SEED: int = 5720

# Temporal split: every anchor_year_group must be listed, so a new group raises
TEMPORAL_SPLITS: dict[str, str] = {
    "2008 - 2010": "train",
    "2011 - 2013": "train",
    "2014 - 2016": "train",
    "2017 - 2019": "validation",
    "2020 - 2022": "test",
}


# ==== COHORTS ====
def first_pair_per_admission(table: pd.DataFrame, eligible: pd.Series) -> pd.Series:
    """ True for the earliest eligible pair of each admission (ties broken by specimen). """
    first = table.loc[eligible].sort_values(["abg_time", "specimen_id"]).groupby(ADMISSION, sort=False).head(1)
    return pd.Series(table.index.isin(first.index), index=table.index)


def add_cohort_flags(table: pd.DataFrame, d: Dictionary) -> None:
    """ The 0/1 cohort columns described in the module docstring. """

    # --- Primary: every pair with the SpO2 within the primary window ---
    table["primary_cohort"] = _flag(table["spo2_minutes_before_abg"].le(PRIMARY_WINDOW_MINS))

    # --- Wong2021: first pair of each admission with an SpO2 >= 88% in the 5 minutes before ---
    qualifying = table["spo2_minutes_before_abg"].le(WONG_WINDOW_MINS) & table["spo2"].ge(HIDDEN_HYPOXEMIA_SPO2_MIN)
    table["wong_cohort"] = _flag(first_pair_per_admission(table, qualifying))

    # --- Race recorded ---
    table["race_known"] = _flag(table["race_group"].ne(UNKNOWN_RACE))

    d.add("primary_cohort", "metadata",
          f"1 if the SpO2 is at most {PRIMARY_WINDOW_MINS:g} min before the ABG, else 0 (every such pair)",
          "pairs", f"<= {PRIMARY_WINDOW_MINS:g} min", "Sjoding2020, Valbuena2022, Fawzy2022, Sato2025")
    d.add("wong_cohort", "metadata",
          f"1 for the first pair of each admission with an SpO2 >= {HIDDEN_HYPOXEMIA_SPO2_MIN:g}% at most "
          f"{WONG_WINDOW_MINS:g} min before, else 0",
          "pairs", f"first qualifying pair per admission, <= {WONG_WINDOW_MINS:g} min", "Wong2021")
    d.add("race_known", "metadata", f"1 if race_group is not {UNKNOWN_RACE}, else 0; required for race comparisons",
          "encounters", "admission", "Wong2021, Sjoding2020")


def add_covid_flag(table: pd.DataFrame, diagnoses: pd.DataFrame, d: Dictionary) -> None:
    """ 1 for pairs whose admission has a COVID-19 diagnosis (ICD-10 U07.1), else 0.
    Diagnosis codes are assigned at discharge, after the ABG (role `after_abg`). """
    is_covid = diagnoses["icd_version"].astype("string").str.strip().eq("10") & \
        diagnoses["icd_code"].astype("string").str.strip().str.upper().str.startswith(COVID_ICD10)
    covid_admissions = set(diagnoses.loc[is_covid, "hadm_id"].astype("string"))

    table["covid_admission"] = _flag(table["hadm_id"].astype("string").isin(covid_admissions))
    d.add("covid_admission", "after_abg",
          "1 if the admission has a COVID-19 diagnosis (ICD-10 U07.1), else 0; coded at discharge",
          "diagnoses", "admission", "Fawzy2022")


# ==== SPLITS ====
def random_split(strata: pd.Series) -> pd.Series:
    """ train / validation / test for each patient (the index of `strata`). Within each
    stratum, patients are shuffled and cut at SPLIT_FRACTIONS, so every split gets its share
    of each stratum. """

    names: np.ndarray = np.array(list(SPLIT_FRACTIONS))
    cuts: np.ndarray = np.cumsum(list(SPLIT_FRACTIONS.values()))
    if not np.isclose(cuts[-1], 1):
        raise ValueError(f"SPLIT_FRACTIONS must add up to 1, not {cuts[-1]:g}")

    rng = np.random.default_rng(SPLIT_SEED)
    split = pd.Series(pd.NA, index=strata.index, dtype="string")

    for stratum in sorted(strata.unique()):
        # Sorting first makes the result independent of the input row order
        patients = rng.permutation(np.sort(strata.index[strata.eq(stratum)].to_numpy()))
        position = (np.arange(len(patients)) + 0.5) / len(patients)  # each patient's place in (0, 1)
        split[patients] = names[np.searchsorted(cuts, position)]
    return split


def build_patient_splits(table: pd.DataFrame, patients: pd.DataFrame) -> pd.DataFrame:
    """ One row per patient in the table, with the stratum and both splits. """

    # --- Stratum: does the patient ever have hidden hypoxemia, and ever a COVID-19 admission? ---
    splits = table.groupby(pid)\
        .agg(ever_hidden_hypoxemia=("hidden_hypoxemia", "max"), ever_covid=("covid_admission", "max"))\
        .astype("Int8")
    stratum = "hidden_hypoxemia=" + splits["ever_hidden_hypoxemia"].astype(str) + \
        ", covid=" + splits["ever_covid"].astype(str)
    splits["random_split"] = random_split(stratum)

    # --- Temporal split from the (unshifted) anchor year group ---
    splits["anchor_year_group"] = splits.index.map(patients.set_index(pid)["anchor_year_group"])
    unlisted = sorted(set(splits["anchor_year_group"].dropna()) - set(TEMPORAL_SPLITS))
    if unlisted or splits["anchor_year_group"].isna().any():
        raise ValueError(f"anchor_year_group missing or not in TEMPORAL_SPLITS: {unlisted or 'missing values'}")
    splits["temporal_split"] = splits["anchor_year_group"].map(TEMPORAL_SPLITS)

    return splits.reset_index()


def add_split_columns(table: pd.DataFrame, splits: pd.DataFrame, d: Dictionary) -> None:
    """ Each pair takes its patient's splits. """
    by_patient = splits.set_index(pid)
    for column in ("anchor_year_group", "random_split", "temporal_split"):
        table[column] = table[pid].map(by_patient[column])

    d.add("anchor_year_group", "metadata", "Real 3-year window of the patient's anchor year (not date-shifted)",
          "patients", "fixed")
    d.add("random_split", "metadata",
          "train / validation / test, random by patient, stratified by ever having hidden hypoxemia "
          "and ever having a COVID-19 admission (primary)",
          "patients", "fixed")
    d.add("temporal_split", "metadata", "train / validation / test by anchor_year_group (robustness check)",
          "patients", "fixed")


# ==== REPORTING ====
def exclusion_flow(table: pd.DataFrame) -> pd.DataFrame:
    """ Pairs, patients, admissions and hidden hypoxemia left after each cohort step: as pairs,
    and as patients with at least one hidden hypoxemia pair. """
    primary, reassuring = table["primary_cohort"].eq(1), table["spo2"].ge(HIDDEN_HYPOXEMIA_SPO2_MIN)
    steps: list[tuple[str, pd.Series]] = [
        (f"Pairs with SpO2 <= {TIMEDIFF_MINS} min before the ABG", pd.Series(True, index=table.index)),
        (f"Primary cohort: SpO2 <= {PRIMARY_WINDOW_MINS:g} min before the ABG", primary),
        ("Primary cohort, race known (race comparisons)", primary & table["race_known"].eq(1)),
        (f"Primary cohort, SpO2 >= {HIDDEN_HYPOXEMIA_SPO2_MIN:g}% (hidden hypoxemia possible; prediction)",
         primary & reassuring),
        (f"Primary cohort, SpO2 >= {HIDDEN_HYPOXEMIA_SPO2_MIN:g}%, race known", primary & reassuring
         & table["race_known"].eq(1)),
        (f"Wong cohort: first pair per admission with SpO2 >= {HIDDEN_HYPOXEMIA_SPO2_MIN:g}% "
         f"<= {WONG_WINDOW_MINS:g} min before", table["wong_cohort"].eq(1)),
        ("Wong cohort, race known", table["wong_cohort"].eq(1) & table["race_known"].eq(1)),
    ]

    rows: list[dict[str, object]] = []
    for step, keep in steps:
        kept = table.loc[keep]
        patients = kept[pid].nunique()
        patients_with_case = kept.loc[kept["hidden_hypoxemia"].eq(1), pid].nunique()
        rows.append({"step": step,
                     "pairs": len(kept),
                     "patients": patients,
                     "admissions": kept["hadm_id"].nunique(),
                     "hidden_hypoxemia": int(kept["hidden_hypoxemia"].sum()),
                     "hidden_hypoxemia_pct": round(100 * kept["hidden_hypoxemia"].mean(), 2) if len(kept) else 0.0,
                     "patients_with_hidden_hypoxemia": patients_with_case,
                     "patients_with_hidden_hypoxemia_pct": round(100 * patients_with_case / patients, 2)
                     if patients else 0.0})
    return pd.DataFrame(rows)


def literature_comparison(table: pd.DataFrame) -> pd.DataFrame:
    """ Our counts under each published MIMIC-IV cohort definition, for all years and for
    anchor years up to 2019 (the published releases' range). A check that our pairing finds
    a cohort of the size others found. anchor_year_group is fixed per patient, so the cut at
    2019 is approximate. """
    to_2019 = table["anchor_year_group"].isin(YEARS_TO_2019)
    within_5_min = table["spo2_minutes_before_abg"].le(WONG_WINDOW_MINS)
    ours = {"Wong2021": table["wong_cohort"].eq(1) & table["race_group"].isin(WONG_RACES),
            "Matos2024 (BOLD)": first_pair_per_admission(table, within_5_min)}

    rows = []
    for source, (definition, published) in PUBLISHED_MIMIC_IV.items():
        ours_to_2019 = int((ours[source] & to_2019).sum())
        rows.append({"source": source, "definition": definition, "published_mimic_iv": published,
                     "ours_all_years": int(ours[source].sum()), "ours_to_2019": ours_to_2019,
                     "ratio_to_2019": round(ours_to_2019 / published, 2)})
    return pd.DataFrame(rows)


def build_table_one(table: pd.DataFrame, dictionary: pd.DataFrame) -> pd.DataFrame:
    """ Table 1, overall and by race group, with one row per patient with known race: their
    first primary-cohort pair, so patients with long stays don't dominate. Describes every
    outcome and variable except race itself, the previous-ABG inputs (`prev_*`) and the
    co-oximetry values that are almost never measured. """

    # --- One row per patient: the first primary pair ---
    cohort = table.loc[table["primary_cohort"].eq(1) & table["race_known"].eq(1)]\
        .sort_values(["abg_time", "specimen_id"])\
        .groupby(pid, sort=False)\
        .head(1)

    # --- Variables to describe ---
    roles = dictionary.set_index("column")["role"]
    described = [column for column in table.columns
                 if roles[column] in ("outcome", "bedside", "from_abg", "after_abg")
                 and column not in TABLE_ONE_EXCLUDED
                 and not column.startswith("prev_")]
    binary = [column for column in described if str(table[column].dtype) == "Int8"]  # p06 writes 0/1 flags as Int8
    numerical = [column for column in described if column not in binary]

    return table_one(cohort, "race_group", numerical=numerical, binary=binary, group_order=RACE_ORDER)


# ==== PIPELINE ====
def build_cohorts(table: pd.DataFrame,
                  dictionary: pd.DataFrame,
                  patients: pd.DataFrame,
                  diagnoses: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """ Every p07 output, keyed by file name. """
    table = table.copy()

    # --- 1. New columns, described alongside p06's dictionary ---
    d = Dictionary()
    add_cohort_flags(table, d)
    add_covid_flag(table, diagnoses, d)
    splits = build_patient_splits(table, patients)
    add_split_columns(table, splits, d)

    new_columns = d.frame()
    new_columns["missing_pct"] = new_columns["column"].map(table.isna().mean() * 100).round(2)
    full_dictionary = pd.concat([dictionary, new_columns], ignore_index=True)

    undescribed = sorted(set(table.columns) ^ set(full_dictionary["column"]))
    if undescribed:
        raise RuntimeError(f"Columns and dictionary disagree: {undescribed}")

    # --- 2. Reports ---
    return {"analysis_table.parquet": table,
            "column_dictionary.csv": full_dictionary,
            "patient_splits.csv": splits,
            "exclusion_flow.csv": exclusion_flow(table),
            "literature_comparison.csv": literature_comparison(table),
            "table_one.csv": build_table_one(table, full_dictionary)}


def p07_build_cohorts(overwrite: bool = False) -> None:
    """ Build every p07 output, skipped when built from the same inputs.
    `overwrite=True` deletes all previous p07 outputs first. """

    # --- Paths (every directory comes from config/paths.yml) ---
    all_paths: dict[str, Path] = load_paths()
    variables_dir: Path = all_paths["variables_dir"]
    cleaned_dir: Path = all_paths["cleaned_dir"]
    out_dir: Path = all_paths["cohorts_dir"]
    settings_fp: Path = out_dir / "run_settings.json"

    if overwrite and out_dir.exists():
        delete(out_dir)

    # --- Skip when built from the same code and inputs ---
    current = fingerprint(hashed=[Path(__file__)],
                          inputs=[variables_dir / "all_variables.parquet", variables_dir / "column_dictionary.csv",
                                  cleaned_dir / "patients.parquet", cleaned_dir / "diagnoses.parquet"])
    if is_current(settings_fp, current):
        print(f"Cohorts skipped, current: {out_dir}", flush=True)
        return
    if out_dir.exists():
        print("Rebuilding: p07's code or its inputs changed", flush=True)
        delete(out_dir)

    # --- Build ---
    outputs = build_cohorts(table=load_df(files=str(variables_dir / "all_variables.parquet")),
                            dictionary=load_df(files=str(variables_dir / "column_dictionary.csv")),
                            patients=load_df(files=str(cleaned_dir / "patients.parquet"),
                                             usecols=[pid, "anchor_year_group"]),
                            diagnoses=load_df(files=str(cleaned_dir / "diagnoses.parquet"),
                                              usecols=["hadm_id", "icd_code", "icd_version"]))

    # --- Write (run settings last: marks completion) ---
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, frame in outputs.items():
        write_df(df=frame, write_fp=str(out_dir / name))
    save_fingerprint(settings_fp, current)

    # --- Report ---
    table = outputs["analysis_table.parquet"]
    print(outputs["exclusion_flow.csv"].to_string(index=False), flush=True)
    print(outputs["literature_comparison.csv"].drop(columns="definition").to_string(index=False), flush=True)

    # Splits as the models will see them: within the primary cohort
    primary = table.loc[table["primary_cohort"].eq(1)]
    for split in ("random_split", "temporal_split"):
        counts = primary.groupby(split).agg(pairs=(pid, "size"), patients=(pid, "nunique"),
                                            hidden_hypoxemia=("hidden_hypoxemia", "sum"),
                                            covid_pairs=("covid_admission", "sum"))
        counts["hidden_hypoxemia_pct"] = (100 * counts["hidden_hypoxemia"] / counts["pairs"]).round(2)
        print(f"\n{split}, primary cohort\n{counts.to_string()}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overwrite", action="store_true", help="Delete previous p07 outputs and rebuild")
    args = parser.parse_args()

    if not (load_paths()["status_dir"] / "p06_success.txt").is_file():
        parser.error("p06 has not completed successfully; build the analysis table first")

    p07_build_cohorts(overwrite=args.overwrite)
    print("p07 completed successfully.", flush=True)

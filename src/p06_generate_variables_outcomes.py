"""
Build the analysis table: one row per SpO2–SaO2 pair, with outcomes and variables.

Pairs
-----
Each arterial SaO2 (cleaned sao2 table) is matched to the closest SpO2 at or before it,
at most TIMEDIFF_MINS (30) minutes earlier (SpO2 before the ABG, anchored on the ABG, as
in Wong2021 and BOLD). Every pair is kept; `spo2_minutes_before_abg` lets analyses
narrow the window (e.g. to Wong2021's 5 minutes) by filtering, and
`is_first_pair_in_encounter` gives the one-pair-per-encounter subset. Saturations are
already limited to 70–100% by p05.

Outcomes
--------
error = SpO2 - SaO2; hidden_hypoxemia = SpO2 >= 88% and SaO2 < 88% (Wong2021);
hospital_expire_flag (in-hospital death; Wong2021) as a secondary outcome.

Variables
---------
Built from config/study_variables.yml, timed against the ABG draw, looking back only and
within the same hospital admission, by each variable's window:
- before_minutes: most recent value at most N minutes before the ABG
- same_specimen:  the value measured on the SaO2's own specimen. These are known only
  once the ABG is drawn (pO2 nearly determines SaO2), so they are role `from_abg`:
  usable for association (Aim 1), never as predictors (Aim 2). Each also gets a
  `prev_<variable>` column: the latest value strictly before the ABG (capped at
  before_minutes when the variable has one), which is available at the bedside.
- active_at_abg:  1 if an interval (infusion, ventilation) is running at the ABG, else 0
- same_admission: latest value before the ABG in the admission, else the first after
Each timed value has a `<column>_minutes_before_abg` column. Nothing is imputed.

Booleans are 0/1 integers. Every column is described (role, source, window, evidence) in
column_dictionary.csv; `role` is one of id, metadata, outcome, bedside, from_abg.

Outputs (directories from config.yml; reads cleaned_dir)
-------
variables_dir/all_variables.parquet, column_dictionary.csv, run_settings.json
variables_summary_dir/all_variables_summary.xlsx (with the column dictionary as a sheet),
variables_summary_dir/visuals/<column>.png
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from consts import pid
from data_utilities.Analysis.summarize_dataset import write_dataset_summary
from data_utilities.Analysis.summarize_df import summarize_df
from data_utilities.Analysis.visualize_df import iter_visualizations
from data_utilities.FileHandling.io import load_df, write_df
from p04_extract_study_cohort import EVENT_TABLES, STUDY_VARIABLES_FP, TIMEDIFF_MINS, _delete
from project_config import load_paths


# Columns that identify a hospital admission; every variable is looked up within one
ADMISSION: list[str] = [pid, "hadm_id"]

# Wong2021's hidden hypoxemia: SpO2 >= 88% while SaO2 < 88%
HIDDEN_HYPOXEMIA_SPO2_MIN: float = 88
HIDDEN_HYPOXEMIA_SAO2_BELOW: float = 88

# MIMIC top-codes anchor ages over 89 as 91; adding years since the anchor year would invent
# ages above that, so ages are capped at the top code
AGE_TOP_CODE: int = 91

# BMI outside this range comes from a height or weight entry error; set to missing (Sato2025)
BMI_RANGE: tuple[float, float] = (15, 50)

MINUTE = pd.Timedelta(minutes=1)


# ==== HELPERS ====
def _flag(values: pd.Series) -> pd.Series:
    """ Boolean -> 0/1 (nullable, so a missing comparison stays missing). """
    return values.astype("boolean").astype("Int8")


def _minutes(later: pd.Series, earlier: pd.Series) -> pd.Series:
    """ Minutes from `earlier` to `later` (negative when `earlier` is actually later). """
    return (later - earlier) / MINUTE


def _asof(pairs: pd.DataFrame,
          events: pd.DataFrame,
          time: str,
          value: str,
          by: list[str],
          direction: str = "backward",
          max_minutes: float | None = None,
          allow_exact: bool = True) -> pd.DataFrame:
    """ For every pair, the `value` of the nearest event in `direction` from the ABG time,
    matching on `by` (e.g. the same admission). Returns the columns `value` and `time`,
    aligned with `pairs`; pairs without a match get missing values. """

    # -- Pairs and events that can be matched at all (no missing keys or times) --
    left = pairs.loc[pairs[by].notna().all(axis=1), [*by, "abg_time"]]\
        .reset_index()\
        .sort_values("abg_time")
    usable = events[by].notna().all(axis=1) & events[time].notna() & events[value].notna()
    right = events.loc[usable, [*by, time, value]].sort_values(time)

    # -- Nearest event per pair, optionally within max_minutes --
    tolerance = None if max_minutes is None else pd.Timedelta(minutes=max_minutes)
    matched = pd.merge_asof(left, right,
                            left_on="abg_time",
                            right_on=time,
                            by=by,
                            direction=direction,
                            allow_exact_matches=allow_exact,
                            tolerance=tolerance)

    # -- Back to the pairs' row order (reset_index kept the original index in "index") --
    return matched.set_index("index")[[value, time]].reindex(pairs.index)


class Dictionary:
    """ Collects one description per output column, in the order columns are added. """

    def __init__(self) -> None:
        self.rows: list[dict[str, str]] = []

    def add(self,
            column: str,
            role: str,
            description: str,
            source: str = "",
            window: str = "",
            evidence: str = "") -> None:
        self.rows.append({"column": column, "role": role, "description": description,
                          "source": source, "window": window, "evidence": evidence})

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows)


# ==== PAIRS & OUTCOMES ====
def build_pairs(sao2: pd.DataFrame, spo2: pd.DataFrame, max_minutes: float) -> pd.DataFrame:
    """ One row per arterial SaO2 with its closest SpO2 at most `max_minutes` before.
    A SaO2 without hadm_id takes the paired SpO2's (chartevents always has one). """

    # --- 1. Arterial blood gases and pulse oximeter readings ---
    abg = sao2.rename(columns={"charttime": "abg_time", "valuenum": "sao2"})\
        .dropna(subset=["abg_time", "sao2"])\
        [[pid, "hadm_id", "specimen_id", "abg_time", "sao2"]]

    oximetry = spo2.rename(columns={"charttime": "spo2_time", "valuenum": "spo2", "hadm_id": "spo2_hadm_id"})\
        .dropna(subset=["spo2_time", "spo2"])\
        [[pid, "spo2_hadm_id", "stay_id", "spo2_time", "spo2"]]

    # --- 2. Each ABG paired with the closest SpO2 at or before it ---
    pairs = pd.merge_asof(abg.sort_values("abg_time"), oximetry.sort_values("spo2_time"),
                          left_on="abg_time",
                          right_on="spo2_time",
                          by=pid,
                          direction="backward",
                          tolerance=pd.Timedelta(minutes=max_minutes))

    # ABGs with no SpO2 in the window are not pairs
    pairs = pairs.dropna(subset=["spo2_time"]).copy()

    # A SaO2 without an admission takes the admission of its paired SpO2
    pairs["hadm_id"] = pairs["hadm_id"].fillna(pairs["spo2_hadm_id"])
    pairs["spo2_minutes_before_abg"] = _minutes(pairs["abg_time"], pairs["spo2_time"])
    pairs = pairs.drop(columns="spo2_hadm_id")\
        .sort_values([pid, "hadm_id", "abg_time"], ignore_index=True)

    # --- 3. Position of each pair within its admission ---
    order = pairs.groupby(ADMISSION, dropna=False, sort=False).cumcount() + 1
    pairs["pair_number_in_encounter"] = order.astype("Int32")
    pairs["is_first_pair_in_encounter"] = _flag(order.eq(1))

    # --- 4. Outcomes ---
    pairs["error"] = pairs["spo2"] - pairs["sao2"]
    pairs["hidden_hypoxemia"] = _flag(pairs["spo2"].ge(HIDDEN_HYPOXEMIA_SPO2_MIN)
                                      & pairs["sao2"].lt(HIDDEN_HYPOXEMIA_SAO2_BELOW))
    return pairs


def add_previous_abg(pairs: pd.DataFrame, sao2: pd.DataFrame, d: Dictionary) -> None:
    """ Results known before this ABG: the previous arterial SaO2 in the admission (any,
    paired or not) and the previous PAIR's error and hidden hypoxemia. """

    # --- Previous SaO2: any earlier arterial blood gas in the admission ---
    abg = sao2.rename(columns={"charttime": "prev_abg_time", "valuenum": "prev_sao2"})
    previous = _asof(pairs, abg, "prev_abg_time", "prev_sao2", ADMISSION, allow_exact=False)

    pairs["prev_sao2"] = previous["prev_sao2"]
    pairs["prev_sao2_minutes_before_abg"] = _minutes(pairs["abg_time"], previous["prev_abg_time"])

    d.add("prev_sao2", "bedside", "SaO2 of the previous arterial blood gas in the admission",
          "sao2", "strictly before the ABG, same admission", "Valbuena2022")
    d.add("prev_sao2_minutes_before_abg", "metadata", "Minutes between the previous and this ABG")

    # --- Previous pair: the pairs are sorted by time within each admission ---
    grouped = pairs.groupby(ADMISSION, dropna=False, sort=False)

    pairs["prev_error"] = grouped["error"].shift(1)
    pairs["prev_hidden_hypoxemia"] = grouped["hidden_hypoxemia"].shift(1).astype("Int8")
    pairs["prev_pair_minutes_before_abg"] = _minutes(pairs["abg_time"], grouped["abg_time"].shift(1))

    d.add("prev_error", "bedside", "SpO2 - SaO2 of the previous pair in the admission",
          "pairs", "previous pair, same admission", "Valbuena2022")
    d.add("prev_hidden_hypoxemia", "bedside", "Hidden hypoxemia (0/1) at the previous pair in the admission",
          "pairs", "previous pair, same admission", "Valbuena2022")
    d.add("prev_pair_minutes_before_abg", "metadata", "Minutes between the previous pair's ABG and this ABG")


# ==== VARIABLES ====
def add_patient_variables(pairs: pd.DataFrame, cleaned_dir: Path, d: Dictionary) -> None:
    """ Age at the ABG, sex, race group, and in-hospital death (secondary outcome). """

    # --- Age and sex (patients) ---
    patients = load_df(files=str(cleaned_dir / "patients.parquet"),
                       usecols=[pid, "gender", "anchor_age", "anchor_year"]).set_index(pid)

    # MIMIC gives each patient's age in an anchor year; shift it to the ABG's year
    years_since_anchor = pairs["abg_time"].dt.year - pairs[pid].map(patients["anchor_year"])
    pairs["age_at_abg"] = (pairs[pid].map(patients["anchor_age"]) + years_since_anchor).clip(upper=AGE_TOP_CODE)
    pairs["female"] = _flag(pairs[pid].map(patients["gender"]).eq("F"))

    d.add("age_at_abg", "bedside", f"Age (years) at the ABG, capped at {AGE_TOP_CODE} (MIMIC's top code for ages over 89)",
          "patients", "fixed", "Martins2024, Sato2025")
    d.add("female", "bedside", "1 if sex is female, else 0", "patients", "fixed", "Martins2024, Sato2025")

    # --- Race group and in-hospital death (encounters) ---
    encounters = load_df(files=str(cleaned_dir / "encounters.parquet"),
                         usecols=[*ADMISSION, "race_group", "hospital_expire_flag"])
    by_admission = encounters.dropna(subset=["hadm_id"]).drop_duplicates("hadm_id").set_index("hadm_id")

    # Every pair's admission must exist in encounters; a mismatch means the IDs are written
    # differently across tables, which would silently empty every admission-level join
    unknown = pairs["hadm_id"].notna() & ~pairs["hadm_id"].isin(by_admission.index)
    if unknown.any():
        examples = pairs.loc[unknown, "hadm_id"].head(3).tolist()
        raise ValueError(f"{int(unknown.sum()):,} of {len(pairs):,} pairs have a hadm_id not in encounters "
                         f"(e.g. {examples}; encounters has e.g. {by_admission.index[:3].tolist()})")

    # Fallback when the admission is unknown: the patient's most common race group
    by_patient = encounters.groupby(pid)["race_group"]\
        .agg(lambda s: s.mode().iloc[0] if not s.mode().empty else pd.NA)

    pairs["race_group"] = pairs["hadm_id"].map(by_admission["race_group"]).fillna(pairs[pid].map(by_patient))
    expired = pd.to_numeric(pairs["hadm_id"].map(by_admission["hospital_expire_flag"]), errors="coerce")
    pairs["hospital_expire_flag"] = _flag(expired.eq(1))

    d.add("race_group", "bedside", "Race group of the admission (else the patient's most common)",
          "encounters", "admission", "Sjoding2020, Wong2021")
    d.add("hospital_expire_flag", "outcome", "1 if the patient died in this admission, else 0",
          "encounters", "admission", "Wong2021")


def add_event_variables(pairs: pd.DataFrame, cleaned_dir: Path, d: Dictionary) -> None:
    """ Every config/study_variables.yml variable, by its timing window. """

    for table, event_table in EVENT_TABLES.items():
        table_fp: str = str(cleaned_dir / f"{table}.parquet")

        # --- Interval tables (infusions, ventilation): running at the ABG or not ---
        if event_table.source in ("inputevents", "procedureevents"):
            intervals = load_df(files=table_fp, usecols=[*ADMISSION, "starttime", "endtime", "variable"])

            for variable in event_table.variables:
                if set(dict(variable.window)) != {"active_at_abg"}:
                    raise ValueError(f"{table}.{variable.name}: interval tables only support active_at_abg")

                rows = intervals.loc[intervals["variable"].eq(variable.name)]
                pairs[variable.name] = active_at_abg(pairs, rows)
                d.add(variable.name, "bedside",
                      f"1 if {variable.name.replace('_', ' ')} is running at the ABG, else 0",
                      table, "starttime <= ABG <= endtime, same admission", ", ".join(variable.evidence))

            # Any vasopressor at all (Sato2025 used a single yes/no)
            if table == "vasopressors":
                names = [variable.name for variable in event_table.variables]
                pairs["any_vasopressor"] = _flag(pairs[names].eq(1).any(axis=1))
                d.add("any_vasopressor", "bedside", "1 if any vasopressor is running at the ABG, else 0",
                      table, "starttime <= ABG <= endtime, same admission", "Sato2025")
            continue

        # --- Measurement tables (vitals, labs): a value per pair, by window ---
        columns = [*ADMISSION, "charttime", "valuenum", "variable"]
        if table == "labs":
            columns.append("specimen_id")
        events = load_df(files=table_fp, usecols=columns)

        for variable in event_table.variables:
            window = dict(variable.window)
            rows = events.loc[events["variable"].eq(variable.name)]
            evidence = ", ".join(variable.evidence)

            # -- Same specimen: known only from this ABG; plus the bedside-available previous value --
            if window.get("same_specimen"):
                same = rows.dropna(subset=["specimen_id", "valuenum"]).drop_duplicates("specimen_id")
                pairs[variable.name] = pairs["specimen_id"].map(same.set_index("specimen_id")["valuenum"])
                d.add(variable.name, "from_abg", f"{variable.name} measured on the SaO2's own specimen",
                      table, "same specimen", evidence)

                _add_latest(pairs, rows, f"prev_{variable.name}", window.get("before_minutes"), d, table, evidence,
                            allow_exact=False,
                            description=f"latest {variable.name} strictly before the ABG")

            # -- At most N minutes before the ABG --
            elif "before_minutes" in window:
                _add_latest(pairs, rows, variable.name, window["before_minutes"], d, table, evidence)

            # -- Anywhere in the admission (slow-changing, e.g. weight) --
            elif window.get("same_admission"):
                _add_latest(pairs, rows, variable.name, None, d, table, evidence,
                            fall_forward=True,
                            description=f"latest {variable.name} before the ABG in the admission, else the first after")

            else:
                raise ValueError(f"{table}.{variable.name}: unsupported window {window}")

    # --- Derived: body mass index ---
    if {"weight", "height"} <= set(pairs.columns):
        bmi = pairs["weight"] / (pairs["height"] / 100) ** 2
        low, high = BMI_RANGE
        pairs["bmi"] = bmi.where(bmi.between(low, high))
        d.add("bmi", "bedside", f"Body mass index from weight (kg) and height (cm); missing outside {low:g}–{high:g}",
              "vitals", "as weight and height", "Sato2025")


def _add_latest(pairs: pd.DataFrame,
                rows: pd.DataFrame,
                column: str,
                max_minutes: float | None,
                d: Dictionary,
                table: str,
                evidence: str,
                allow_exact: bool = True,
                fall_forward: bool = False,
                description: str | None = None) -> None:
    """ Add `column` (the latest value before the ABG in the admission) and
    `<column>_minutes_before_abg`. `allow_exact=False` excludes values at the ABG time
    itself; `fall_forward=True` uses the first value after the ABG when none is before. """

    # --- Latest value at (or strictly) before the ABG, within max_minutes ---
    latest = _asof(pairs, rows, "charttime", "valuenum", ADMISSION,
                   max_minutes=max_minutes,
                   allow_exact=allow_exact)

    # --- Optionally fall back to the first value after the ABG ---
    if fall_forward:
        missing = latest["valuenum"].isna()
        latest.loc[missing] = _asof(pairs.loc[missing], rows, "charttime", "valuenum", ADMISSION,
                                    direction="forward")

    pairs[column] = latest["valuenum"]
    pairs[f"{column}_minutes_before_abg"] = _minutes(pairs["abg_time"], latest["charttime"])

    # --- Describe the window in the dictionary ---
    limit = "" if max_minutes is None else f", at most {max_minutes:g} min"
    if fall_forward:
        window = "same admission; latest before the ABG, else first after"
    elif allow_exact:
        window = f"at or before the ABG{limit}, same admission"
    else:
        window = f"strictly before the ABG{limit}, same admission"

    d.add(column, "bedside", description or f"latest {column} {window}", table, window, evidence)
    d.add(f"{column}_minutes_before_abg", "metadata",
          f"Minutes from {column} to the ABG" + (" (negative = after the ABG)" if fall_forward else ""))


def active_at_abg(pairs: pd.DataFrame, intervals: pd.DataFrame) -> pd.Series:
    """ 0/1 per pair: is any interval of the same admission running at the ABG time? """

    # Every pair joined to every interval of its admission
    left = pairs.loc[pairs[ADMISSION].notna().all(axis=1), [*ADMISSION, "abg_time"]].reset_index()
    joined = left.merge(intervals.dropna(subset=[*ADMISSION, "starttime", "endtime"]),
                        on=ADMISSION, how="inner")

    # Pairs whose ABG falls inside at least one interval
    inside = joined["starttime"].le(joined["abg_time"]) & joined["endtime"].ge(joined["abg_time"])
    running = joined.loc[inside, "index"].unique()
    return _flag(pd.Series(pairs.index.isin(running), index=pairs.index))


# ==== TABLE ====
def generate_variables_outcomes(cleaned_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """ Build the analysis table and its column dictionary from the cleaned tables. """
    d = Dictionary()

    # --- 1. Pairs and outcomes ---
    sao2 = load_df(files=str(cleaned_dir / "sao2.parquet"),
                   usecols=[*ADMISSION, "specimen_id", "charttime", "valuenum"])
    spo2 = load_df(files=str(cleaned_dir / "spo2.parquet"),
                   usecols=[*ADMISSION, "stay_id", "charttime", "valuenum"])
    pairs = build_pairs(sao2, spo2, TIMEDIFF_MINS)

    pair_columns: list[tuple[str, str, str]] = [
        (pid, "id", "Patient"),
        ("hadm_id", "id", "Hospital admission (from the SaO2, else the paired SpO2)"),
        ("specimen_id", "id", "ABG specimen of the SaO2"),
        ("stay_id", "id", "ICU stay of the paired SpO2"),
        ("abg_time", "metadata", "Time of the arterial blood gas draw"),
        ("spo2_time", "metadata", "Time of the paired SpO2"),
        ("spo2_minutes_before_abg", "metadata", f"Minutes from the SpO2 to the ABG (0–{TIMEDIFF_MINS})"),
        ("pair_number_in_encounter", "metadata", "1 for the admission's first pair, 2 for the second, ..."),
        ("is_first_pair_in_encounter", "metadata", "1 for the admission's first pair, else 0"),
        ("spo2", "bedside", "Pulse oximeter SpO2 (%)"),
        ("sao2", "outcome", "Arterial SaO2 (%), the reference"),
        ("error", "outcome", "SpO2 - SaO2 (percentage points)"),
        ("hidden_hypoxemia", "outcome", f"1 if SpO2 >= {HIDDEN_HYPOXEMIA_SPO2_MIN:g}% and "
                                        f"SaO2 < {HIDDEN_HYPOXEMIA_SAO2_BELOW:g}%, else 0"),
    ]
    evidence: dict[str, str] = {column: "Wong2021, Matos2024" for column in
                                ("spo2_minutes_before_abg", "hidden_hypoxemia", "abg_time", "spo2_time")}
    for column, role, description in pair_columns:
        d.add(column, role, description, "pairs", evidence=evidence.get(column, ""))

    # --- 2. Variables ---
    add_previous_abg(pairs, sao2, d)
    add_patient_variables(pairs, cleaned_dir, d)
    add_event_variables(pairs, cleaned_dir, d)

    # --- 3. Every column must be described exactly once ---
    dictionary = d.frame()
    undescribed = sorted(set(pairs.columns) ^ set(dictionary["column"]))
    if undescribed:
        raise RuntimeError(f"Columns and dictionary disagree: {undescribed}")

    pairs = pairs[dictionary["column"].tolist()]
    dictionary["missing_pct"] = dictionary["column"].map(pairs.isna().mean() * 100).round(2)
    return pairs, dictionary


# ==== SUMMARY ====
def _column_types(table: pd.DataFrame, dictionary: pd.DataFrame) -> dict[str, list[str]]:
    """ Summary type of every column: identifiers by role, then by dtype (0/1 flags are
    binary, datetimes are dates, text is categorical, other numbers are numerical). """
    roles: pd.Series = dictionary.set_index("column")["role"]
    types: dict[str, list[str]] = {"id": [], "date": [], "binary": [], "categorical": [], "numerical": []}

    for column in table.columns:
        values: pd.Series = table[column]
        if roles[column] == "id":
            types["id"].append(column)
        elif pd.api.types.is_datetime64_any_dtype(values):
            types["date"].append(column)
        elif str(values.dtype) == "Int8":  # every 0/1 flag p06 writes is Int8
            types["binary"].append(column)
        elif pd.api.types.is_numeric_dtype(values):
            types["numerical"].append(column)
        else:
            types["categorical"].append(column)
    return types


def summarize_variables(table_fp: Path, dictionary_fp: Path, summary_dir: Path) -> None:
    """ Workbook and one figure per column of the analysis table, with the same helpers as
    p04/p05. The workbook is written last; when it exists the summary is skipped. """

    workbook_fp: Path = summary_dir / "all_variables_summary.xlsx"
    if workbook_fp.exists():
        print(f"Summary skipped, exists: {workbook_fp}", flush=True)
        return
    if summary_dir.exists():
        _delete(summary_dir)  # partial output of an interrupted run

    # --- Load the table and type its columns ---
    print("Summarizing all_variables", flush=True)
    table: pd.DataFrame = load_df(files=str(table_fp))
    dictionary: pd.DataFrame = load_df(files=str(dictionary_fp))
    types: dict[str, list[str]] = _column_types(table, dictionary)

    # --- Figures ---
    visuals_dir: Path = summary_dir / "visuals"
    visuals_dir.mkdir(parents=True, exist_ok=True)
    for (column, _), figure in iter_visualizations(table, configured_col_types=types):
        figure.savefig(visuals_dir / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', column)}.png", dpi=150)
        plt.close(figure)

    # --- Workbook (last: marks the summary as complete) ---
    summary: dict[str, pd.DataFrame] = summarize_df(table, configured_col_types=types, entire_dataset=True)
    summary["column_dictionary"] = dictionary
    write_dataset_summary(summary, str(workbook_fp))


# ==== PIPELINE ====
def _fingerprint(cleaned_dir: Path) -> dict[str, object]:
    """ p06's code, the variable config, the pairing window, and the cleaned tables used;
    a change in any of them rebuilds the table. """
    tables = ["patients", "encounters", "spo2", "sao2", *EVENT_TABLES]
    return {
        "p06_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "study_variables_sha256": hashlib.sha256(STUDY_VARIABLES_FP.read_bytes()).hexdigest(),
        "TIMEDIFF_MINS": TIMEDIFF_MINS,
        "cleaned_tables": {table: [(cleaned_dir / f"{table}.parquet").stat().st_size,
                                   (cleaned_dir / f"{table}.parquet").stat().st_mtime_ns]
                           for table in tables},
    }


def p06_generate_variables_outcomes(overwrite: bool = False) -> None:
    """ Build the analysis table (1) and its summary (2). The table is skipped when it was
    built from the same inputs; the summary is skipped when its workbook exists, and is
    rebuilt whenever the table is. `overwrite=True` deletes all previous p06 outputs. """

    # --- Paths (every directory comes from config.yml) ---
    all_paths: dict[str, Path] = load_paths()
    cleaned_dir: Path = all_paths["cleaned_dir"]
    out_dir: Path = all_paths["variables_dir"]
    summary_dir: Path = all_paths["variables_summary_dir"]

    table_fp: Path = out_dir / "all_variables.parquet"
    dictionary_fp: Path = out_dir / "column_dictionary.csv"
    settings_fp: Path = out_dir / "run_settings.json"

    def delete_outputs() -> None:
        for path in (table_fp, dictionary_fp, settings_fp, summary_dir):
            if path.exists():
                _delete(path)

    if overwrite:
        delete_outputs()

    # --- 1. Analysis table (skipped when built from the same inputs) ---
    fingerprint = _fingerprint(cleaned_dir)
    saved = json.loads(settings_fp.read_text(encoding="utf-8")) if settings_fp.exists() else None

    if saved == fingerprint and table_fp.exists() and dictionary_fp.exists():
        print(f"Table skipped, current: {table_fp}", flush=True)
    else:
        if any(path.exists() for path in (table_fp, dictionary_fp, settings_fp, summary_dir)):
            print("Rebuilding: p06's code, the variable config, or the cleaned tables changed", flush=True)
            delete_outputs()

        table, dictionary = generate_variables_outcomes(cleaned_dir)

        out_dir.mkdir(parents=True, exist_ok=True)
        write_df(df=table, write_fp=str(table_fp))
        write_df(df=dictionary, write_fp=str(dictionary_fp))
        settings_fp.write_text(json.dumps(fingerprint, indent=2), encoding="utf-8")  # last: marks completion

        print(f"{len(table):,} pairs from {table[pid].nunique():,} patients and "
              f"{table['hadm_id'].nunique():,} admissions; hidden hypoxemia in "
              f"{table['hidden_hypoxemia'].mean() * 100:.1f}% of pairs", flush=True)
        print(dictionary[["column", "role", "missing_pct"]].to_string(index=False), flush=True)

    # --- 2. Summary (skipped when its workbook exists) ---
    summarize_variables(table_fp, dictionary_fp, summary_dir)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overwrite", action="store_true", help="Delete previous p06 outputs and rebuild")
    args = parser.parse_args()

    if not (load_paths()["status_dir"] / "p05_success.txt").is_file():
        parser.error("p05 has not completed successfully; run the cleaning first")

    p06_generate_variables_outcomes(overwrite=args.overwrite)
    print("p06 completed successfully.", flush=True)

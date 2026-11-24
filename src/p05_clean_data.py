"""
Clean the blood gas study tables written by p04 and summarize the cleaned data.

Every study table in blood_gas_dir goes through its own `clean_<table>` function and is
written to cleaned_dir/<table>.parquet. Each function returns the cleaned
DataFrame plus a list of change records; together they form cleaning_changes.csv, which
states every change as a rule and a row count (e.g. "835,914 rows converted from °F to
°C"). The same summaries as p04 are then written to cleaned_summary_dir. All directories
are defined in config.yml.

Cleaning principles
-------------------
- Remove values that are IMPOSSIBLE or clearly erroneous, not values that are merely
  abnormal: the plausibility ranges below are deliberately wide (e.g. heart rate 1–300).
  Narrower analysis ranges from the literature (BOLD's 70–100% saturation, Sato2025's
  vital-sign ranges) belong to the step that builds the analysis pairs.
- A row is dropped only when its measurement is unusable. Infusion and ventilation rows
  keep their interval (needed for "active at the ABG"); an impossible rate, amount or
  weight is set to missing instead.
- Units are harmonized to one unit per variable, never guessed silently: every
  conversion is a change record.
- Nothing is imputed.

Outputs
-------
cleaned_dir/<table>.parquet                    cleaned study tables
cleaned_metrics_dir/cleaning_changes.csv       every change, with a per-table rows-before/after line
cleaned_metrics_dir/run_settings.json          fingerprint of p05's code and p04's tables
cleaned_summary_dir/<table>/...                summaries of the cleaned tables (as p04)
cleaned_summary_dir/cleaning_changes.csv       copy of the changes file
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from consts import pid
from data_utilities.FileHandling.io import load_df, parse_datetimes, write_df
from p03_analyze_data import load_analysis_types
from p04_extract_study_cohort import STUDY_SOURCE_TABLES, _delete, summarize_study_data
from project_config import load_paths

Change = dict[str, object]

# --- Plausibility ranges: [low, high], inclusive; values outside are impossible/erroneous ---
# Saturations below 70% are dropped as likely venous gases mislabeled arterial or entry errors
# (Gottlieb2022, Valbuena2022); 70–100% is also the range oximeters are validated over.
SATURATION_RANGE: tuple[float, float] = (70, 100)  # % (SpO2 and SaO2)

# Heart rate, respiratory rate, MAP and temperature use Sato2025's ranges (Methods, Study
# samples), the only published ranges for these covariates in an SpO2-SaO2 study.
VITAL_RANGES: dict[str, tuple[float, float]] = {
    "heart_rate": (30, 140),                # bpm (Sato2025)
    "respiratory_rate": (5, 50),            # breaths/min (Sato2025)
    "mean_arterial_pressure": (50, 180),    # mmHg (Sato2025)
    "temperature": (32, 42),                # °C, after converting °F (Sato2025)
    "fio2": (21, 100),                      # %, after converting fractions; 21% is room air
    "weight": (20, 400),                    # kg
    "height": (100, 250),                   # cm
}

LAB_RANGES: dict[str, tuple[float, float]] = {
    "hemoglobin": (1, 25),                  # g/dL
    "hemoglobin_blood_gas": (1, 25),        # g/dL
    "creatinine": (0.1, 30),                # mg/dL
    "lactate": (0.1, 30),                   # mmol/L
    "ph": (6.5, 8.0),
    "pco2": (5, 200),                       # mmHg
    "po2": (10, 800),                       # mmHg
    "albumin": (0.5, 10),                   # g/dL
    "bilirubin_total": (0, 100),            # mg/dL
    "carboxyhemoglobin": (0, 100),          # %
    "methemoglobin": (0, 100),              # %
}

# Highest plausible infusion rate per vasopressor (in its harmonized unit)
VASOPRESSOR_MAX_RATE: dict[str, tuple[float, str]] = {
    "norepinephrine": (5, "mcg/kg/min"),
    "epinephrine": (5, "mcg/kg/min"),
    "phenylephrine": (20, "mcg/kg/min"),
    "dopamine": (50, "mcg/kg/min"),
    "vasopressin": (10, "units/hour"),
}

PATIENT_WEIGHT_RANGE: tuple[float, float] = (20, 400)  # kg, inputevents/procedureevents patientweight

RACE_GROUPS: dict[str, str] = {"WHITE": "White", "BLACK": "Black", "HISPANIC": "Hispanic",
                               "SOUTH AMERICAN": "Hispanic", "ASIAN": "Asian"}
RACE_UNKNOWN: frozenset[str] = frozenset({"UNKNOWN", "UNABLE TO OBTAIN", "PATIENT DECLINED TO ANSWER"})


# ==== CHANGE RECORDS ====
def _change(table: str, action: str, rows: int, rule: str, column: str = "", variable: str = "",
            detail: str = "") -> Change:
    """ One cleaning change. `action` is one of dropped_rows, set_missing, converted,
    relabeled, derived; `rows` is how many rows it touched. """
    return {"table": table, "variable": variable, "column": column, "action": action,
            "rows": int(rows), "rule": rule, "detail": detail}


def _drop(df: pd.DataFrame, mask: pd.Series, table: str, rule: str, column: str = "",
          variable: str = "", detail: str = "") -> tuple[pd.DataFrame, Change]:
    mask = mask.fillna(False).astype(bool)
    return (df.loc[~mask].copy(),
            _change(table, "dropped_rows", int(mask.sum()), rule, column, variable, detail))


def _set_missing(df: pd.DataFrame, mask: pd.Series, columns: list[str], table: str, rule: str,
                 variable: str = "", detail: str = "") -> Change:
    mask = mask.fillna(False).astype(bool)
    df.loc[mask, columns] = np.nan
    return _change(table, "set_missing", int(mask.sum()), rule, ", ".join(columns), variable, detail)


def _outside(values: pd.Series, low: float, high: float) -> pd.Series:
    return values.notna() & ~values.between(low, high)


def _drop_missing_and_outside(df: pd.DataFrame, table: str, ranges: dict[str, tuple[float, float]],
                              column: str = "valuenum") -> tuple[pd.DataFrame, list[Change]]:
    """ Per variable: drop rows without a number, then rows outside its plausible range. """
    changes: list[Change] = []
    for variable, (low, high) in ranges.items():
        is_variable: pd.Series = df["variable"].eq(variable)
        df, change = _drop(df, is_variable & df[column].isna(), table,
                           f"{column} missing", column, variable)
        changes.append(change)
        is_variable = df["variable"].eq(variable)
        df, change = _drop(df, is_variable & _outside(df[column], low, high), table,
                           f"{column} outside plausible range [{low:g}, {high:g}]", column, variable,
                           _range_detail(df.loc[is_variable, column], low, high))
        changes.append(change)
    return df, changes


def _range_detail(values: pd.Series, low: float, high: float) -> str:
    """ How many values were below / above the range, and the extremes. """
    below, above = values[values < low], values[values > high]
    parts: list[str] = []
    if not below.empty:
        parts.append(f"{len(below):,} below (min {below.min():g})")
    if not above.empty:
        parts.append(f"{len(above):,} above (max {above.max():g})")
    return "; ".join(parts)


def _drop_duplicates(df: pd.DataFrame, table: str, key: list[str]) -> tuple[pd.DataFrame, Change]:
    duplicated: pd.Series = df.duplicated(subset=key, keep="first")
    return _drop(df, duplicated, table, f"duplicate of an earlier row on ({', '.join(key)})")


def _uom(df: pd.DataFrame, column: str = "valueuom") -> pd.Series:
    return df[column].astype("string").str.strip().fillna("")


# ==== CLEANING FUNCTIONS (one per study table) ====
def clean_patients(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ No changes. anchor_age is capped at 91 by MIMIC de-identification (ages > 89). """
    return df, []


def clean_encounters(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ Derive `race_group` (White, Black, Hispanic, Asian, Other, Unknown) from the 33
    raw MIMIC race categories, as in the race-stratified literature (Wong2021). The raw
    `race` column is kept. """
    table = "encounters"
    race: pd.Series = df["race"].astype("string").str.strip().str.upper()
    group: pd.Series = pd.Series("Other", index=df.index, dtype="string")
    for prefix, name in RACE_GROUPS.items():
        group = group.mask(race.str.startswith(prefix, na=False), name)
    group = group.mask(race.isin(RACE_UNKNOWN) | race.isna(), "Unknown")
    df = df.copy()
    df["race_group"] = group
    changes: list[Change] = []
    for name, rows in df.groupby("race_group", sort=True):
        raw: list[str] = sorted(rows["race"].astype("string").fillna("<missing>").unique())
        changes.append(_change(table, "derived", len(rows), f"race_group = {name}", "race_group", "race",
                               f"from {len(raw)} raw categories: {'; '.join(raw)}"))
    return df, changes


def clean_icustays(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ No changes; stays without an outtime are kept (only intime is used for timing). """
    return df, []


def clean_diagnoses(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ No changes; mapping ICD-9 and ICD-10 to comorbidities is feature engineering. """
    return df, []


def _clean_saturation(df: pd.DataFrame, table: str, key: list[str]) -> tuple[pd.DataFrame, list[Change]]:
    changes: list[Change] = []
    df, change = _drop(df, df["valuenum"].isna(), table, "valuenum missing", "valuenum")
    changes.append(change)
    low, high = SATURATION_RANGE
    detail: str = _range_detail(df["valuenum"], low, high)
    df, change = _drop(df, _outside(df["valuenum"], low, high), table,
                       f"valuenum outside plausible range [{low:g}, {high:g}] %", "valuenum", detail=detail)
    changes.append(change)
    df, change = _drop_duplicates(df, table, key)
    changes.append(change)
    return df, changes


def clean_spo2(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ Drop SpO2 rows without a number or outside 70–100%, then duplicate readings. """
    return _clean_saturation(df, "spo2", [pid, "stay_id", "itemid", "charttime", "valuenum"])


def clean_sao2(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ Drop SaO2 rows without a number or outside 70–100%, then duplicate results. """
    return _clean_saturation(df, "sao2", [pid, "specimen_id", "itemid"])


def clean_vitals(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ Harmonize temperature to °C and FiO2 to %, drop impossible values, drop duplicates.

    Temperature: the °F item is converted to °C and relabeled as the °C item. A value in
    the °C item that is only plausible in °F (77–113) is treated as °F and converted; a
    value in the °F item that is only plausible in °C (25–45) is kept as °C.
    FiO2: values in (0, 1] are fractions and are converted to %."""
    table = "vitals"
    df = df.copy()
    changes: list[Change] = []
    value: pd.Series = df["valuenum"]
    uom: pd.Series = _uom(df)

    # --- Temperature to °C ---
    temperature: pd.Series = df["variable"].eq("temperature")
    is_f: pd.Series = temperature & uom.str.endswith("F")
    is_c: pd.Series = temperature & uom.str.endswith("C")
    f_item_but_celsius: pd.Series = is_f & value.between(25, 45)
    c_item_but_fahrenheit: pd.Series = is_c & value.between(77, 113)
    to_celsius: pd.Series = (is_f & ~f_item_but_celsius) | c_item_but_fahrenheit
    df.loc[to_celsius, "valuenum"] = (value[to_celsius] - 32) * 5 / 9
    df.loc[to_celsius, "value"] = df.loc[to_celsius, "valuenum"].round(1).astype(str)
    changes += [
        _change(table, "converted", int((is_f & ~f_item_but_celsius).sum()), "°F item converted to °C",
                "valuenum", "temperature", "C = (F - 32) * 5/9"),
        _change(table, "converted", int(c_item_but_fahrenheit.sum()),
                "°C item with a value only plausible in °F (77–113) converted to °C", "valuenum", "temperature"),
        _change(table, "converted", int(f_item_but_celsius.sum()),
                "°F item with a value only plausible in °C (25–45) kept as °C", "valuenum", "temperature"),
    ]
    celsius_items: pd.Series = df.loc[is_c, "itemid"]
    if is_f.any() and not celsius_items.empty:
        celsius_itemid = celsius_items.mode().iloc[0]
        df.loc[is_f, "itemid"] = celsius_itemid
        changes.append(_change(table, "relabeled", int(is_f.sum()), f"°F item relabeled as the °C item {celsius_itemid}",
                               "itemid", "temperature"))
    df.loc[temperature, "valueuom"] = "°C"

    # --- FiO2 to % ---
    fio2: pd.Series = df["variable"].eq("fio2")
    fraction: pd.Series = fio2 & value.gt(0) & value.le(1)
    df.loc[fraction, "valuenum"] = value[fraction] * 100
    df.loc[fraction, "value"] = df.loc[fraction, "valuenum"].round(0).astype(str)
    changes.append(_change(table, "converted", int(fraction.sum()), "FiO2 fraction in (0, 1] converted to %",
                           "valuenum", "fio2"))
    unitless: pd.Series = fio2 & _uom(df).eq("")
    df.loc[fio2, "valueuom"] = "%"
    changes.append(_change(table, "relabeled", int(unitless.sum()), "FiO2 unit missing, set to %", "valueuom", "fio2"))

    # --- Impossible values, then duplicates ---
    df, range_changes = _drop_missing_and_outside(df, table, VITAL_RANGES)
    changes += range_changes
    df, change = _drop_duplicates(df, table, [pid, "stay_id", "itemid", "charttime", "valuenum"])
    changes.append(change)
    return df, changes


def clean_labs(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ Harmonize albumin to g/dL, drop impossible values, and drop duplicates.

    Albumin labeled mg/dL is converted (/1000) when that lands in the plausible g/dL range;
    a value already in that range is a g/dL result with a wrong label and is relabeled.
    Note: an empty `flag` means NOT abnormal (MIMIC only writes "abnormal"); it is not
    missing data and is left as is."""
    table = "labs"
    df = df.copy()
    changes: list[Change] = []
    albumin: pd.Series = df["variable"].eq("albumin")
    low, high = LAB_RANGES["albumin"]
    milligrams: pd.Series = albumin & _uom(df).eq("mg/dL")
    convert: pd.Series = milligrams & (df["valuenum"] / 1000).between(low, high)
    relabel: pd.Series = milligrams & ~convert & df["valuenum"].between(low, high)
    df.loc[convert, "valuenum"] = df.loc[convert, "valuenum"] / 1000
    df.loc[convert, "value"] = df.loc[convert, "valuenum"].round(1).astype(str)
    df.loc[milligrams, "valueuom"] = "g/dL"
    changes += [
        _change(table, "converted", int(convert.sum()), "albumin converted from mg/dL to g/dL", "valuenum",
                "albumin", "/ 1000"),
        _change(table, "relabeled", int(relabel.sum()),
                f"albumin labeled mg/dL but value already in the g/dL range [{low:g}, {high:g}]; unit corrected",
                "valueuom", "albumin"),
    ]
    other_unit: pd.Series = albumin & ~_uom(df).isin(["g/dL"])
    if other_unit.any():
        raise ValueError(f"albumin in unexpected units {sorted(_uom(df)[other_unit].unique())}; add a conversion")
    df, range_changes = _drop_missing_and_outside(df, table, LAB_RANGES)
    changes += range_changes
    df, change = _drop_duplicates(df, table, [pid, "specimen_id", "itemid"])
    changes.append(change)
    return df, changes


def _clean_patientweight(df: pd.DataFrame, table: str) -> Change:
    low, high = PATIENT_WEIGHT_RANGE
    return _set_missing(df, _outside(df["patientweight"], low, high), ["patientweight"], table,
                        f"patientweight outside plausible range [{low:g}, {high:g}] kg",
                        detail=_range_detail(df["patientweight"], low, high))


def clean_vasopressors(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ Harmonize amount to mg (vasopressin: units) and rate to mcg/kg/min (vasopressin:
    units/hour); set impossible weights, negative amounts/rates, and rates above the
    plausible maximum to missing. Rows are kept: the infusion interval is still valid."""
    table = "vasopressors"
    df = df.copy()
    changes: list[Change] = [_clean_patientweight(df, table)]

    mcg_amount: pd.Series = _uom(df, "amountuom").eq("mcg")
    df.loc[mcg_amount, "amount"] = df.loc[mcg_amount, "amount"] / 1000
    df.loc[mcg_amount, "amountuom"] = "mg"
    changes.append(_change(table, "converted", int(mcg_amount.sum()), "amount converted from mcg to mg", "amount",
                           detail=", ".join(sorted(df.loc[mcg_amount, "variable"].unique()))))

    per_minute: pd.Series = _uom(df, "rateuom").eq("mcg/min")
    df.loc[per_minute, "rate"] = df.loc[per_minute, "rate"] / df.loc[per_minute, "patientweight"]
    df.loc[per_minute, "rateuom"] = "mcg/kg/min"
    changes.append(_change(table, "converted", int(per_minute.sum()),
                           "rate converted from mcg/min to mcg/kg/min using patientweight", "rate",
                           detail=", ".join(sorted(df.loc[per_minute, "variable"].unique()))))

    units_per_minute: pd.Series = _uom(df, "rateuom").eq("units/min")
    df.loc[units_per_minute, "rate"] = df.loc[units_per_minute, "rate"] * 60
    df.loc[units_per_minute, "rateuom"] = "units/hour"
    changes.append(_change(table, "converted", int(units_per_minute.sum()),
                           "rate converted from units/min to units/hour", "rate", "vasopressin"))

    for column in ("amount", "rate"):
        changes.append(_set_missing(df, df[column] < 0, [column], table, f"{column} negative",
                                    detail=_range_detail(df[column], 0, np.inf)))
    for variable, (maximum, unit) in VASOPRESSOR_MAX_RATE.items():
        is_drug: pd.Series = df["variable"].eq(variable)
        wrong_unit: pd.Series = is_drug & _uom(df, "rateuom").ne(unit)
        if wrong_unit.any():
            raise ValueError(f"{variable} has rates in {sorted(_uom(df, 'rateuom')[wrong_unit].unique())}, "
                             f"expected {unit}; add a conversion")
        too_high: pd.Series = is_drug & df["rate"].gt(maximum)
        changes.append(_set_missing(df, too_high, ["rate", "amount"], table,
                                    f"rate above plausible maximum {maximum:g} {unit}", variable,
                                    _range_detail(df.loc[is_drug, "rate"], -np.inf, maximum)))
    return df, changes


def clean_ventilation(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ Convert durations (`value`) to minutes, drop intervals that end before they start,
    and set impossible weights to missing. """
    table = "ventilation"
    df = df.copy()
    changes: list[Change] = [_clean_patientweight(df, table)]
    uom: pd.Series = _uom(df)
    for unit, factor in (("hour", 60), ("day", 1440)):
        is_unit: pd.Series = uom.eq(unit)
        df.loc[is_unit, "value"] = df.loc[is_unit, "value"] * factor
        changes.append(_change(table, "converted", int(is_unit.sum()), f"duration converted from {unit} to min",
                               "value", detail=f"x {factor}"))
    other: pd.Series = ~uom.isin(["min", "hour", "day"])
    if other.any():
        raise ValueError(f"ventilation durations in unknown units {sorted(uom[other].unique())}")
    df["valueuom"] = "min"
    df, change = _drop(df, parse_datetimes(df["endtime"]) <= parse_datetimes(df["starttime"]), table,
                       "endtime not after starttime", "endtime")
    changes.append(change)
    return df, changes


CLEANERS: dict[str, Callable[[pd.DataFrame], tuple[pd.DataFrame, list[Change]]]] = {
    "patients": clean_patients,
    "encounters": clean_encounters,
    "icustays": clean_icustays,
    "diagnoses": clean_diagnoses,
    "spo2": clean_spo2,
    "sao2": clean_sao2,
    "vitals": clean_vitals,
    "labs": clean_labs,
    "vasopressors": clean_vasopressors,
    "ventilation": clean_ventilation,
}


# ==== PIPELINE ====
@functools.cache
def _column_types(source_table: str) -> dict[str, str]:
    return load_analysis_types().get(source_table, {})


def coerce_types(table: str, df: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ Convert columns stored as text to the type config/mimic_iv_3_1_types.yml gives them
    (numerical -> number, date -> datetime). Text that cannot be parsed becomes missing
    and is recorded with examples; blank text is already missing and is not counted.

    ID columns stay text, but an ID written as a float ("21234567.0", from a source column
    that had missing values) is rewritten as "21234567" so it joins with the same ID in
    other tables. """
    changes: list[Change] = []
    df = df.copy()
    for column, kind in _column_types(STUDY_SOURCE_TABLES[table]).items():
        if column not in df.columns:
            continue

        # --- IDs: float-formatted text -> integer text ---
        if kind == "id" and not pd.api.types.is_numeric_dtype(df[column]):
            text: pd.Series = df[column].astype("string").str.strip()
            float_text: pd.Series = text.str.fullmatch(r"\d+\.0+", na=False)
            if float_text.any():
                df[column] = text.str.replace(r"^(\d+)\.0+$", r"\1", regex=True)
                examples: str = ", ".join(repr(v) for v in text[float_text].head(3))
                changes.append(_change(table, "converted", int(float_text.sum()),
                                       "ID stored as float text, trailing .0 removed so it joins across tables",
                                       column, detail=f"e.g. {examples}"))
            continue

        if kind not in ("numerical", "date"):
            continue
        values: pd.Series = df[column]
        if (kind == "numerical" and pd.api.types.is_numeric_dtype(values)) or \
                (kind == "date" and pd.api.types.is_datetime64_any_dtype(values)):
            continue
        text: pd.Series = values.astype("string").str.strip()
        present: pd.Series = text.notna() & text.ne("")
        converted: pd.Series = (pd.to_numeric(text, errors="coerce") if kind == "numerical"
                                else parse_datetimes(text))
        df[column] = converted
        changes.append(_change(table, "converted", int(present.sum()),
                               f"stored as text, converted to {'numbers' if kind == 'numerical' else 'datetimes'}",
                               column))
        unparseable: pd.Series = present & converted.isna()
        examples: str = ", ".join(repr(v) for v in text[unparseable].value_counts().head(5).index)
        changes.append(_change(table, "set_missing", int(unparseable.sum()),
                               f"text could not be parsed as {'a number' if kind == 'numerical' else 'a datetime'}",
                               column, detail=f"most common: {examples}" if examples else ""))
    return df, changes


def clean_table(table: str, raw: pd.DataFrame) -> tuple[pd.DataFrame, list[Change]]:
    """ Convert column types, run one table's cleaner, and check that its dropped-row
    counts account exactly for the rows that disappeared. Returns the cleaned table and
    its change records, ending with a rows-before/after record. """
    typed, type_changes = coerce_types(table, raw)
    cleaned, changes = CLEANERS[table](typed)
    changes = [*type_changes, *changes]
    dropped: int = sum(int(c["rows"]) for c in changes if c["action"] == "dropped_rows")
    if len(raw) - dropped != len(cleaned):
        raise RuntimeError(f"clean_{table}: {len(raw):,} rows - {dropped:,} recorded drops != "
                           f"{len(cleaned):,} cleaned rows; a cleaner dropped rows without recording them")
    total = _change(table, "total", len(cleaned), "rows after cleaning",
                    detail=f"{len(raw):,} raw rows, {dropped:,} dropped ({100 * dropped / max(len(raw), 1):.2f}%)")
    return cleaned, [*changes, total]


def _fingerprint(blood_gas_dir: Path) -> dict[str, object]:
    """ p05's own code and p04's raw tables; a change in either re-runs the cleaning. """
    return {"p05_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "raw_tables": {table: [(blood_gas_dir / f"{table}.parquet").stat().st_size,
                                   (blood_gas_dir / f"{table}.parquet").stat().st_mtime_ns]
                           for table in STUDY_SOURCE_TABLES}}


def p05_clean_data(overwrite: bool = False) -> None:
    """ Clean every study table (skipped when outputs are current) and summarize them
    (skipped per table when its summary exists). `overwrite=True` deletes all previous
    p05 outputs first. """

    all_paths: dict[str, Path] = load_paths()  # every directory comes from config.yml
    data_dir: Path = all_paths["curated_dir"]
    blood_gas_dir: Path = all_paths["blood_gas_dir"]
    cleaned_dir: Path = all_paths["cleaned_dir"]
    metrics_dir: Path = all_paths["cleaned_metrics_dir"]
    summary_dir: Path = all_paths["cleaned_summary_dir"]
    changes_fp: Path = metrics_dir / "cleaning_changes.csv"
    settings_fp: Path = metrics_dir / "run_settings.json"
    # Only p05's own outputs: cleaned_dir also holds later steps' folders (see config.yml)
    own_outputs: list[Path] = [*(cleaned_dir / f"{table}.parquet" for table in STUDY_SOURCE_TABLES),
                               metrics_dir, summary_dir]

    def delete_own_outputs() -> None:
        for path in own_outputs:
            if path.exists():
                _delete(path)

    missing_raw: list[str] = [table for table in STUDY_SOURCE_TABLES
                              if not (blood_gas_dir / f"{table}.parquet").exists()]
    if missing_raw:
        raise FileNotFoundError(f"p04 study tables missing from {blood_gas_dir}: {missing_raw}; run p04 first")
    if overwrite:
        delete_own_outputs()

    # --- 1. Clean ---
    fingerprint: dict[str, object] = _fingerprint(blood_gas_dir)
    saved: object = json.loads(settings_fp.read_text(encoding="utf-8")) if settings_fp.exists() else None
    outputs: list[Path] = [*(cleaned_dir / f"{table}.parquet" for table in STUDY_SOURCE_TABLES), changes_fp]
    if saved == fingerprint and all(path.exists() for path in outputs):
        print(f"Cleaning skipped, cleaned tables are current in {cleaned_dir}", flush=True)
    else:
        if any(path.exists() for path in own_outputs):
            print("Cleaning re-run: p05's code or p04's tables changed since the last run", flush=True)
            delete_own_outputs()
        cleaned_dir.mkdir(parents=True, exist_ok=True)
        metrics_dir.mkdir(parents=True, exist_ok=True)
        all_changes: list[Change] = []
        for table in STUDY_SOURCE_TABLES:
            print(f"Cleaning {table}", flush=True)
            raw: pd.DataFrame = load_df(files=str(blood_gas_dir / f"{table}.parquet"))
            cleaned, changes = clean_table(table, raw)
            write_df(df=cleaned, write_fp=str(cleaned_dir / f"{table}.parquet"))
            all_changes += changes
        changes_df = pd.DataFrame(all_changes)
        print("Cleaning changes:\n" + changes_df.loc[changes_df["rows"] > 0, ["table", "variable", "column", "action",
                                                                               "rows", "rule"]].to_string(index=False),
              flush=True)
        # Written last: their presence marks the cleaning as complete
        write_df(df=changes_df, write_fp=str(changes_fp))
        settings_fp.write_text(json.dumps(fingerprint, indent=2), encoding="utf-8")

    # --- 2. Summaries of the cleaned tables (skips tables already summarized) ---
    summarize_study_data(data_dir=data_dir, blood_gas_dir=cleaned_dir, output_dir=summary_dir)
    summary_dir.mkdir(parents=True, exist_ok=True)
    write_df(df=load_df(files=str(changes_fp)), write_fp=str(summary_dir / "cleaning_changes.csv"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overwrite", action="store_true",
                        help="Delete all previous p05 outputs and rebuild. Without it, current outputs are skipped.")
    args = parser.parse_args()

    if not (load_paths()["status_dir"] / "p04_success.txt").is_file():
        parser.error("p04 has not completed successfully; run the cohort extraction first")

    p05_clean_data(overwrite=args.overwrite)
    print("p05 completed successfully.", flush=True)

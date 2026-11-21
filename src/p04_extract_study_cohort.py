"""
The study requires patients with at least one arterial blood gas that has a pulse oximeter
reading within the TIMEDIFF_MINS minutes before it (SpO2 before the ABG, as in Wong2021 and BOLD).

This script extracts the study cohort and provides summary statistics of the available data.
No cleaning happens here: data quality is summarized first, and issues are fixed later.

Steps
-----
1. Create a cohort file with one row per patient

2. Write one file per study table to blood_gas_dir, filtered to cohort patients:
   - per-patient tables (PATIENT_TABLES): patients, encounters, icustays, diagnoses
   - spo2 and sao2 (arterial specimens only)
   - long event tables filtered to the study variables (EVENT_TABLES): vitals, labs,
     vasopressors, ventilation. Variable choices are justified in literature/.
   Metrics go to blood_gas_dir/metrics: study_metrics.csv, variable_itemids.csv,
   variable_coverage.csv

3. Summarize and visualize every row of each study table in blood_gas_dir/summary
"""

from __future__ import annotations

import argparse
import os
import re
from dataclasses import dataclass
from pathlib import Path
from concurrent.futures import Future, ProcessPoolExecutor, as_completed

import pandas as pd
import numpy as np
import pyarrow.parquet as pq
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from consts import pid
from project_config import load_paths
from data_utilities.FileHandling.io import get_files, load_df, write_df
from data_utilities.Analysis.summarize_dataset import write_dataset_summary
from data_utilities.Analysis.summarize_df import summarize_df
from data_utilities.Analysis.visualize_df import iter_visualizations
from p03_analyze_data import ITEM_LOOKUP_TABLES, load_analysis_types, load_item_names

# TIMEDIFF_MINS = 5
TIMEDIFF_MINS = 30

# Per-patient tables copied whole for cohort patients: study table -> curated MIMIC table.
PATIENT_TABLES: dict[str, str] = {"patients": "patients",
                                  "encounters": "admissions",
                                  "icustays": "icustays",
                                  "diagnoses": "diagnoses_icd"}


@dataclass(frozen=True)
class EventVariable:
    """ One clinical variable in a long event table, found by its dictionary label(s).

    `labels` are matched case-insensitively against `d_items` / `d_labitems`.
    `evidence` names the supporting entries in literature/papers.md."""
    name: str
    labels: frozenset[str]
    evidence: str


def _var(name: str, *labels: str, evidence: str) -> EventVariable:
    return EventVariable(name=name, labels=frozenset(labels), evidence=evidence)


# Long event tables, filtered to cohort patients AND to these variables:
# study table -> (curated MIMIC table, variables). Rationale: literature/clinical_variables.md
EVENT_TABLES: dict[str, tuple[str, tuple[EventVariable, ...]]] = {
    "vitals": ("chartevents", (
        _var("heart_rate", "heart rate", evidence="Martins2024, Sato2025"),
        _var("respiratory_rate", "respiratory rate", evidence="Mettler2024, Martins2024"),
        _var("temperature", "temperature fahrenheit", "temperature celsius",
             evidence="Martins2024, two-centre study"),
        _var("mean_arterial_pressure", "arterial blood pressure mean", "non invasive blood pressure mean",
             evidence="Martins2024, Sato2025"),
        _var("fio2", "inspired o2 fraction", evidence="Gottlieb2022, COVID ICU study"),
        _var("weight", "admission weight (kg)", evidence="Sato2025 (BMI)"),
        _var("height", "height (cm)", evidence="Sato2025 (BMI)"),
    )),
    # Restricted to blood specimens
    "labs": ("labevents", (
        _var("lactate", "lactate", evidence="Martins2024, sepsis ED study"),
        _var("hemoglobin", "hemoglobin", evidence="Mettler2024, Martins2024"),
        _var("pco2", "pco2", evidence="Mettler2024"),
        _var("po2", "po2", evidence="COVID ICU study (PaO2/FiO2)"),
        _var("ph", "ph", evidence="sepsis ED study (acidosis)"),
        _var("creatinine", "creatinine", evidence="Mettler2024, Martins2024"),
        _var("albumin", "albumin", evidence="Martins2024"),
        _var("carboxyhemoglobin", "carboxyhemoglobin", evidence="narrative reviews (dyshemoglobins)"),
        _var("methemoglobin", "methemoglobin", evidence="narrative reviews (dyshemoglobins)"),
        _var("bilirubin_total", "bilirubin, total", evidence="narrative reviews"),
    )),
    "vasopressors": ("inputevents", tuple(
        _var(drug, drug, evidence="Sato2025, ECMO studies")
        for drug in ("norepinephrine", "epinephrine", "phenylephrine", "vasopressin", "dopamine")
    )),
    "ventilation": ("procedureevents", (
        _var("invasive_ventilation", "invasive ventilation", evidence="Sato2025, COVID ICU study"),
        _var("noninvasive_ventilation", "non-invasive ventilation", evidence="Sato2025, COVID ICU study"),
    )),
}

# Every study table written by this script, mapped to the MIMIC table it was filtered from.
STUDY_SOURCE_TABLES: dict[str, str] = {
    **PATIENT_TABLES,
    "spo2": "chartevents",
    "sao2": "labevents",
    **{table: source for table, (source, _) in EVENT_TABLES.items()},
}

# Every cohort patient must appear in these tables.
CORE_TABLES: tuple[str, ...] = ("patients", "encounters", "spo2", "sao2")


@dataclass(frozen=True)
class OxygenItemIDs:
    spo2: frozenset[str]
    sao2: frozenset[str]
    specimen_type: frozenset[str]

def _clean_str_series(series: pd.Series, cutdown_whitespace: bool = False) -> pd.Series[str]:
    """ Normalize a Pandas series by stripping whitespace and applying `.str.casefold()`.
    
    Pass `cutdown_whitespace` to replace each run of whitespace with a single space."""
    _s: pd.Series[str] = series.astype("string").str.strip().str.casefold()

    if cutdown_whitespace:
        _s = _s.str.replace(r"\s+", " ", regex=True)

    return _s


def _itemids(df: pd.DataFrame, 
             labels: set[str], 
             *,
             blood_gas: bool = False) -> frozenset[str]:
    """ Returns the set of `itemid` that matches any of the `labels` provided. """

    selected: pd.DataFrame = df.loc[
        _clean_str_series(df["label"], cutdown_whitespace=True).isin(labels)
    ].copy()

    if blood_gas:
        fluid: pd.Series[str] = _clean_str_series(selected["fluid"])
        category: pd.Series[str] = _clean_str_series(selected["category"])
        selected = selected.loc[fluid.eq("blood") & category.isin({"blood gas", "abg"})]

    ids = frozenset(selected["itemid"].dropna().astype("string").str.strip()) - {""}
    if not ids:
        raise ValueError(f"No itemid found for labels {sorted(labels)} in the curated df")

    return ids


def load_oxygen_itemids(data_dir: Path) -> OxygenItemIDs:
    """Resolve SpO2, blood-gas saturation, and specimen item IDs by name."""

    item_files: list[str] = get_files(data_dir=data_dir, file_type="d_items")
    icu: pd.DataFrame = load_df(files=item_files, usecols=["itemid", "label"])

    lab_item_files: list[str] = get_files(data_dir=data_dir, file_type="d_labitems")
    labs: pd.DataFrame = load_df(files=lab_item_files, usecols=["itemid", "label", "fluid", "category"])
    
    return OxygenItemIDs(
        spo2=_itemids(icu, {"o2 saturation pulseoxymetry"}),
        sao2=_itemids(labs, {"oxygen saturation"}, blood_gas=True),
        specimen_type=_itemids(labs, {"specimen", "specimen type"}, blood_gas=True),
    )


def load_event_itemids(data_dir: Path) -> pd.DataFrame:
    """ Resolve every `EVENT_TABLES` variable to item IDs by label.

    Lab variables are restricted to blood specimens, and ICU variables to items recorded
    in their own source table (`d_items.linksto`). Returns one row per matched item with
    columns `table`, `variable`, `itemid`, `label`, `category`, `evidence`. Raises if any
    variable matches nothing, so a wrong label fails before the long extraction starts."""

    icu: pd.DataFrame = load_df(files=get_files(data_dir=data_dir, file_type="d_items"),
                                usecols=["itemid", "label", "linksto", "category"])
    labs: pd.DataFrame = load_df(files=get_files(data_dir=data_dir, file_type="d_labitems"),
                                 usecols=["itemid", "label", "fluid", "category"])

    records: list[dict[str, str]] = []
    missing: list[str] = []
    for table, (source, variables) in EVENT_TABLES.items():
        if source == "labevents":
            items: pd.DataFrame = labs.loc[_clean_str_series(labs["fluid"]).eq("blood")]
        else:
            items = icu.loc[_clean_str_series(icu["linksto"]).eq(source)]
        item_labels: pd.Series = _clean_str_series(items["label"], cutdown_whitespace=True)

        for variable in variables:
            matched: pd.DataFrame = items.loc[item_labels.isin(variable.labels)]
            if matched.empty:
                missing.append(f"{table}.{variable.name} {sorted(variable.labels)}")
            records.extend({"table": table,
                            "variable": variable.name,
                            "itemid": str(row.itemid).strip(),
                            "label": row.label,
                            "category": row.category,
                            "evidence": variable.evidence}
                           for row in matched.itertuples(index=False))

    if missing:
        raise ValueError("No item IDs found for these variables; check their labels against "
                         "d_items / d_labitems:\n  " + "\n  ".join(missing))
    return pd.DataFrame(records)


def _relevant_rows(data_dir: Path, table: str, batch: int, itemids: frozenset[str],
                   columns: list[str] | None = None,
                   pids: np.ndarray | None = None) -> pd.DataFrame:
    """Stream one patient batch and retain only selected measurement concepts.

    Pass `columns=None` to keep every column. Pass `pids` to also keep only those patients."""
    files = [file for file in get_files(str(data_dir), file_type=table, batch=batch)
             if file.endswith(".parquet")]
    if not files:
        raise FileNotFoundError(f"Missing {table} Parquet files for batch {batch}")
    parts = []
    for chunk in load_df(files=files, usecols=columns, chunk_size=50_000):
        keep = chunk["itemid"].astype("string").str.strip().isin(itemids)
        if pids is not None:
            keep &= chunk[pid].isin(pids)
        if keep.any():
            parts.append(chunk.loc[keep].copy())
    if parts:
        return pd.concat(parts, ignore_index=True)
    if columns is None:
        columns = list(pq.ParquetFile(files[0]).schema_arrow.names)
    return pd.DataFrame(columns=columns)

# ==== BATCH FUNCTIONS ====
def find_batch_cohort(data_dir: Path, cache_dir: Path, batch: int,
                      itemids: OxygenItemIDs) -> Path:
    """ Create a cohort file at the cache directory and return the Path. Cohort
    file is one row per patient with at least one arterial blood gas that has a pulse
    oximeter reading within the TIMEDIFF_MINS minutes before it. Columns are `pid`,
    `'batch_num'`."""

    # --- Load SpO2 ---
    spo2_files: list[str] = get_files(data_dir=data_dir, file_type="chartevents", batch=batch)
    spo2: pd.DataFrame = load_df(files=spo2_files, 
                                 usecols=[pid, "charttime", "itemid", "valuenum"],
                                 parse_dates=["charttime"])
    spo2 = spo2[spo2["itemid"].astype("string").str.strip().isin(itemids.spo2)]
    spo2 = spo2.rename(columns={"charttime": "spo2_time"})

    # --- Load SaO2 ---
    labs_files: list[str] = get_files(data_dir=data_dir, file_type="labevents", batch=batch)
    labs: pd.DataFrame = load_df(files=labs_files,
                                 usecols=[pid, "specimen_id", "charttime", "itemid", "valuenum", "value"],
                                 parse_dates=["charttime"])

    labs = labs[labs["itemid"].astype("string").str.strip().isin(itemids.sao2 | itemids.specimen_type)]
    labs = labs.rename(columns={"charttime": "lab_time"})

    cohort = pd.DataFrame(columns=[pid, "batch_num"])

    if not spo2.empty and not labs.empty:
        # -- Arterial Specimen Only --
        specimen: pd.DataFrame = labs.loc[
            labs["itemid"].astype("string").isin(itemids.specimen_type),
            [pid, "specimen_id", "value"]
        ].copy()

        arterial: pd.Series[bool] = specimen["value"].astype("string")\
            .str.strip().str.fullmatch(r"ART\.?|ARTERIAL", case=False, na=False)

        specimen = specimen.loc[arterial, [pid, "specimen_id"]].drop_duplicates()

        # -- SaO2 --
        sao2 = labs.loc[
            labs["itemid"].astype("string").isin(itemids.sao2),
            [pid, "specimen_id", "lab_time", "valuenum"]
        ].copy()

        # Requiring the oxygen saturation to belong to arterial blood
        sao2 = sao2.merge(specimen, 
                        on=[pid, "specimen_id"], 
                        how="inner", 
                        validate="many_to_one")

        spo2["spo2"] = pd.to_numeric(spo2["valuenum"], errors="coerce")
        sao2["sao2"] = pd.to_numeric(sao2["valuenum"], errors="coerce")

        spo2 = spo2.loc[
            # (spo2["spo2"].between(0, 100, inclusive="right") &
            spo2["spo2_time"].notna(), 
            [pid, "spo2_time", "spo2"]
        ]

        sao2 = sao2.loc[
            # sao2["sao2"].between(0, 100, inclusive="right") &
            sao2["lab_time"].notna(), 
            [pid, "lab_time", "sao2"]
        ]

        if not spo2.empty and not sao2.empty:
            # Anchor on each ABG and take the closest SpO2 at or before it, within the
            # window, as in [Wong2021] and BOLD [Matos2024] (literature/papers.md). Taking
            # SpO2 before the draw keeps it from reflecting treatment changed in response
            # to the ABG result, and gives at most one SpO2 per ABG.
            paired_measurements = pd.merge_asof(
                sao2.sort_values("lab_time"), spo2.sort_values("spo2_time"),
                by=pid, left_on="lab_time", right_on="spo2_time",
                direction="backward", tolerance=pd.Timedelta(minutes=TIMEDIFF_MINS),
            )
            cohort = paired_measurements.loc[
                paired_measurements["spo2_time"].notna(),
                [pid]
            ].drop_duplicates()
            cohort["batch_num"] = batch

    output: Path = cache_dir / f"blood_gas_cohort_{batch}.parquet"
    write_df(df=cohort, write_fp=str(output))
    return output


def _patient_rows(data_dir: Path, source: str, batch: int, pids: np.ndarray) -> pd.DataFrame:
    """ Return every row of one batch of a per-patient table that belongs to `pids`. """
    files: list[str] = [file for file in get_files(str(data_dir), file_type=source, batch=batch)
                        if file.endswith(".parquet")]
    if not files:
        raise FileNotFoundError(f"Missing {source} Parquet files for batch {batch}")
    return load_df(files=files, filter_func=lambda df: df.loc[df[pid].isin(pids)])


def _select_variables(rows: pd.DataFrame, item_to_variable: dict[str, str]) -> pd.DataFrame:
    """ Keep the rows whose `itemid` belongs to a study variable and label them in `variable`. """
    itemid: pd.Series = rows["itemid"].astype("string").str.strip()
    selected: pd.DataFrame = rows.loc[itemid.isin(item_to_variable)].copy()
    selected["variable"] = itemid.loc[selected.index].map(item_to_variable)
    return selected.reset_index(drop=True)


def extract_batch_study_data(data_dir: Path,
                             pids: np.ndarray,
                             batch: int,
                             itemids: OxygenItemIDs,
                             event_itemids: dict[str, dict[str, str]]) -> dict[str, pd.DataFrame]:
    """ Filter one batch of the EHR to the study cohort and return every study table,
    keyed by study table name.

    Per-patient tables (`PATIENT_TABLES`) keep all rows for the cohort. Event tables
    (`EVENT_TABLES`) also keep only the study variables, given in `event_itemids` as
    table -> {itemid: variable}. SaO2 rows are restricted to arterial specimens; lab
    variables keep every blood specimen and their `specimen_id`, so blood gas values
    can be matched to the SaO2 specimen later."""

    study: dict[str, pd.DataFrame] = {table: _patient_rows(data_dir, source, batch, pids)
                                      for table, source in PATIENT_TABLES.items()}

    # --- chartevents, read once: SpO2 and vitals ---
    chart: pd.DataFrame = _relevant_rows(data_dir, "chartevents", batch,
                                         itemids.spo2 | frozenset(event_itemids["vitals"]), pids=pids)
    chart_itemid: pd.Series = chart["itemid"].astype("string").str.strip()
    study["spo2"] = chart.loc[chart_itemid.isin(itemids.spo2)].reset_index(drop=True)
    study["vitals"] = _select_variables(chart, event_itemids["vitals"])

    # --- labevents, read once: SaO2 (arterial only) and labs ---
    labs: pd.DataFrame = _relevant_rows(data_dir, "labevents", batch,
                                        itemids.sao2 | itemids.specimen_type | frozenset(event_itemids["labs"]),
                                        pids=pids)
    lab_itemid: pd.Series = labs["itemid"].astype("string").str.strip()

    specimen: pd.DataFrame = labs.loc[lab_itemid.isin(itemids.specimen_type)]
    arterial: pd.Series = specimen["value"].astype("string")\
        .str.strip().str.fullmatch(r"ART\.?|ARTERIAL", case=False, na=False)
    arterial_specimens: pd.DataFrame = specimen.loc[arterial, [pid, "specimen_id"]].drop_duplicates()

    study["sao2"] = labs.loc[lab_itemid.isin(itemids.sao2)].merge(
        arterial_specimens, on=[pid, "specimen_id"], how="inner", validate="many_to_one"
    )
    study["labs"] = _select_variables(labs, event_itemids["labs"])

    # --- Remaining event tables ---
    for table in ("vasopressors", "ventilation"):
        source: str = EVENT_TABLES[table][0]
        rows: pd.DataFrame = _relevant_rows(data_dir, source, batch,
                                            frozenset(event_itemids[table]), pids=pids)
        study[table] = _select_variables(rows, event_itemids[table])

    return study


def p04_extract_study_cohort() -> None:
    """ Rebuild the cohort, study tables, metrics, and summaries from scratch. Whether to
    run at all is decided by the Slurm success marker (setup/p04_extract_study_cohort.slurm)."""

    all_paths: dict[str, Path] = load_paths()

    # --- 1. Create Cohort File ---
    lookup_dir: Path = all_paths["lookup_dir"]
    cohort_fp: Path = lookup_dir / "blood_gas_cohort.parquet"

    cache_dir: Path = lookup_dir / "_cache" / "blood_gas_cohort"
    cache_dir.mkdir(parents=True, exist_ok=True)

    data_dir: Path = all_paths["curated_dir"]

    itemids = load_oxygen_itemids(data_dir)
    print(f"Resolved item IDs: "
          f"SpO2={sorted(itemids.spo2)}, "
          f"SO2={sorted(itemids.sao2)}, "
          f"specimen={sorted(itemids.specimen_type)}")

    chart_files: list[str] = get_files(str(data_dir), file_type="chartevents")
    batches: list[int] = sorted({int(match.group(1)) for file in chart_files
                                 if (match := re.fullmatch(r"chartevents_(\d+)\.parquet", Path(file).name))})
    if not batches:
        raise FileNotFoundError(f"No batched chartevents Parquet files in {data_dir}")

    cohort_files: list[str] = []
    with ProcessPoolExecutor(max_workers=int(os.environ.get("SLURM_CPUS_PER_TASK", "1"))) as executor:
        futures: list[Future[Path]] = [
            executor.submit(find_batch_cohort, 
                            data_dir=data_dir, 
                            cache_dir=cache_dir,
                            batch=batch, 
                            itemids=itemids)
            for batch in batches
        ]
        for future in as_completed(futures):
            cohort_files.append(str(future.result()))

    # Combine and save
    cohort: pd.DataFrame = load_df(files=cohort_files, usecols=[pid, "batch_num"])
    cohort["batch_num"] = cohort["batch_num"].astype("Int64")
    write_df(df=cohort, write_fp=str(cohort_fp))

    # --- 2. Isolate Relevant Data (one file per study table) and Create Metrics ---
    blood_gas_dir: Path = data_dir / "blood_gas_study"
    metrics_dir: Path = blood_gas_dir / "metrics"
    metrics_dir.mkdir(parents=True, exist_ok=True)

    # Record exactly which items each variable was built from, with its literature support
    variable_items: pd.DataFrame = load_event_itemids(data_dir)
    write_df(df=variable_items, write_fp=str(metrics_dir / "variable_itemids.csv"))
    print("Resolved study variables:\n" + variable_items[["table", "variable", "itemid", "label"]]
          .to_string(index=False), flush=True)
    event_itemids: dict[str, dict[str, str]] = {
        table: dict(zip(rows["itemid"], rows["variable"]))
        for table, rows in variable_items.groupby("table")
    }

    parts: dict[str, list[pd.DataFrame]] = {table: [] for table in STUDY_SOURCE_TABLES}
    with ProcessPoolExecutor(max_workers=int(os.environ.get("SLURM_CPUS_PER_TASK", "1"))) as executor:
        futures: list[Future[dict[str, pd.DataFrame]]] = [
            executor.submit(extract_batch_study_data,
                            data_dir=data_dir,
                            pids=batch_cohort_df[pid].unique(),
                            batch=int(batch),
                            itemids=itemids,
                            event_itemids=event_itemids)
            for batch, batch_cohort_df in cohort.groupby(by="batch_num")
        ]
        for future in as_completed(futures):
            for table, df in future.result().items():
                parts[table].append(df)

    study_data: dict[str, pd.DataFrame] = {
        table: pd.concat(dfs, ignore_index=True) for table, dfs in parts.items()
    }
    for table, df in study_data.items():
        write_df(df=df, write_fp=str(blood_gas_dir / f"{table}.parquet"))

    num_patients: int = int(cohort[pid].nunique())
    metrics: dict[str, int] = {"num_patients": num_patients}
    for table, df in study_data.items():
        metrics[f"num_{table}"] = int(len(df))
        metrics[f"{table}_patients"] = int(df[pid].nunique())
    write_df(df=pd.DataFrame([metrics]), write_fp=str(metrics_dir / "study_metrics.csv"))
    print("Study data totals:\n" + pd.Series(metrics).to_string(), flush=True)
    if any(metrics[f"{table}_patients"] != num_patients for table in CORE_TABLES):
        print(f"WARNING: cohort patients are missing from some of {list(CORE_TABLES)}", flush=True)

    # How many cohort patients have each variable at least once
    observed: pd.DataFrame = pd.concat(
        [study_data[table].groupby("variable").agg(rows=(pid, "size"), patients=(pid, "nunique"))
         .reset_index().assign(table=table) for table in EVENT_TABLES],
        ignore_index=True,
    )
    # Keep variables with no rows at all, so a zero is recorded rather than dropped
    coverage: pd.DataFrame = variable_items[["table", "variable"]].drop_duplicates()\
        .merge(observed, on=["table", "variable"], how="left")\
        .fillna({"rows": 0, "patients": 0})\
        .astype({"rows": int, "patients": int})
    coverage["pct_of_cohort"] = (100 * coverage["patients"] / num_patients).round(1)
    coverage = coverage[["table", "variable", "rows", "patients", "pct_of_cohort"]]
    write_df(df=coverage, write_fp=str(metrics_dir / "variable_coverage.csv"))
    print("Variable coverage:\n" + coverage.to_string(index=False), flush=True)

    # --- 3. Data Quality Summary of the Study Data ---
    summarize_study_data(data_dir=data_dir,
                         blood_gas_dir=blood_gas_dir,
                         output_dir=blood_gas_dir / "summary")


def summarize_study_data(data_dir: Path, blood_gas_dir: Path, output_dir: Path) -> None:
    """ Summarize every row of each study table file in `blood_gas_dir`.

    Writes `<table>_summary.xlsx` and per-column figures to `output_dir/<table>`.
    Column types come from the MIMIC table each study table was filtered from, and
    item labels come from the dictionaries in `data_dir`."""

    analysis_types: dict[str, dict[str, str]] = load_analysis_types()
    supported: tuple[str, ...] = ("binary", "categorical", "date", "id", "numerical")

    for table, source_table in STUDY_SOURCE_TABLES.items():
        print(f"Summarizing {table}", flush=True)
        table_dir: Path = output_dir / table
        visuals_dir: Path = table_dir / "visuals"
        visuals_dir.mkdir(parents=True, exist_ok=True)

        types: dict[str, str] = analysis_types.get(source_table, {})
        text_columns: list[str] = [column for column, column_type in types.items() if column_type == "text"]
        df: pd.DataFrame = load_df(files=str(blood_gas_dir / f"{table}.parquet"))
        df = df.drop(columns=["_batch", *text_columns], errors="ignore")

        # Blank strings count as missing, as in summarize_dataset
        string_columns: pd.Index = df.select_dtypes(include=["object", "string"]).columns
        df.loc[:, string_columns] = df.loc[:, string_columns].replace(r"^\s*$", pd.NA, regex=True)

        configured: dict[str, list[str]] = {
            kind: [column for column, column_type in types.items()
                   if column_type == kind and column in df.columns]
            for kind in supported
        }
        lookup_table: str | None = ITEM_LOOKUP_TABLES.get(source_table)
        if lookup_table is not None:
            df["item_name"] = df["itemid"].map(load_item_names(data_dir, lookup_table))
            configured["categorical"].append("item_name")
        if "variable" in df.columns:
            configured["categorical"].append("variable")

        # Long tables mix many items in the same value columns, so their numerical and
        # categorical summaries are per item (e.g. Temperature °F apart from °C)
        grouping: dict = ({"group_by": "item_name", "group_types": ["numerical", "categorical"]}
                          if table in EVENT_TABLES else {})

        summary: dict[str, pd.DataFrame] = summarize_df(df, configured_col_types=configured,
                                                        entire_dataset=True, **grouping)

        # Excel cannot store timezone-aware datetimes
        for sheet in summary.values():
            for column in sheet.columns:
                if isinstance(sheet[column].dtype, pd.DatetimeTZDtype):
                    sheet[column] = sheet[column].dt.tz_localize(None)
        write_dataset_summary(summary, str(table_dir / f"{table}_summary.xlsx"))

        for (column, group), figure in iter_visualizations(df, configured_col_types=configured, **grouping):
            name: str = column if group is None else f"{column}__{group}"
            safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
            figure.savefig(visuals_dir / f"{safe_name}.png", dpi=150)
            plt.close(figure)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args()

    if not (load_paths()["status_dir"] / "p02_success.txt").is_file():
        parser.error("p02 has not completed successfully; run curation first")

    p04_extract_study_cohort()
    print("p04 completed successfully.", flush=True)

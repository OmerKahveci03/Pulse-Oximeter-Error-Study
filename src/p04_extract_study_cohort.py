"""
The study requires patients with at least one pulse oximeter reading with an arterial blood gas
lab within the previous five minutes.

This script extracts the study cohort and provides summary statistics of the available data.

Steps
-----
1. Create a cohort file with one row per patient

2. Isolate all clinical variables involved and write them to blood_gas_dir
"""

from __future__ import annotations

import argparse
import os
import re
from dataclasses import dataclass
from functools import partial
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
from data_utilities.Analysis.summarize_dataset import (summarize_dataset, summarize_distributions,
                                                       write_dataset_summary)
from data_utilities.Analysis.visualize_df import iter_visualizations
from p03_analyze_data import ITEM_LOOKUP_TABLES, load_analysis_types, load_item_names

# Study tables written by this script, mapped to the MIMIC table each was filtered from.
STUDY_SOURCE_TABLES: dict[str, str] = {"encounters": "admissions",
                                       "spo2": "chartevents",
                                       "sao2": "labevents"}

# TIMEDIFF_MINS = 5
TIMEDIFF_MINS = 30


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
    file is one row per patient with a pulse oximeter reading and an arterial blood
    gas lab at most five minutes ago. Columns are `pid`, `'batch_num'`."""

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
            paired_measurements = pd.merge_asof(
                spo2.sort_values("spo2_time"), sao2.sort_values("lab_time"),
                by=pid, left_on="spo2_time", right_on="lab_time",
                direction="backward", tolerance=pd.Timedelta(minutes=TIMEDIFF_MINS),
            )
            cohort = paired_measurements.loc[
                paired_measurements["lab_time"].notna(), 
                [pid]
            ].drop_duplicates()
            cohort["batch_num"] = batch

    output: Path = cache_dir / f"blood_gas_cohort_{batch}.parquet"
    write_df(df=cohort, write_fp=str(output))
    return output


def write_batch_study_data(data_dir: Path,
                           blood_gas_dir: Path,
                           metrics_cache_dir: Path,
                           pids: np.ndarray,
                           batch: int,
                           itemids: OxygenItemIDs) -> dict:
    """ Filter the EHR to only data needed for the study and write to `blood_gas_dir`
    in batched format (`encounters_<batch>`, `spo2_<batch>`, `sao2_<batch>`).
    Create batch-specific metrics at `metrics_cache_dir` to be combined downstream.

    Encounters are MIMIC-IV hospital admissions. SaO2 rows are restricted to
    arterial specimens."""

    # --- Encounters ---
    admission_files: list[str] = [file for file in get_files(str(data_dir), file_type="admissions", batch=batch)
                                  if file.endswith(".parquet")]
    if not admission_files:
        raise FileNotFoundError(f"Missing admissions Parquet files for batch {batch}")
    encounters: pd.DataFrame = load_df(files=admission_files,
                                       filter_func=lambda df: df.loc[df[pid].isin(pids)])

    # --- SpO2 ---
    spo2: pd.DataFrame = _relevant_rows(data_dir, "chartevents", batch, itemids.spo2, pids=pids)

    # --- SaO2 (arterial only) ---
    labs: pd.DataFrame = _relevant_rows(data_dir, "labevents", batch,
                                        itemids.sao2 | itemids.specimen_type, pids=pids)
    lab_itemid: pd.Series = labs["itemid"].astype("string").str.strip()

    specimen: pd.DataFrame = labs.loc[lab_itemid.isin(itemids.specimen_type)]
    arterial: pd.Series = specimen["value"].astype("string")\
        .str.strip().str.fullmatch(r"ART\.?|ARTERIAL", case=False, na=False)
    arterial_specimens: pd.DataFrame = specimen.loc[arterial, [pid, "specimen_id"]].drop_duplicates()

    sao2: pd.DataFrame = labs.loc[lab_itemid.isin(itemids.sao2)].merge(
        arterial_specimens, on=[pid, "specimen_id"], how="inner", validate="many_to_one"
    )

    # --- Write ---
    for name, df in [("encounters", encounters), ("spo2", spo2), ("sao2", sao2)]:
        write_df(df=df, write_fp=str(blood_gas_dir / f"{name}_{batch}.parquet"))

    metrics: dict = {
        "batch_num": batch,
        "num_patients": int(len(pids)),
        "num_encounters": int(len(encounters)),
        "num_spo2": int(len(spo2)),
        "num_sao2": int(len(sao2)),
        # Every cohort patient should appear in all three tables
        "encounters_patients": int(encounters[pid].nunique()),
        "spo2_patients": int(spo2[pid].nunique()),
        "sao2_patients": int(sao2[pid].nunique()),
    }
    write_df(df=pd.DataFrame([metrics]),
             write_fp=str(metrics_cache_dir / f"batch_metrics_{batch}.parquet"))

    return metrics


def p04_extract_study_cohort(overwrite: bool = False):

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

    # --- 2. Isolate Relevant Data and Create Metrics ---
    blood_gas_dir: Path = data_dir / "blood_gas_study"
    metrics_dir: Path = blood_gas_dir / "metrics"
    metrics_cache_dir: Path = metrics_dir / "_cache"

    for _path in [blood_gas_dir, metrics_dir, metrics_cache_dir]:
        _path.mkdir(exist_ok=True)

    with ProcessPoolExecutor(max_workers=int(os.environ.get("SLURM_CPUS_PER_TASK", "1"))) as executor:
        futures: list[Future] = []
        for batch, batch_cohort_df in cohort.groupby(by="batch_num"):
            pids: np.ndarray = batch_cohort_df[pid].unique()

            future: Future = executor.submit(write_batch_study_data,
                                             data_dir=data_dir,
                                             blood_gas_dir=blood_gas_dir,
                                             metrics_cache_dir=metrics_cache_dir,
                                             pids=pids,
                                             batch=int(batch),
                                             itemids=itemids)
            futures.append(future)

        batch_metrics: list[dict] = [future.result() for future in as_completed(futures)]

    metrics: pd.DataFrame = pd.DataFrame(batch_metrics).sort_values("batch_num", ignore_index=True)
    write_df(df=metrics, write_fp=str(metrics_dir / "batch_metrics.parquet"))
    totals: pd.Series = metrics.drop(columns="batch_num").sum()
    print("Study data totals:\n" + totals.to_string(), flush=True)
    patient_counts = totals[["num_patients", "encounters_patients", "spo2_patients", "sao2_patients"]]
    if patient_counts.nunique() != 1:
        print("WARNING: cohort patients are missing from some study tables", flush=True)

    # --- 3. Data Quality Summary of the Study Data ---
    summarize_study_data(data_dir=data_dir,
                         blood_gas_dir=blood_gas_dir,
                         output_dir=blood_gas_dir / "summary")


def _prepare_for_summary(df: pd.DataFrame, item_names: pd.Series | None,
                         drop_columns: list[str]) -> pd.DataFrame:
    """ Drop batching and free-text columns and attach item labels before summarizing. """
    df = df.drop(columns=["_batch", *drop_columns], errors="ignore")
    if item_names is not None:
        df["item_name"] = df["itemid"].map(item_names)
    return df


def summarize_study_data(data_dir: Path, blood_gas_dir: Path, output_dir: Path) -> None:
    """ Summarize every row of every batch of each study table in `blood_gas_dir`.

    Writes `<table>_summary.xlsx` and per-column figures to `output_dir/<table>`.
    Column types come from the MIMIC table each study table was filtered from, and
    item labels come from the dictionaries in `data_dir`."""

    analysis_types: dict[str, dict[str, str]] = load_analysis_types()
    supported: tuple[str, ...] = ("binary", "categorical", "date", "id", "numerical")
    max_workers: int = int(os.environ.get("SLURM_CPUS_PER_TASK", "1"))

    for table, source_table in STUDY_SOURCE_TABLES.items():
        print(f"Summarizing {table}", flush=True)
        table_dir: Path = output_dir / table
        visuals_dir: Path = table_dir / "visuals"
        visuals_dir.mkdir(parents=True, exist_ok=True)

        types: dict[str, str] = analysis_types.get(source_table, {})
        lookup_table: str | None = ITEM_LOOKUP_TABLES.get(source_table)
        item_names = load_item_names(data_dir, lookup_table) if lookup_table else None

        configured: dict[str, list[str]] = {
            kind: [column for column, column_type in types.items() if column_type == kind]
            for kind in supported
        }
        if item_names is not None:
            configured["categorical"].append("item_name")
        text_columns: list[str] = [column for column, column_type in types.items() if column_type == "text"]

        # Patients are batched by subject_id, so subject and admission IDs never span batches.
        summary = summarize_dataset(
            data_dir=str(blood_gas_dir),
            write_dir=str(table_dir),
            file_name=table,
            configured_col_types=configured,
            disjoint_id_columns=[pid, "hadm_id", "stay_id"],
            filter_func=partial(_prepare_for_summary, item_names=item_names, drop_columns=text_columns),
            max_workers=max_workers,
            overwrite=True,  # study data is rebuilt on every run, so batch caches are stale
        )

        files: list[str] = [file for file in get_files(str(blood_gas_dir), file_type=table)
                            if file.endswith(".parquet")]
        date_columns: list[str] = summary["date"]["column"].tolist() if not summary["date"].empty else []
        summary.update(summarize_distributions(files=files, date_columns=date_columns,
                                               id_summary=summary["id"], temp_dir=str(table_dir)))

        # Excel cannot store timezone-aware datetimes
        for sheet in summary.values():
            for column in sheet.columns:
                if isinstance(sheet[column].dtype, pd.DatetimeTZDtype):
                    sheet[column] = sheet[column].dt.tz_localize(None)
        write_dataset_summary(summary, str(table_dir / f"{table}_summary.xlsx"))
        for (column, _group), figure in iter_visualizations(summary):
            safe_column = re.sub(r"[^A-Za-z0-9_.-]", "_", column)
            figure.savefig(visuals_dir / f"{safe_column}.png", dpi=150)
            plt.close(figure)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overwrite", action="store_true", help="Rebuild the cohort and study data")
    args = parser.parse_args()

    if not (load_paths()["status_dir"] / "p02_success.txt").is_file():
        parser.error("p02 has not completed successfully; run curation first")

    p04_extract_study_cohort(overwrite=args.overwrite)
    print("p04 completed successfully.", flush=True)

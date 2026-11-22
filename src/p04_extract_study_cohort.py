"""
The study requires patients with at least one arterial blood gas that has a pulse oximeter
reading within the TIMEDIFF_MINS minutes before it (SpO2 before the ABG, as in Wong2021 and BOLD).

This script extracts the study cohort and provides summary statistics of the available data.
No cleaning happens here: data quality is summarized first, and issues are fixed later.

Steps
-----
1. Create a cohort file with one row per patient

All directories (blood_gas_dir, blood_gas_metrics_dir, ...) are defined in config.yml.

2. Write one file per study table to blood_gas_dir, filtered to cohort patients:
   - per-patient tables (PATIENT_TABLES): patients, encounters, icustays, diagnoses
   - spo2 and sao2 (arterial specimens only)
   - long event tables filtered to the study variables (EVENT_TABLES): vitals, labs,
     vasopressors, ventilation. Variable choices are justified in literature/.
   Metrics go to blood_gas_metrics_dir: study_metrics.csv, variable_itemids.csv,
   variable_coverage.csv

3. Summarize and visualize every row of each study table in blood_gas_summary_dir
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import re
from dataclasses import dataclass
from pathlib import Path
from concurrent.futures import Future, ProcessPoolExecutor, as_completed

import pandas as pd
import numpy as np
import pyarrow.parquet as pq
import yaml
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

# Most frequent values shown in a whole-table categorical chart (enough for every item_name)
MAX_PLOT_CATEGORIES: int = 30

REPO_DIR: Path = Path(__file__).resolve().parents[1]
STUDY_VARIABLES_FP: Path = REPO_DIR / "config" / "study_variables.yml"
PAPERS_FP: Path = REPO_DIR / "literature" / "papers.md"

WINDOW_KEYS: frozenset[str] = frozenset({"before_minutes", "same_specimen", "active_at_abg", "same_admission"})
CONFIDENCE_LEVELS: frozenset[str] = frozenset({"sourced", "sourced_summary", "reasoned"})


@dataclass(frozen=True)
class EventVariable:
    """ One clinical variable in a long event table, as defined in config/study_variables.yml.

    `labels` (and optional `categories`) are matched case-insensitively against
    `d_items` / `d_labitems`. `window` is the timing rule relative to the ABG; `evidence`
    names the supporting entries in literature/papers.md."""
    name: str
    labels: frozenset[str]
    categories: frozenset[str] | None
    window: tuple[tuple[str, int | bool], ...]
    evidence: tuple[str, ...]
    confidence: str


@dataclass(frozen=True)
class EventTable:
    """ A long event table: its curated source, lab fluid, the columns whose meaning depends
    on the item (summarized per item), and its study variables. """
    source: str
    fluid: str | None
    item_columns: tuple[str, ...]
    variables: tuple[EventVariable, ...]


class _UniqueKeyLoader(yaml.SafeLoader):
    """ SafeLoader that raises on duplicate mapping keys instead of keeping the last one. """

    def construct_mapping(self, node, deep=False):
        keys: list = [self.construct_object(key_node, deep=deep) for key_node, _ in node.value]
        duplicates: list = sorted({str(key) for key in keys if keys.count(key) > 1})
        if duplicates:
            raise ValueError(f"{STUDY_VARIABLES_FP.name}: duplicate keys {duplicates} "
                             f"(line {node.start_mark.line + 1})")
        return super().construct_mapping(node, deep=deep)


def _normalized(text: str) -> str:
    """ Same normalization as `_clean_str_series(..., cutdown_whitespace=True)`. """
    return re.sub(r"\s+", " ", text.strip().casefold())


def _require(condition: bool, where: str, message: str) -> None:
    if not condition:
        raise ValueError(f"{STUDY_VARIABLES_FP.name}: {where}: {message}")


def _string_list(value: object, where: str) -> list[str]:
    _require(isinstance(value, list) and bool(value)
             and all(isinstance(item, str) and item.strip() for item in value),
             where, f"must be a non-empty list of strings, got {value!r}")
    return value  # type: ignore[return-value]


def _check_keys(entry: object, where: str, required: set[str], optional: set[str] = frozenset()) -> dict:
    _require(isinstance(entry, dict), where, f"must be a mapping, got {type(entry).__name__}")
    keys: set[str] = set(entry)  # type: ignore[arg-type]
    _require(required <= keys, where, f"missing {sorted(required - keys)}")
    _require(keys <= required | optional, where, f"unknown keys {sorted(keys - required - optional)}")
    return entry  # type: ignore[return-value]


def _parse_window(window: object, where: str, source: str) -> tuple[tuple[str, int | bool], ...]:
    _require(isinstance(window, dict) and bool(window), where, "must be a non-empty mapping")
    keys: set[str] = set(window)  # type: ignore[arg-type]
    _require(keys <= WINDOW_KEYS, where, f"unknown keys {sorted(keys - WINDOW_KEYS)}")
    for flag in keys - {"before_minutes"}:
        _require(window[flag] is True, where, f"{flag} must be true")  # type: ignore[index]
    if "before_minutes" in keys:
        minutes = window["before_minutes"]  # type: ignore[index]
        _require(isinstance(minutes, int) and not isinstance(minutes, bool) and minutes > 0,
                 where, f"before_minutes must be a positive integer, got {minutes!r}")
    exclusive: set[str] = keys & {"active_at_abg", "same_admission"}
    _require(not exclusive or keys == exclusive, where,
             f"{sorted(exclusive)} cannot be combined with other window keys")
    _require("same_specimen" not in keys or source == "labevents", where,
             "same_specimen only applies to labevents")
    return tuple(sorted(window.items()))  # type: ignore[union-attr]


def load_study_variables(path: Path = STUDY_VARIABLES_FP) -> tuple[dict[str, str], dict[str, EventTable]]:
    """ Load and strictly validate config/study_variables.yml.

    Returns (patient_tables, event_tables). Any malformed entry, unknown key, duplicate
    variable name, or evidence key missing from literature/papers.md raises ValueError."""

    config: object = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    config = _check_keys(config, "top level", {"patient_tables", "event_tables"})
    known_evidence: set[str] = set(re.findall(r"\[([A-Z][A-Za-z0-9]+)\]", PAPERS_FP.read_text(encoding="utf-8")))

    patient_tables: object = config["patient_tables"]
    _require(isinstance(patient_tables, dict) and bool(patient_tables)
             and all(isinstance(k, str) and isinstance(v, str) for k, v in patient_tables.items()),
             "patient_tables", "must map study table names to curated table names")

    event_tables: dict[str, EventTable] = {}
    seen: set[str] = set()
    _require(isinstance(config["event_tables"], dict) and bool(config["event_tables"]),
             "event_tables", "must be a non-empty mapping")
    for table, table_entry in config["event_tables"].items():
        where = f"event_tables.{table}"
        _require(table not in patient_tables and table not in {"spo2", "sao2"}, where,
                 "name clashes with another study table")
        table_entry = _check_keys(table_entry, where, {"source", "item_columns", "variables"}, {"fluid"})
        item_columns: list[str] = _string_list(table_entry["item_columns"], f"{where}.item_columns")
        _require(len(set(item_columns)) == len(item_columns), f"{where}.item_columns", "duplicate columns")
        source: object = table_entry["source"]
        _require(isinstance(source, str) and bool(source), where, "source must be a table name")
        fluid: object = table_entry.get("fluid")
        _require(fluid is None or (source == "labevents" and isinstance(fluid, str)), where,
                 "fluid is only allowed (as a string) for labevents")
        _require(isinstance(table_entry["variables"], dict) and bool(table_entry["variables"]),
                 f"{where}.variables", "must be a non-empty mapping")

        variables: list[EventVariable] = []
        for name, entry in table_entry["variables"].items():
            vwhere = f"{where}.variables.{name}"
            _require(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_]*", name) is not None,
                     vwhere, "variable names must be snake_case")
            _require(name not in seen, vwhere, "duplicate variable name")
            seen.add(name)
            entry = _check_keys(entry, vwhere, {"labels", "window", "evidence", "confidence"}, {"categories"})
            evidence: list[str] = _string_list(entry["evidence"], f"{vwhere}.evidence")
            unknown_evidence: list[str] = sorted(set(evidence) - known_evidence)
            _require(not unknown_evidence, f"{vwhere}.evidence",
                     f"keys not found in {PAPERS_FP.name}: {unknown_evidence}")
            _require(entry["confidence"] in CONFIDENCE_LEVELS, f"{vwhere}.confidence",
                     f"must be one of {sorted(CONFIDENCE_LEVELS)}")
            categories = entry.get("categories")
            variables.append(EventVariable(
                name=name,
                labels=frozenset(_normalized(label) for label in _string_list(entry["labels"], f"{vwhere}.labels")),
                categories=(None if categories is None else
                            frozenset(_normalized(c) for c in _string_list(categories, f"{vwhere}.categories"))),
                window=_parse_window(entry["window"], f"{vwhere}.window", source),
                evidence=tuple(evidence),
                confidence=entry["confidence"],
            ))
        event_tables[table] = EventTable(source=source, fluid=None if fluid is None else _normalized(fluid),
                                         item_columns=tuple(item_columns), variables=tuple(variables))

    return dict(patient_tables), event_tables


# Per-patient tables copied whole for cohort patients, and long event tables filtered to
# the study variables. Defined in config/study_variables.yml; rationale in literature/.
PATIENT_TABLES, EVENT_TABLES = load_study_variables()

# Every study table written by this script, mapped to the MIMIC table it was filtered from.
STUDY_SOURCE_TABLES: dict[str, str] = {
    **PATIENT_TABLES,
    "spo2": "chartevents",
    "sao2": "labevents",
    **{table: event_table.source for table, event_table in EVENT_TABLES.items()},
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

    Lab items are restricted to their table's `fluid`, ICU items to their own source table
    (`d_items.linksto`), and either to the variable's `categories` when given. Returns one
    row per matched item with columns `table`, `variable`, `itemid`, `label`, `category`,
    `window`, `evidence`, `confidence`. Raises if any variable matches nothing or an item
    matches two variables, so a bad config fails before the long extraction starts."""

    icu: pd.DataFrame = load_df(files=get_files(data_dir=data_dir, file_type="d_items"),
                                usecols=["itemid", "label", "linksto", "category"])
    labs: pd.DataFrame = load_df(files=get_files(data_dir=data_dir, file_type="d_labitems"),
                                 usecols=["itemid", "label", "fluid", "category"])

    records: list[dict[str, str]] = []
    missing: list[str] = []
    for table, event_table in EVENT_TABLES.items():
        if event_table.source == "labevents":
            items: pd.DataFrame = labs if event_table.fluid is None else \
                labs.loc[_clean_str_series(labs["fluid"]).eq(event_table.fluid)]
        else:
            items = icu.loc[_clean_str_series(icu["linksto"]).eq(event_table.source)]
        item_labels: pd.Series = _clean_str_series(items["label"], cutdown_whitespace=True)
        item_categories: pd.Series = _clean_str_series(items["category"], cutdown_whitespace=True)

        for variable in event_table.variables:
            keep: pd.Series = item_labels.isin(variable.labels)
            if variable.categories is not None:
                keep &= item_categories.isin(variable.categories)
            matched: pd.DataFrame = items.loc[keep]
            if matched.empty:
                missing.append(f"{table}.{variable.name}: labels {sorted(variable.labels)}"
                               + ("" if variable.categories is None else f", categories {sorted(variable.categories)}"))
            records.extend({"table": table,
                            "variable": variable.name,
                            "itemid": str(row.itemid).strip(),
                            "label": row.label,
                            "category": row.category,
                            "window": ", ".join(f"{key}={value}" for key, value in variable.window),
                            "evidence": ", ".join(variable.evidence),
                            "confidence": variable.confidence}
                           for row in matched.itertuples(index=False))

    if missing:
        raise ValueError(f"No item IDs found for these variables in {STUDY_VARIABLES_FP.name}; "
                         "check their labels against d_items / d_labitems:\n  " + "\n  ".join(missing))
    resolved = pd.DataFrame(records)
    clashes: pd.DataFrame = resolved.loc[resolved.duplicated(subset=["table", "itemid"], keep=False)]
    if not clashes.empty:
        raise ValueError(f"Items matched more than one variable in {STUDY_VARIABLES_FP.name}; "
                         "narrow them with `categories`:\n"
                         + clashes[["table", "variable", "itemid", "label", "category"]].to_string(index=False))
    return resolved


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
        source: str = EVENT_TABLES[table].source
        rows: pd.DataFrame = _relevant_rows(data_dir, source, batch,
                                            frozenset(event_itemids[table]), pids=pids)
        study[table] = _select_variables(rows, event_itemids[table])

    return study


def _run_settings() -> dict[str, object]:
    """ Settings the cohort and study tables depend on; outputs built under other settings
    are never reused. """
    return {"TIMEDIFF_MINS": TIMEDIFF_MINS,
            "study_variables_sha256": hashlib.sha256(STUDY_VARIABLES_FP.read_bytes()).hexdigest()}


def _delete(path: Path) -> None:
    print(f"Deleting {path}", flush=True)
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def p04_extract_study_cohort(overwrite: bool = False) -> None:
    """ Build the cohort (1), study tables and metrics (2), and summaries (3).

    Each step is skipped when its outputs already exist, so deleting only the summary
    folder regenerates only the summaries. A step that does run invalidates the steps
    after it, which are then rebuilt too. Outputs built with a different TIMEDIFF_MINS or
    config/study_variables.yml raise instead of being reused. `overwrite=True` deletes
    every previous p04 output and rebuilds all three steps."""

    all_paths: dict[str, Path] = load_paths()  # every directory comes from config.yml
    data_dir: Path = all_paths["curated_dir"]
    cohort_fp: Path = all_paths["lookup_dir"] / "blood_gas_cohort.parquet"
    cache_dir: Path = all_paths["cohort_cache_dir"]
    settings_fp: Path = cache_dir / "run_settings.json"
    blood_gas_dir: Path = all_paths["blood_gas_dir"]
    metrics_dir: Path = all_paths["blood_gas_metrics_dir"]
    summary_dir: Path = all_paths["blood_gas_summary_dir"]

    # --- 0. Previous Outputs ---
    # Only p04's own outputs: blood_gas_dir also holds later steps' folders (see config.yml)
    study_outputs: list[Path] = [*(blood_gas_dir / f"{table}.parquet" for table in STUDY_SOURCE_TABLES),
                                 metrics_dir, summary_dir]
    previous: list[Path] = [path for path in (cohort_fp, cache_dir, *study_outputs) if path.exists()]
    if overwrite:
        for path in previous:
            _delete(path)
    else:
        settings: dict[str, object] = _run_settings()
        saved: object = json.loads(settings_fp.read_text(encoding="utf-8")) if settings_fp.exists() else None
        if previous and saved != settings:
            raise ValueError("Existing p04 outputs were built with different settings "
                             f"(saved {saved}, now {settings}); rerun with --overwrite to rebuild them")
    cache_dir.mkdir(parents=True, exist_ok=True)
    settings_fp.write_text(json.dumps(_run_settings(), indent=2), encoding="utf-8")

    itemids: OxygenItemIDs | None = None

    def oxygen_itemids() -> OxygenItemIDs:
        nonlocal itemids
        if itemids is None:
            itemids = load_oxygen_itemids(data_dir)
            print(f"Resolved item IDs: SpO2={sorted(itemids.spo2)}, SO2={sorted(itemids.sao2)}, "
                  f"specimen={sorted(itemids.specimen_type)}", flush=True)
        return itemids

    # --- 1. Create Cohort File ---
    if cohort_fp.exists():
        print(f"Step 1 skipped, cohort exists: {cohort_fp}", flush=True)
        cohort: pd.DataFrame = load_df(files=str(cohort_fp), usecols=[pid, "batch_num"])
    else:
        # Everything downstream was built from the old cohort
        for path in study_outputs:
            if path.exists():
                _delete(path)
        cohort = build_cohort(data_dir, cache_dir, cohort_fp, oxygen_itemids())

    # --- 2. Isolate Relevant Data (one file per study table) and Create Metrics ---
    step2_outputs: list[Path] = [*(blood_gas_dir / f"{table}.parquet" for table in STUDY_SOURCE_TABLES),
                                 *(metrics_dir / name for name in STEP2_METRICS)]
    if all(path.exists() for path in step2_outputs):
        print(f"Step 2 skipped, study tables and metrics exist in {blood_gas_dir}", flush=True)
    else:
        # Summaries describe the old study tables
        if summary_dir.exists():
            _delete(summary_dir)
        write_study_data(data_dir, blood_gas_dir, metrics_dir, cohort, oxygen_itemids())

    # --- 3. Data Quality Summary of the Study Data (skips tables already summarized) ---
    summarize_study_data(data_dir=data_dir, blood_gas_dir=blood_gas_dir, output_dir=summary_dir)


# Metrics files written by step 2
STEP2_METRICS: tuple[str, ...] = ("variable_itemids.csv", "study_metrics.csv", "variable_coverage.csv")


def build_cohort(data_dir: Path, cache_dir: Path, cohort_fp: Path, itemids: OxygenItemIDs) -> pd.DataFrame:
    """ Step 1: find the cohort in every batch, combine, and write it to `cohort_fp`. """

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

    cohort: pd.DataFrame = load_df(files=cohort_files, usecols=[pid, "batch_num"])
    cohort["batch_num"] = cohort["batch_num"].astype("Int64")
    if cohort.empty:
        raise ValueError(f"No patients have an arterial SaO2 with an SpO2 within the {TIMEDIFF_MINS} "
                         "minutes before it; check the item IDs printed above and the curated data")
    write_df(df=cohort, write_fp=str(cohort_fp))
    return cohort


def write_study_data(data_dir: Path, blood_gas_dir: Path, metrics_dir: Path,
                     cohort: pd.DataFrame, itemids: OxygenItemIDs) -> None:
    """ Step 2: write one file per study table for the cohort, plus the metrics files. """

    metrics_dir.mkdir(parents=True, exist_ok=True)

    # Record exactly which items each variable was built from, with its literature support
    variable_items: pd.DataFrame = load_event_itemids(data_dir)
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
    print("Variable coverage:\n" + coverage.to_string(index=False), flush=True)

    # Metrics last: their presence (STEP2_METRICS) marks step 2 as complete
    write_df(df=variable_items, write_fp=str(metrics_dir / "variable_itemids.csv"))
    write_df(df=pd.DataFrame([metrics]), write_fp=str(metrics_dir / "study_metrics.csv"))
    write_df(df=coverage, write_fp=str(metrics_dir / "variable_coverage.csv"))


def summarize_study_data(data_dir: Path, blood_gas_dir: Path, output_dir: Path) -> None:
    """ Summarize every row of each study table file in `blood_gas_dir`.

    Writes per-column figures and then `<table>_summary.xlsx` to `output_dir/<table>`.
    The workbook is written last, so a table whose workbook exists is complete and is
    skipped; a table folder without one (an interrupted run) is cleared and redone.
    Column types come from the MIMIC table each study table was filtered from, and
    item labels come from the dictionaries in `data_dir`."""

    analysis_types: dict[str, dict[str, str]] = load_analysis_types()
    supported: tuple[str, ...] = ("binary", "categorical", "date", "id", "numerical")

    for table, source_table in STUDY_SOURCE_TABLES.items():
        table_dir: Path = output_dir / table
        workbook_fp: Path = table_dir / f"{table}_summary.xlsx"
        if workbook_fp.exists():
            print(f"Summary of {table} skipped, exists: {workbook_fp}", flush=True)
            continue
        if table_dir.exists():
            _delete(table_dir)  # partial output of an interrupted run
        print(f"Summarizing {table}", flush=True)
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

        # Long tables store every item's measurement in the same columns (valuenum holds heart
        # rate in one row and temperature in the next), so those MEASUREMENT columns are
        # stratified by item; every other column gets one whole-table summary and figure.
        measures: list[str] = list(EVENT_TABLES[table].item_columns) if table in EVENT_TABLES else []
        missing_measures: list[str] = [column for column in measures if column not in df.columns]
        if missing_measures:
            raise ValueError(f"{STUDY_VARIABLES_FP.name}: event_tables.{table}.item_columns "
                             f"{missing_measures} are not columns of {table}: {list(df.columns)}")
        stratify: dict = {"group_by": "item_name", "group_columns": measures} if measures else {}

        summary: dict[str, pd.DataFrame] = summarize_df(df, configured_col_types=configured,
                                                        entire_dataset=True, **stratify)

        for (column, group), figure in iter_visualizations(df, configured_col_types=configured,
                                                           max_categories=MAX_PLOT_CATEGORIES, **stratify):
            name: str = column if group is None else f"{column}__{group}"
            figure.savefig(visuals_dir / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}.png", dpi=150)
            plt.close(figure)

        # Written last: its presence marks this table's summary as complete
        write_dataset_summary(summary, str(workbook_fp))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overwrite", action="store_true",
                        help="Delete all previous p04 outputs (cohort, study tables, metrics, summaries) and "
                             "rebuild everything. Without it, steps whose outputs exist are skipped.")
    args = parser.parse_args()

    if not (load_paths()["status_dir"] / "p02_success.txt").is_file():
        parser.error("p02 has not completed successfully; run curation first")

    p04_extract_study_cohort(overwrite=args.overwrite)
    print("p04 completed successfully.", flush=True)

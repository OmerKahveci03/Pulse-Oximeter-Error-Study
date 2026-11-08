"""Audit every curated MIMIC column and make bounded distribution visuals."""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
import re

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import pyarrow.parquet as pq
import yaml

from data_utilities.Analysis.summarize_dataset import write_dataset_summary
from data_utilities.Analysis.summarize_df import summarize_df
from data_utilities.Analysis.visualize_df import iter_visualizations
from data_utilities.FileHandling.io import get_file_types, get_files
from project_config import load_paths


UNIQUE_KEYS = {"patients": "subject_id", "admissions": "hadm_id", "icustays": "stay_id"}
ITEM_LOOKUP_TABLES = {
    "labevents": "d_labitems",
    "chartevents": "d_items",
    "datetimeevents": "d_items",
    "ingredientevents": "d_items",
    "inputevents": "d_items",
    "outputevents": "d_items",
    "procedureevents": "d_items",
}
ROWS_PER_FILE_FOR_VISUALS = 100
MAX_VISUAL_ROWS_PER_TABLE = 5_000
TYPE_SCHEMA = Path(__file__).resolve().parent.parent / "config" / "mimic_iv_3_1_types.yml"


def load_analysis_types() -> dict[str, dict[str, str]]:
    """Expand shared MIMIC column types into a mapping for each table."""
    schema = yaml.safe_load(TYPE_SCHEMA.read_text(encoding="utf-8"))
    if schema.get("mimic_version") != "3.1":
        raise ValueError(f"Expected MIMIC-IV 3.1 types in {TYPE_SCHEMA}")
    common = schema["common_cols"]
    expanded = {}
    for table, definition in schema["tables"].items():
        shared = definition.get("common_cols", [])
        local = definition.get("cols", {})
        if set(shared) - common.keys() or set(shared) & local.keys():
            raise ValueError(f"Invalid shared column references for {table} in {TYPE_SCHEMA}")
        expanded[table] = {**{column: common[column] for column in shared}, **local}
    return expanded


def load_item_names(curated_dir: Path, lookup_table: str) -> pd.Series:
    """Load a unique itemid-to-label mapping from the curated dictionary."""
    files = [file for file in get_files(str(curated_dir), file_type=lookup_table)
             if file.endswith(".parquet")]
    if not files:
        raise FileNotFoundError(f"Missing curated lookup table {lookup_table} in {curated_dir}")
    lookup = pd.concat(
        (pd.read_parquet(file, columns=["itemid", "label"]) for file in files),
        ignore_index=True,
    )
    if lookup["itemid"].isna().any() or lookup["itemid"].duplicated().any():
        raise ValueError(f"{lookup_table}.itemid must be non-null and unique for a many-to-one join")
    return lookup.set_index("itemid")["label"]


def audit_table(table: str, files: list[str], item_names: pd.Series | None = None) -> tuple[dict, list[dict], pd.DataFrame]:
    """Stream Parquet batches and return exact quality counts plus bounded rows."""
    column_counts: dict[str, dict] = defaultdict(lambda: {"row_count": 0, "missing_count": 0, "blank_count": 0})
    rows = 0
    missing_subject_id = 0
    schema_mismatch_files = 0
    first_schema: tuple[tuple[str, str], ...] | None = None
    unique_key = UNIQUE_KEYS.get(table)
    seen_keys: set[str] = set()
    duplicate_keys = 0
    sample_parts: list[pd.DataFrame] = []
    sampled_rows = 0

    for file in files:
        parquet = pq.ParquetFile(file)
        schema = tuple((field.name, str(field.type)) for field in parquet.schema_arrow if field.name != "_batch")
        if item_names is not None and "itemid" not in dict(schema):
            raise ValueError(f"{table} has no itemid column to join with its item dictionary")
        if item_names is not None:
            column_counts["item_name"].setdefault("dtype", "string")
        for column, dtype in schema:
            column_counts[column].setdefault("dtype", dtype)
        if first_schema is None:
            first_schema = schema
        elif schema != first_schema:
            schema_mismatch_files += 1
        sampled_from_file = False

        for batch in parquet.iter_batches(batch_size=50_000):
            frame = batch.to_pandas().drop(columns="_batch", errors="ignore")
            if item_names is not None:
                frame["item_name"] = frame["itemid"].map(item_names)
            rows += len(frame)
            if "subject_id" in frame.columns:
                missing_subject_id += int(frame["subject_id"].isna().sum())

            for column in frame.columns:
                values = frame[column]
                counts = column_counts[column]
                counts["dtype"] = str(values.dtype)
                counts["row_count"] += len(values)
                counts["missing_count"] += int(values.isna().sum())
                if pd.api.types.is_string_dtype(values) or values.dtype == object:
                    counts["blank_count"] += int(values.astype("string").str.fullmatch(r"\s*").fillna(False).sum())

            if unique_key and unique_key in frame.columns:
                for value in frame[unique_key].dropna().astype(str):
                    if value in seen_keys:
                        duplicate_keys += 1
                    else:
                        seen_keys.add(value)

            if not sampled_from_file and sampled_rows < MAX_VISUAL_ROWS_PER_TABLE:
                count = min(ROWS_PER_FILE_FOR_VISUALS, MAX_VISUAL_ROWS_PER_TABLE - sampled_rows)
                sample = frame.head(count)
                if not sample.empty:
                    sample_parts.append(sample)
                    sampled_rows += len(sample)
                sampled_from_file = True

    total_observed_cells = sum(counts["row_count"] for counts in column_counts.values())
    missing_cells = sum(counts["missing_count"] for counts in column_counts.values())
    blank_cells = sum(counts["blank_count"] for counts in column_counts.values())
    table_record = {
        "table": table,
        "file_count": len(files),
        "row_count": rows,
        "column_count": len(column_counts),
        "missing_cells": missing_cells,
        "blank_cells": blank_cells,
        "missing_cell_pct": 100 * missing_cells / total_observed_cells if total_observed_cells else 0,
        "missing_subject_id_count": missing_subject_id if "subject_id" in column_counts else pd.NA,
        "schema_mismatch_files": schema_mismatch_files,
        "duplicate_key_count": duplicate_keys if unique_key else pd.NA,
        "unique_key": unique_key or "",
    }
    column_records = [
        {
            "table": table,
            "column": column,
            **counts,
            "missing_pct": 100 * counts["missing_count"] / counts["row_count"] if counts["row_count"] else 0,
        }
        for column, counts in sorted(column_counts.items())
    ]
    sample_df = pd.concat(sample_parts, ignore_index=True) if sample_parts else pd.DataFrame()
    return table_record, column_records, sample_df


def write_table_report(table: str, sample: pd.DataFrame, table_record: dict,
                       column_records: list[dict], table_dir: Path,
                       analysis_types: dict[str, str]) -> None:
    """Write one workbook of exact quality counts and bounded column summaries."""
    visuals_dir = table_dir / "visuals"
    visuals_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "table_quality": pd.DataFrame([table_record]),
        "column_quality": pd.DataFrame(column_records),
    }
    if sample.empty:
        write_dataset_summary(summary, str(table_dir / f"{table}_summary.xlsx"))
        return

    columns = list(sample.columns)
    text_columns = [column for column in columns if analysis_types.get(column) == "text"]
    selected = sample.drop(columns=text_columns)
    supported = {"binary", "categorical", "date", "id", "numerical"}
    configured = {
        kind: [column for column in selected.columns if analysis_types.get(column) == kind]
        for kind in supported
    }
    summary.update(summarize_df(selected, configured_col_types=configured, entire_dataset=True))
    text_records = []
    for column in text_columns:
        lengths = sample[column].dropna().astype("string").str.len()
        text_records.append({
            "column": column,
            "sample_rows": len(sample),
            "missing_count": int(sample[column].isna().sum()),
            "min_length": lengths.min() if not lengths.empty else pd.NA,
            "median_length": lengths.median() if not lengths.empty else pd.NA,
            "max_length": lengths.max() if not lengths.empty else pd.NA,
        })
        figure, ax = plt.subplots(figsize=(8, 5))
        if not lengths.empty:
            ax.hist(lengths, bins=min(30, max(1, lengths.nunique())))
        else:
            ax.text(0.5, 0.5, "No text values", ha="center", va="center", transform=ax.transAxes)
        ax.set_title(f"{table}.{column} text length")
        ax.set_xlabel("Characters")
        ax.set_ylabel("Sample rows")
        figure.tight_layout()
        safe_column = re.sub(r"[^A-Za-z0-9_.-]", "_", column)
        figure.savefig(visuals_dir / f"{safe_column}.png", dpi=150)
        plt.close(figure)
    if text_records:
        summary["text"] = pd.DataFrame(text_records)
    write_dataset_summary(summary, str(table_dir / f"{table}_summary.xlsx"))
    for (column, _group), figure in iter_visualizations(selected, configured_col_types=configured,
                                                       max_categories=15):
        safe_column = re.sub(r"[^A-Za-z0-9_.-]", "_", column)
        figure.savefig(visuals_dir / f"{safe_column}.png", dpi=150)
        plt.close(figure)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--overwrite", action="store_true", help="Recompute p03 analysis outputs")
    parser.parse_args()  # The Slurm marker controls skipping; each invocation recomputes reports.
    paths = load_paths()
    analysis_types = load_analysis_types()
    if not (paths["status_dir"] / "p02_success.txt").is_file():
        parser.error("p02 has not completed successfully; run curation first")
    curated_dir = paths["curated_dir"]
    if not curated_dir.is_dir():
        parser.error(f"Missing curated directory: {curated_dir}; run p02 first")
    tables = get_file_types(str(curated_dir), ext="parquet", require_batch_number=False)
    if not tables:
        parser.error(f"No curated Parquet tables found in {curated_dir}; run p02 first")

    output_dir = paths["summary_dir"]
    output_dir.mkdir(parents=True, exist_ok=True)
    item_lookups: dict[str, pd.Series] = {}

    for table in tables:
        files = [file for file in get_files(str(curated_dir), file_type=table)
                 if file.endswith(".parquet")]
        if not files:
            continue
        print(f"Auditing {table}: {len(files)} Parquet files", flush=True)
        lookup_table = ITEM_LOOKUP_TABLES.get(table)
        item_names = None
        if lookup_table is not None:
            if lookup_table not in item_lookups:
                item_lookups[lookup_table] = load_item_names(curated_dir, lookup_table)
            item_names = item_lookups[lookup_table]
        table_record, columns, sample = audit_table(table, files, item_names)
        table_types = {**analysis_types.get(table, {})}
        if item_names is not None:
            table_types["item_name"] = "categorical"
        write_table_report(table, sample, table_record, columns, output_dir / table, table_types)

    (output_dir / "p03_METHODS.md").write_text(
        "# P03 data quality analysis\n\n"
        "Each table has a <table>_summary.xlsx workbook with table_quality and column_quality sheets. "
        "Those quality counts cover every row of every top-level curated Parquet file. "
        "Blank cells are whitespace-only strings and are counted separately from nulls. "
        "Duplicate key counts apply only to patients.subject_id, admissions.hadm_id, and icustays.stay_id. "
        "Schema mismatch counts compare Parquet columns and types between files of one table.\n\n"
        "For labevents, item_name is derived from d_labitems.label by itemid. "
        "For ICU item event tables, item_name is derived from d_items.label by itemid. "
        "Lookup keys are checked for uniqueness before the many-to-one join; unmatched itemids have missing names.\n\n"
        "Sample summaries and distribution plots cover every observed column. "
        "Types come from config/mimic_iv_3_1_types.yml; text columns receive length summaries and plots.\n\n"
        f"Sample summary sheets and per-column plots use at most {ROWS_PER_FILE_FOR_VISUALS} first rows per file "
        f"and {MAX_VISUAL_ROWS_PER_TABLE} rows per table. They are descriptive previews, not population estimates.\n",
        encoding="utf-8",
    )
    print(f"p03 completed successfully. Output directory: {output_dir}", flush=True)


if __name__ == "__main__":
    main()

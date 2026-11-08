"""Batch MIMIC-IV hospital and ICU tables by subject_id into Parquet files."""

import argparse
import logging
import os

from consts import pid
from data_utilities.Preprocessing.batching import batch_dataset
from project_config import load_paths

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--overwrite", action="store_true", help="Rebuild existing batches and lookup")
    args = parser.parse_args()

    paths = load_paths()
    source_dir = paths["raw_dir"] / "mimiciv" / "3.1"
    for section in ("hosp", "icu"):
        section_dir = source_dir / section
        if not section_dir.is_dir() or not any(section_dir.rglob("*.csv.gz")):
            parser.error(f"Missing MIMIC-IV 3.1 {section} CSV files in {section_dir}; run p01 first")

    paths["lookup_dir"].mkdir(parents=True, exist_ok=True)
    workers = int(os.environ.get("SLURM_CPUS_PER_TASK", "1"))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logger = logging.getLogger("p02_curate")

    batch_dataset(
        data_dir=str(source_dir),
        write_dir=str(paths["curated_dir"]),
        batch_by_id=pid,
        master_file_type="patients",
        lookup_table_fp=str(paths["lookup_dir"] / f"{pid}_batch_lookup.parquet"),
        recursive=True,
        overwrite=args.overwrite,
        max_workers=workers,
        logger=logger,
    )

    print(f"p02 completed successfully. Output directory: {paths['curated_dir']}")

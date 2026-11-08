## Prerequisites

1. Must have HiPerGator access.
2. Must have credentialled PhysioNet access to MIMIC IV 3.1 data.
3. Copy `.env.example` and fill in the variables. `HPG_GROUP_NAME` locates the project's `/blue` storage.

## Reproducability
Everything in this project was designed to be easily reproducable.

### Step 0:
Verifies the `.env` is setup correctly and creates a conda environment using `requirements.txt`.

```bash
./setup/p00_setup_env.sh
```

### Step 1:
Uses `wget` to pull MIMIC IV 3.1 data. Will prompt you for your password.

```bash
./setup/p01_download.sh
```

### Step 2:
Submit the Slurm job from the repository root using `p02_submit_curate_dataset.sh`. It reads `HPG_GROUP_NAME` from `.env` and passes that group as the Slurm account and QOS. The job requests 4 CPUs, 64 GB, and 24 hours. If the investment QOS rejects the request for a group CPU or memory limit, the submit script retries on the group's burst QOS. Burst jobs can wait longer to start. Logs are written to `logs/p02_curate_<job-id>.out` and `.err`.

```bash
./setup/p02_submit_curate_dataset.sh
# Rebuild curation outputs:
./setup/p02_submit_curate_dataset.sh --overwrite
```

### Step 3:
Audit every curated Parquet table and create data quality reports and visuals.
Run after p02 has completed successfully:

```bash
./setup/p03_submit_analyze_data.sh
# Recompute the analysis:
./setup/p03_submit_analyze_data.sh --overwrite
```

Reports are written to `paths.summary_dir/p03_data_quality/`: `table_quality.csv`
and `column_quality.csv` contain exact counts from all curated rows. `visuals/`
contains table size and missingness charts, exact per-table column missingness
charts, and a distribution chart for every observed column. `overview_rows_*.xlsx`
and the per-column distribution charts use a bounded set of first rows from each
Parquet file; see the generated `METHODS.md` for the
sampling limit. Slurm logs go to `logs/p03_analyze_<job-id>.out` and `.err`.

The analysis types for all MIMIC-IV 3.1 hospital and ICU columns live in
`config/mimic_iv_3_1_types.yml`. Shared names and types are in `common_cols`;
each table lists the shared columns it contains and gives its remaining types
under `cols`. P03 applies these types to its overview summaries. Run p00 again
after pulling changes so it installs the YAML dependency; it refreshes the
existing Conda environment when `requirements.txt` changes.

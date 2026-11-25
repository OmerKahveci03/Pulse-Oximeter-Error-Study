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

### Running several steps at once
`run_pipeline.sh` submits a range of the Slurm steps (p02 onward) as chained jobs: each
starts only after the previous one succeeds, and a failed step cancels the ones after it.
Without options it runs every step; a step that already completed is skipped unless
`--overwrite` is given.

```bash
./setup/run_pipeline.sh                              # every step
./setup/run_pipeline.sh --start p06 --overwrite      # rebuild p06 through the last step
./setup/run_pipeline.sh --start p04 --stop p05       # only p04 and p05
```

### Step 2:
Submit the Slurm job from the repository root using `p02_submit_curate_dataset.sh`. It reads `HPG_GROUP_NAME` from `.env` and passes that group as the Slurm account and QOS. The job requests 4 CPUs, 64 GB, and 24 hours. If the investment QOS rejects the request for a group CPU or memory limit, the submit script retries on the group's burst QOS. Burst jobs can wait longer to start. Logs are written to `logs/p02_<job-id>.out` and `.err` (every step: `logs/<step>_<job-id>`).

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

Reports are written under `paths.summary_dir`, with one folder per table:

```text
summaries/
  admissions/
    admissions_summary.xlsx
    visuals/
      subject_id.png
      admittime.png
      ...
  patients/
    patients_summary.xlsx
    visuals/
      ...
  p03_METHODS.md
```

Each workbook has `table_quality` and `column_quality` sheets with exact counts
from all curated rows, plus sampled summaries for every column. Each column's
plot is in that table's `visuals` folder. See `p03_METHODS.md` for the sampling
limit. Slurm logs go to `logs/p03_analyze_<job-id>.out` and `.err`.

For `labevents` and ICU event tables with `itemid`, p03 adds an `item_name`
column by looking up `label` in `d_labitems` or `d_items`. The derived column
appears in the workbook and as `visuals/item_name.png`.

The analysis types for all MIMIC-IV 3.1 hospital and ICU columns live in
`config/mimic_iv_3_1_types.yml`. Shared names and types are in `common_cols`;
each table lists the shared columns it contains and gives its remaining types
under `cols`. P03 applies these types to its overview summaries. Run p00 again
after pulling changes so it installs the YAML dependency; it refreshes the
existing Conda environment when `requirements.txt` changes.

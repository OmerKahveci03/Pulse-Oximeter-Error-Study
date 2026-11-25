# Pulse Oximeter Error Study

Hidden hypoxemia and pulse oximeter error (SpO2 − SaO2) in MIMIC-IV 3.1, run on HiPerGator.

## Requirements

- A HiPerGator account
- Credentialed PhysioNet access to MIMIC-IV 3.1

## Reproduce

From the repository root on HiPerGator:

```bash
cp .env.example .env              # then fill in the four values
./setup/run_pipeline.sh
```

`run_pipeline.sh` runs every step in order. p00 (Conda environment) and p01 (download, which
asks for your PhysioNet password) run in the terminal; the rest are submitted as Slurm jobs,
each starting only after the previous one succeeds. Completed steps are skipped. To rebuild
from a given step onward:

```bash
./setup/run_pipeline.sh --start p06 --overwrite
```

Add `--stop pNN` to end at a given step. Logs are in `logs/<step>_<job-id>.out`.

## Steps

| Step | What it does |
|---|---|
| p00 | Conda environment from `requirements.txt` |
| p01 | Download MIMIC-IV 3.1 from PhysioNet |
| p02 | Curate MIMIC-IV into Parquet |
| p03 | Data quality summary of every table |
| p04 | Extract the study cohort (SpO2–SaO2 pairs) and its tables |
| p05 | Clean the study tables (`cleaning_changes.csv` lists every change) |
| p06 | Build the analysis table: one row per pair, with variables and outcomes |
| p07 | Cohort flags, patient-level splits, exclusion flow, Table 1 |
| p08 | Aim 1: association of race and clinical variables with oximeter error |
| p09 | Aim 2: predict hidden hypoxemia from bedside data, evaluated by race |

## Where things are

- `config/paths.yml`: every output directory
- `config/study_variables.yml`: the clinical variables and their timing
- `literature/`: the papers and the reasoning behind each choice

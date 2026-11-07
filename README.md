## Prerequisites

1. Must have HiPerGator access.
2. Must have credentialled PhysioNet access to MIMIC IV 3.1 data.
3. Copy `.env.example` and fill in the variables.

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
Submit the Slurm job from the repository root. The submit script reads `HPG_GROUP_NAME` from `.env` and passes it as the Slurm account and QOS.

```bash
bash setup/submit_p02.sh
# Rebuild curation outputs:
bash setup/submit_p02.sh --overwrite
```

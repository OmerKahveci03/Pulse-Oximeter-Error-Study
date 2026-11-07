#!/usr/bin/env bash
set -euo pipefail

# Slurm selects the account at submission time, before the job script runs.
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_dir="$(cd -- "$script_dir/.." && pwd)"
env_file="$repo_dir/.env"
[[ -f "$env_file" ]] || { echo "Missing $env_file; run setup/p00_setup_env.sh first." >&2; exit 1; }

# Read only the group key; do not execute or export the rest of .env.
group=""
while IFS= read -r line || [[ -n "$line" ]]; do
  if [[ "$line" =~ ^[[:space:]]*HPG_GROUP_NAME[[:space:]]*= ]]; then
    group="${line#*=}"
    group="${group%%#*}"
    group="${group//[[:space:]]/}"
    group="${group#\"}"
    group="${group%\"}"
    group="${group#\'}"
    group="${group%\'}"
  fi
done < "$env_file"
[[ "$group" =~ ^[A-Za-z0-9_.-]+$ && "$group" != your_* ]] || {
  echo "Set HPG_GROUP_NAME in $env_file before submitting p02." >&2
  exit 1
}

# The repo root becomes SLURM_SUBMIT_DIR, which the job uses to find its code.
cd -- "$repo_dir"
sbatch --account="$group" --qos="$group" "$script_dir/p02_curate_dataset.slurm" "$@"

#!/usr/bin/env bash
set -euo pipefail

# Slurm selects the account at submission time, before the job script runs.
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_dir="$(cd -- "$script_dir/.." && pwd)"
env_file="$repo_dir/.env"
[[ -f "$env_file" ]] || { echo "Missing $env_file; run setup/p00_setup_env.sh first." >&2; exit 1; }

# Read only scheduler settings; do not execute or export the rest of .env.
account=""
qos=""
while IFS= read -r line || [[ -n "$line" ]]; do
  case "$line" in
    HPG_SLURM_ACCOUNT=*) account="${line#*=}" ;;
    HPG_SLURM_QOS=*) qos="${line#*=}" ;;
  esac
done < "$env_file"
account="${account%%#*}"
qos="${qos%%#*}"
account="${account//[[:space:]\"\']/}"
qos="${qos//[[:space:]\"\']/}"
[[ "$account" =~ ^[A-Za-z0-9_.-]+$ && "$account" != your_* ]] || {
  echo "Set HPG_SLURM_ACCOUNT in $env_file before submitting p02." >&2
  exit 1
}
qos="${qos:-$account}"
[[ "$qos" =~ ^[A-Za-z0-9_.-]+$ && "$qos" != your_* ]] || {
  echo "Set a valid HPG_SLURM_QOS in $env_file." >&2
  exit 1
}

# The repo root becomes SLURM_SUBMIT_DIR, which the job uses to find its code.
cd -- "$repo_dir"
mkdir -p logs
sbatch --account="$account" --qos="$qos" "$script_dir/p02_curate_dataset.slurm" "$@"

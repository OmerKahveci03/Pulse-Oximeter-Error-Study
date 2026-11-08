#!/usr/bin/env bash
set -euo pipefail

# Slurm selects the account and QOS before the job script starts.
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_dir="$(cd -- "$script_dir/.." && pwd)"
env_file="$repo_dir/.env"
[[ -f "$env_file" ]] || { echo "Missing $env_file; run setup/p00_setup_env.sh first." >&2; exit 1; }

# Read only the group and optional QOS without executing .env as shell code.
group=""
qos=""
while IFS= read -r line || [[ -n "$line" ]]; do
  case "$line" in
    HPG_GROUP_NAME=*) group="${line#*=}" ;;
    HPG_SLURM_QOS=*) qos="${line#*=}" ;;
  esac
done < "$env_file"
group="${group%%#*}"
qos="${qos%%#*}"
group="${group//[[:space:]\"\']/}"
qos="${qos//[[:space:]\"\']/}"
[[ "$group" =~ ^[A-Za-z0-9_.-]+$ && "$group" != your_* ]] || {
  echo "Set HPG_GROUP_NAME in $env_file before submitting p02." >&2
  exit 1
}
qos_configured=false
[[ -z "$qos" ]] || qos_configured=true
qos="${qos:-$group}"
[[ "$qos" =~ ^[A-Za-z0-9_.-]+$ && "$qos" != your_* ]] || {
  echo "Set a valid HPG_SLURM_QOS in $env_file." >&2
  exit 1
}

# Submit from the repo root so SLURM_SUBMIT_DIR locates config and source code.
cd -- "$repo_dir"
if submission="$(sbatch --account="$group" --qos="$qos" "$script_dir/p02_curate_dataset.slurm" "$@" 2>&1)"; then
  printf '%s\n' "$submission"
elif [[ "$qos_configured" == false && "$submission" =~ QOSGrp(Cpu|Mem)Limit ]]; then
  echo "$submission" >&2
  echo "Retrying on the group's burst QOS: ${group}-b" >&2
  sbatch --account="$group" --qos="${group}-b" "$script_dir/p02_curate_dataset.slurm" "$@"
else
  echo "$submission" >&2
  exit 1
fi

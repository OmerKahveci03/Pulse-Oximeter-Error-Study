#!/usr/bin/env bash
set -euo pipefail

# Slurm needs the account and log paths before the batch script starts.
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_dir="$(cd -- "$script_dir/.." && pwd)"
env_file="$repo_dir/.env"
[[ -f "$env_file" ]] || { echo "Missing $env_file; run setup/p00_setup_env.sh first." >&2; exit 1; }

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
  echo "Set HPG_GROUP_NAME in $env_file before submitting p06." >&2
  exit 1
}
qos_configured=false
[[ -z "$qos" ]] || qos_configured=true
qos="${qos:-$group}"
[[ "$qos" =~ ^[A-Za-z0-9_.-]+$ && "$qos" != your_* ]] || {
  echo "Set a valid HPG_SLURM_QOS in $env_file." >&2
  exit 1
}

cd -- "$repo_dir"
mkdir -p -- "$repo_dir/logs"
stdout_pattern="$repo_dir/logs/p06_variables_%j.out"
stderr_pattern="$repo_dir/logs/p06_variables_%j.err"
if submission="$(sbatch --account="$group" --qos="$qos" --output="$stdout_pattern" --error="$stderr_pattern" "$script_dir/p06_generate_variables_outcomes.slurm" "$@" 2>&1)"; then
  printf '%s\n' "$submission"
  printf 'Logs will appear after the job starts in %s/logs/p06_variables_<job-id>.{out,err}\n' "$repo_dir"
elif [[ "$qos_configured" == false && "$submission" =~ QOSGrp(Cpu|Mem)Limit ]]; then
  echo "$submission" >&2
  echo "Retrying on the group's burst QOS: ${group}-b" >&2
  sbatch --account="$group" --qos="${group}-b" --output="$stdout_pattern" --error="$stderr_pattern" "$script_dir/p06_generate_variables_outcomes.slurm" "$@"
  printf 'Logs will appear after the job starts in %s/logs/p06_variables_<job-id>.{out,err}\n' "$repo_dir"
else
  echo "$submission" >&2
  exit 1
fi

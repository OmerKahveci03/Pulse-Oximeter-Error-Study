#!/usr/bin/env bash
#SBATCH --job-name=p06-variables
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=64G
#SBATCH --time=24:00:00
#SBATCH --output=logs/p06_variables_%j.out
#SBATCH --error=logs/p06_variables_%j.err

set -euo pipefail

# The submit script sets the working directory and scheduler account.
repo_dir="${SLURM_SUBMIT_DIR:?Submit from the repository root}"
script_dir="$repo_dir/setup"
[[ -f "$repo_dir/config/paths.yml" && -f "$script_dir/pipeline_common.sh" ]] || {
  echo "Missing repository files in $repo_dir" >&2
  exit 1
}
source "$script_dir/pipeline_common.sh"
pipeline_parse_args "$@"

# Resolve paths with the same configuration utility used by earlier steps.
command -v python3 >/dev/null || { echo "python3 is required to read config/paths.yml" >&2; exit 1; }
mapfile -t paths < <(pipeline_paths "$repo_dir/config/paths.yml")
[[ "${#paths[@]}" -eq 4 ]] || { echo "Invalid config/paths.yml paths" >&2; exit 1; }
status_dir="${paths[0]}"
env_dir="${paths[1]}"
curated_dir="${paths[3]}"
variables_dir="$(python3 "$repo_dir/src/project_config.py" "$repo_dir/config/paths.yml" variables_dir)"
pipeline_begin p06 || exit 0

# Run the environment's Python directly so progress reaches the Slurm log.
python_bin="$env_dir/bin/python"
[[ -x "$python_bin" ]] || { echo "Missing Conda Python: $python_bin. Run p00 first." >&2; exit 1; }
cd -- "$repo_dir"
echo "[SLURM] Account: ${SLURM_JOB_ACCOUNT:-unknown}; started at: $(date)"
args=()
if [[ "$overwrite" == true ]]; then
  # Also deletes all previous p06 outputs before rebuilding
  args+=(--overwrite)
fi
"$python_bin" -u "$repo_dir/src/p06_generate_variables_outcomes.py" "${args[@]}"
echo "[SLURM] Finished at: $(date)"

# Mark success only after the analysis table and its dictionary have been written.
pipeline_success p06 "$variables_dir"

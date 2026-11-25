#!/usr/bin/env bash
#SBATCH --job-name=p02-curate
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=64G
#SBATCH --time=24:00:00
#SBATCH --output=logs/p02_curate_%j.out
#SBATCH --error=logs/p02_curate_%j.err

set -euo pipefail

# Submit with sbatch from the repository root. Slurm selects the account before
# this script runs, using your default account or --account on the sbatch command.
repo_dir="${SLURM_SUBMIT_DIR:?Submit from the repository root}"
script_dir="$repo_dir/setup"
[[ -f "$repo_dir/config/paths.yml" && -f "$script_dir/pipeline_common.sh" ]] || {
  echo "Submit from the repository root: sbatch setup/p02_curate_dataset.slurm" >&2
  exit 1
}
source "$script_dir/pipeline_common.sh"
pipeline_parse_args "$@"

# Read the same configured paths used by the setup and download steps.
command -v python3 >/dev/null || { echo "python3 is required to read config/paths.yml" >&2; exit 1; }
mapfile -t paths < <(pipeline_paths "$repo_dir/config/paths.yml")
[[ "${#paths[@]}" -eq 4 ]] || { echo "Invalid config/paths.yml paths" >&2; exit 1; }
status_dir="${paths[0]}"
env_dir="${paths[1]}"
curated_dir="${paths[3]}"
pipeline_begin p02 || exit 0

# Use the Conda environment created by p00; never fall back to system Python.
module load conda
[[ -d "$env_dir" ]] || { echo "Missing Conda environment: $env_dir. Run p00 first." >&2; exit 1; }
cd -- "$repo_dir"
echo "[SLURM] Account: ${SLURM_JOB_ACCOUNT:-unknown}; started at: $(date)"
args=()
if [[ "$overwrite" == true ]]; then
  args+=(--overwrite)
fi
conda run --prefix "$env_dir" python "$repo_dir/src/p02_curate_dataset.py" "${args[@]}"
echo "[SLURM] Finished at: $(date)"

# A failed Python process exits before this marker can be written.
pipeline_success p02 "$curated_dir"

#!/usr/bin/env bash
set -euo pipefail

# Submit a range of pipeline steps as Slurm jobs that run one after another: each job starts
# only after the previous one succeeds, and a failed step cancels the ones after it.
#
#   Usage: setup/run_pipeline.sh [--start pNN] [--stop pNN] [--overwrite]
#     --start      first step to run (default: the first step)
#     --stop       last step to run, inclusive (default: the last step)
#     --overwrite  passed to every step in the range: delete its outputs and rebuild
#
#   Example: setup/run_pipeline.sh --start p06 --overwrite
#
# The steps are the Slurm jobs in setup/ (pNN_*.slurm), in order. As when submitting a step on
# its own, a step that already completed is skipped unless --overwrite is given. p00 (the
# environment) and p01 (the download) run on the login node and are not part of the range.

setup_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "$setup_dir/pipeline_common.sh"

# ==== STEPS: every setup/pNN_*.slurm, in order ====
steps=()
for job_script in "$setup_dir"/p[0-9][0-9]_*.slurm; do
  name="$(basename -- "$job_script")"
  steps+=("${name%%_*}")
done

# ==== ARGUMENTS ====
usage() {
  echo "Usage: $0 [--start pNN] [--stop pNN] [--overwrite]   (steps: ${steps[*]})" >&2
  exit 2
}

start="${steps[0]}"
stop="${steps[-1]}"
step_args=()
while [[ "$#" -gt 0 ]]; do
  case "$1" in
    --start) [[ "$#" -ge 2 ]] || usage; start="$2"; shift 2 ;;
    --stop) [[ "$#" -ge 2 ]] || usage; stop="$2"; shift 2 ;;
    --overwrite) step_args=(--overwrite); shift ;;
    *) usage ;;
  esac
done

# Position of a step in the list; unknown steps are an error
step_index() {
  local i
  for i in "${!steps[@]}"; do
    [[ "${steps[$i]}" == "$1" ]] && { echo "$i"; return 0; }
  done
  echo "Unknown step: $1 (steps: ${steps[*]})" >&2
  return 1
}

first="$(step_index "$start")"
last="$(step_index "$stop")"
[[ "$first" -le "$last" ]] || { echo "--start $start comes after --stop $stop" >&2; exit 2; }
selected=("${steps[@]:first:last-first+1}")

# ==== SUBMIT, EACH STEP WAITING FOR THE ONE BEFORE ====
echo "Submitting ${selected[*]}${step_args[*]:+ with ${step_args[*]}}"
previous_job=""
for step in "${selected[@]}"; do
  after_previous=()
  if [[ -n "$previous_job" ]]; then
    # Start only if the previous job succeeded; cancel instead of waiting forever if it failed
    after_previous=(--dependency="afterok:$previous_job" --kill-on-invalid-dep=yes)
  fi
  previous_job="$(pipeline_submit "$step" "${after_previous[@]}" -- "${step_args[@]}")"
done
echo "All submitted. Follow progress with: squeue -u \$USER"

#!/usr/bin/env bash
set -euo pipefail

# Run a range of pipeline steps in order.
#
#   Usage: setup/run_pipeline.sh [--start pNN] [--stop pNN] [--overwrite]
#     --start      first step to run (default: p00)
#     --stop       last step to run, inclusive (default: the last step)
#     --overwrite  passed to every step in the range: delete its outputs and rebuild
#
#   Example: setup/run_pipeline.sh --start p06 --overwrite
#
# p00 (the Conda environment) and p01 (the download, which asks for your PhysioNet password)
# run here in the terminal. The steps after them are submitted as Slurm jobs that run one
# after another: each starts only after the previous one succeeds, and a failed step cancels
# the ones after it. As when running a step on its own, a step that already completed is
# skipped unless --overwrite is given.

setup_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "$setup_dir/pipeline_common.sh"

# ==== STEPS ====
# Run in this terminal: they set up what the jobs need, and p01 is interactive
declare -A terminal_scripts=([p00]="p00_setup_env.sh" [p01]="p01_download.sh")
steps=(p00 p01)

# Submitted as Slurm jobs: every setup/pNN_*.slurm, in order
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

# ==== RUN: terminal steps now, then each job waiting for the one before ====
echo "Running ${selected[*]}${step_args[*]:+ with ${step_args[*]}}"
previous_job=""
for step in "${selected[@]}"; do

  # --- p00, p01: here, in the foreground (a failure stops the run) ---
  if [[ -n "${terminal_scripts[$step]:-}" ]]; then
    echo "== $step"
    "$setup_dir/${terminal_scripts[$step]}" "${step_args[@]}"
    continue
  fi

  # --- Slurm steps: start only if the previous job succeeded; cancelled if it failed ---
  after_previous=()
  if [[ -n "$previous_job" ]]; then
    after_previous=(--dependency="afterok:$previous_job" --kill-on-invalid-dep=yes)
  fi
  previous_job="$(pipeline_submit "$step" "${after_previous[@]}" -- "${step_args[@]}")"
done

if [[ -n "$previous_job" ]]; then
  echo "All jobs submitted. Follow progress with: squeue -u \$USER"
fi

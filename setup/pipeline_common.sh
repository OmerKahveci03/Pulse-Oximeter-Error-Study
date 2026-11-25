#!/usr/bin/env bash

pipeline_paths() {
  local config_file="$1"
  local repo_dir
  # config/paths.yml lives one level below the repository root
  repo_dir="$(cd -- "$(dirname -- "$config_file")/.." && pwd)"
  python3 "$repo_dir/src/project_config.py" "$config_file" \
    status_dir env_dir raw_dir curated_dir
}

pipeline_parse_args() {
  overwrite=false
  if [[ "$#" -eq 1 && "$1" == "--overwrite" ]]; then
    overwrite=true
  elif [[ "$#" -ne 0 ]]; then
    echo "Usage: $0 [--overwrite]" >&2
    return 2
  fi
}

pipeline_begin() {
  local step="$1"
  marker="$status_dir/${step}_success.txt"
  if [[ -f "$marker" && "$overwrite" == false ]]; then
    echo "$step completed successfully earlier ($marker). Use --overwrite to rerun."
    return 1
  fi
  mkdir -p -- "$status_dir"
  if [[ "$overwrite" == true ]]; then
    rm -f -- "$marker"
  fi
}

pipeline_success() {
  local step="$1"
  local output_dir="$2"
  printf '%s completed at %s\nOutput directory: %s\n' \
    "$step" "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$output_dir" > "$marker"
  echo "$step completed successfully ($marker)."
}

# ==== SUBMITTING JOBS ====

# The Slurm account and QOS from .env (HPG_GROUP_NAME, optional HPG_SLURM_QOS), read
# without executing .env as shell code. Sets slurm_group, slurm_qos, slurm_qos_configured.
pipeline_slurm_account() {
  local env_file="$1" line
  [[ -f "$env_file" ]] || { echo "Missing $env_file; run setup/p00_setup_env.sh first." >&2; return 1; }

  slurm_group=""
  slurm_qos=""
  while IFS= read -r line || [[ -n "$line" ]]; do
    case "$line" in
      HPG_GROUP_NAME=*) slurm_group="${line#*=}" ;;
      HPG_SLURM_QOS=*) slurm_qos="${line#*=}" ;;
    esac
  done < "$env_file"

  # Drop comments, spaces and quotes
  slurm_group="${slurm_group%%#*}"
  slurm_qos="${slurm_qos%%#*}"
  slurm_group="${slurm_group//[[:space:]\"\']/}"
  slurm_qos="${slurm_qos//[[:space:]\"\']/}"

  [[ "$slurm_group" =~ ^[A-Za-z0-9_.-]+$ && "$slurm_group" != your_* ]] || {
    echo "Set HPG_GROUP_NAME in $env_file before submitting jobs." >&2
    return 1
  }
  slurm_qos_configured=false
  [[ -z "$slurm_qos" ]] || slurm_qos_configured=true
  slurm_qos="${slurm_qos:-$slurm_group}"
  [[ "$slurm_qos" =~ ^[A-Za-z0-9_.-]+$ && "$slurm_qos" != your_* ]] || {
    echo "Set a valid HPG_SLURM_QOS in $env_file." >&2
    return 1
  }
}

# Submit one step's Slurm job and print its job ID on stdout (messages go to stderr).
#   Usage:   pipeline_submit <step> [sbatch options...] [-- step arguments...]
#   Example: pipeline_submit p06 --dependency=afterok:123 -- --overwrite
# The job script is setup/<step>_*.slurm; logs go to logs/<step>_<job-id>.{out,err}.
# When the group's QOS is full (and .env sets no QOS), the burst QOS <group>-b is tried.
pipeline_submit() {
  local step="$1"
  shift

  # --- Split the arguments: sbatch options, then "--", then the step's own arguments ---
  local sbatch_options=()
  while [[ "$#" -gt 0 && "$1" != "--" ]]; do
    sbatch_options+=("$1")
    shift
  done
  [[ "$#" -eq 0 ]] || shift

  # --- The step's job script and the account to charge ---
  local setup_dir repo_dir
  setup_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
  repo_dir="$(cd -- "$setup_dir/.." && pwd)"
  local job_scripts=("$setup_dir/${step}"_*.slurm)
  [[ "${#job_scripts[@]}" -eq 1 && -f "${job_scripts[0]}" ]] || {
    echo "Expected exactly one Slurm script for $step in $setup_dir" >&2
    return 1
  }
  pipeline_slurm_account "$repo_dir/.env" || return 1

  # --- Submit (from the repository root: jobs use the submit directory as the repository) ---
  mkdir -p -- "$repo_dir/logs"
  local options=(--parsable --account="$slurm_group"
                 --output="$repo_dir/logs/${step}_%j.out" --error="$repo_dir/logs/${step}_%j.err"
                 "${sbatch_options[@]}")
  local job_id errors
  errors="$(mktemp)"
  if ! job_id="$(cd -- "$repo_dir" && sbatch "${options[@]}" --qos="$slurm_qos" "${job_scripts[0]}" "$@" 2>"$errors")"; then
    if [[ "$slurm_qos_configured" == false ]] && grep -Eq "QOSGrp(Cpu|Mem)Limit" "$errors"; then
      echo "QOS $slurm_qos is full; retrying on the burst QOS ${slurm_group}-b" >&2
      job_id="$(cd -- "$repo_dir" && sbatch "${options[@]}" --qos="${slurm_group}-b" "${job_scripts[0]}" "$@" 2>"$errors")" || {
        cat -- "$errors" >&2
        rm -f -- "$errors"
        return 1
      }
    else
      cat -- "$errors" >&2
      rm -f -- "$errors"
      return 1
    fi
  fi
  rm -f -- "$errors"

  job_id="${job_id%%;*}"  # --parsable prints "<id>" or "<id>;<cluster>"
  echo "$step submitted as job $job_id (log: logs/${step}_${job_id}.out)" >&2
  echo "$job_id"
}

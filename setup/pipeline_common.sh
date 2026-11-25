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

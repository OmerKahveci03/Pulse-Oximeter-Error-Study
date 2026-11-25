#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_dir="$(cd -- "$script_dir/.." && pwd)"
source "$script_dir/pipeline_common.sh"
pipeline_parse_args "$@"

# Give first-time users a local template without replacing existing credentials.
env_file="$repo_dir/.env"
if [[ ! -f "$env_file" ]]; then
  cp -- "$repo_dir/.env.example" "$env_file"
  chmod 600 "$env_file"
  echo "Created $env_file from .env.example. Fill in its values and rerun p00."
fi

# Report every missing value before creating directories or an environment.
missing=()
for key in PHYSIONET_USERNAME HPG_GROUP_NAME USER; do
  value="$(sed -n "s/^${key}=//p" "$env_file" | tail -n 1)"
  [[ -n "$value" ]] || value="${!key:-}"
  value="${value#\"}"
  value="${value%\"}"
  value="${value#\'}"
  value="${value%\'}"
  if [[ -z "$value" || "$value" == your_* ]]; then
    missing+=("$key")
  fi
done
if (( ${#missing[@]} )); then
  printf 'Set these variables in %s: %s\n' "$env_file" "${missing[*]}" >&2
  exit 1
fi

# Resolve paths from config/paths.yml and skip setup when its success marker exists.
command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }
mapfile -t paths < <(pipeline_paths "$repo_dir/config/paths.yml")
[[ "${#paths[@]}" -eq 4 ]] || { echo "Invalid config/paths.yml paths" >&2; exit 1; }
status_dir="${paths[0]}"
env_dir="${paths[1]}"
requirements_hash="$(sha256sum "$repo_dir/requirements.txt" | cut -d ' ' -f 1)"
if [[ -f "$status_dir/p00_success.txt" && "$overwrite" == false ]] &&
   ! grep -Fxq "Requirements SHA256: $requirements_hash" "$status_dir/p00_success.txt"; then
  echo "requirements.txt changed; refreshing the existing Conda environment."
  rm -f -- "$status_dir/p00_success.txt"
fi
pipeline_begin p00 || exit 0

# Load HiPerGator's Conda module if it is not already on PATH.
if ! command -v conda >/dev/null 2>&1 && command -v module >/dev/null 2>&1; then
  module load conda
fi
command -v conda >/dev/null || { echo "conda is required on HiPerGator" >&2; exit 1; }

# Rebuild an old Python 3.11 environment left by an earlier failed setup.
if [[ -d "$env_dir" ]]; then
  if [[ "$overwrite" == true ]] || ! conda run --prefix "$env_dir" python -c 'import sys; assert sys.version_info[:2] == (3, 12)'; then
    echo "Recreating Conda environment at $env_dir with Python 3.12."
    conda env remove --yes --prefix "$env_dir"
  fi
fi
if [[ ! -d "$env_dir" ]]; then
  conda create --yes --prefix "$env_dir" python=3.12 pip
fi

# Install the pinned project dependencies into the environment actually used.
conda run --prefix "$env_dir" python -m pip install -r "$repo_dir/requirements.txt"
conda run --prefix "$env_dir" python -c 'import pandas, openpyxl, pyarrow, yaml; print("Environment verified")'

# Write the marker only after Conda has finished successfully.
pipeline_success p00 "$env_dir"
printf 'Requirements SHA256: %s\n' "$requirements_hash" >> "$marker"

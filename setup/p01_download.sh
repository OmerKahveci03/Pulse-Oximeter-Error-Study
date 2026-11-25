#!/usr/bin/env bash
set -euo pipefail

# Download the pinned MIMIC-IV release. Each runner needs its own PhysioNet access.
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_dir="$(cd -- "$script_dir/.." && pwd)"
config_file="$repo_dir/config/paths.yml"
source "$script_dir/pipeline_common.sh"
pipeline_parse_args "$@"

for command in wget python3; do
  command -v "$command" >/dev/null 2>&1 || { echo "Required command missing: $command" >&2; exit 1; }
done

mapfile -t paths < <(pipeline_paths "$config_file")
[[ "${#paths[@]}" -eq 4 ]] || { echo "Invalid config/paths.yml paths" >&2; exit 1; }
status_dir="${paths[0]}"
raw_dir="${paths[2]}"
pipeline_begin p01 || exit 0

mkdir -p -- "$raw_dir"
if [[ "$overwrite" == true ]]; then
  # Only remove this pinned release, leaving other raw datasets alone.
  rm -rf -- "$raw_dir/mimiciv/3.1"
fi

# Read only the username from .env; never execute its contents as shell code.
if [[ -z "${PHYSIONET_USERNAME:-}" && -f "$repo_dir/.env" ]]; then
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" =~ ^PHYSIONET_USERNAME=[[:space:]]*([^[:space:]#]+) ]]; then
      PHYSIONET_USERNAME="${BASH_REMATCH[1]}"
    fi
  done < "$repo_dir/.env"
fi

# GNU Wget reads ~/.netrc by default. With a username, ask for the password
# interactively so it never appears in command-line arguments or .env.
auth=()
if [[ -n "${PHYSIONET_USERNAME:-}" ]]; then
  [[ -t 0 ]] || { echo "PHYSIONET_USERNAME requires an interactive terminal; use ~/.netrc for unattended runs." >&2; exit 1; }
  auth=(--user="$PHYSIONET_USERNAME" --ask-password)
fi

wget "${auth[@]}" \
  --recursive --no-parent --no-host-directories --cut-dirs=1 \
  --continue --timestamping \
  --directory-prefix="$raw_dir" \
  "https://physionet.org/files/mimiciv/3.1/"

pipeline_success p01 "$raw_dir/mimiciv/3.1"

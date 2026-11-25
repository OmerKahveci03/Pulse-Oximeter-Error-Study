#!/usr/bin/env bash
set -euo pipefail

# Submit p02 (curate the MIMIC-IV dataset) as a Slurm job.
#   Usage: setup/p02_submit_curate_dataset.sh [--overwrite]
# To run several steps in order, use setup/run_pipeline.sh.
setup_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "$setup_dir/pipeline_common.sh"
pipeline_parse_args "$@"  # reject unknown arguments before submitting
pipeline_submit p02 -- "$@" > /dev/null

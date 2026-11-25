#!/usr/bin/env bash
set -euo pipefail

# Submit p07 (build the cohorts and splits) as a Slurm job.
#   Usage: setup/p07_submit_build_cohorts.sh [--overwrite]
# To run several steps in order, use setup/run_pipeline.sh.
setup_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "$setup_dir/pipeline_common.sh"
pipeline_parse_args "$@"  # reject unknown arguments before submitting
pipeline_submit p07 -- "$@" > /dev/null

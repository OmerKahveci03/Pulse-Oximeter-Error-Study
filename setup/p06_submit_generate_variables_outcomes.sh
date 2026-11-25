#!/usr/bin/env bash
set -euo pipefail

# Submit p06 (build the analysis table) as a Slurm job.
#   Usage: setup/p06_submit_generate_variables_outcomes.sh [--overwrite]
# To run several steps in order, use setup/run_pipeline.sh.
setup_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "$setup_dir/pipeline_common.sh"
pipeline_parse_args "$@"  # reject unknown arguments before submitting
pipeline_submit p06 -- "$@" > /dev/null

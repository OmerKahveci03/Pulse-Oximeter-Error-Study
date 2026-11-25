#!/usr/bin/env bash
set -euo pipefail

# Submit p08 (run the Aim 1 error association analyses) as a Slurm job.
#   Usage: setup/p08_submit_error_association.sh [--overwrite]
# To run several steps in order, use setup/run_pipeline.sh.
setup_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "$setup_dir/pipeline_common.sh"
pipeline_parse_args "$@"  # reject unknown arguments before submitting
pipeline_submit p08 -- "$@" > /dev/null

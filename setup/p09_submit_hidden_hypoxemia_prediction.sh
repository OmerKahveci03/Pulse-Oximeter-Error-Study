#!/usr/bin/env bash
set -euo pipefail

# Submit p09 (predict hidden hypoxemia, Aim 2) as a Slurm job.
#   Usage: setup/p09_submit_hidden_hypoxemia_prediction.sh [--overwrite]
# To run several steps in order, use setup/run_pipeline.sh.
setup_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "$setup_dir/pipeline_common.sh"
pipeline_parse_args "$@"  # reject unknown arguments before submitting
pipeline_submit p09 -- "$@" > /dev/null

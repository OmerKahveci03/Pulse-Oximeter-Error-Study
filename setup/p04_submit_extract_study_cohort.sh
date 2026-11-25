#!/usr/bin/env bash
set -euo pipefail

# Submit p04 (extract the study cohort) as a Slurm job.
#   Usage: setup/p04_submit_extract_study_cohort.sh [--overwrite]
# To run several steps in order, use setup/run_pipeline.sh.
setup_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "$setup_dir/pipeline_common.sh"
pipeline_parse_args "$@"  # reject unknown arguments before submitting
pipeline_submit p04 -- "$@" > /dev/null

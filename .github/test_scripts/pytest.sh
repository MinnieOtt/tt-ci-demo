#!/usr/bin/env bash
# Contract (from ci/run_batch.py): TEST_ARGS, TEST_REPORT_PATH, RUNS_ON, IMAGE_NAME, TT_SIM, TT_CHIPS
set -uo pipefail
# shellcheck disable=SC2086
python -m pytest $TEST_ARGS -q --junitxml="$TEST_REPORT_PATH" -o junit_family=xunit2

#!/usr/bin/env python3
"""Run one matrix batch: each test via its script, timed, JUnit per test.

Writes reports/<safe-id>.xml and reports/durations-<job>.json. Never stops on
first failure (fail-fast hides signal); exits non-zero if anything failed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


def safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s)


def main():
    tests = json.loads(os.environ["BATCH_TESTS"])
    out = Path(os.environ.get("REPORT_DIR", "reports"))
    out.mkdir(parents=True, exist_ok=True)
    durations, failed, index = {}, [], {}
    for t in tests:
        report = out / f"{safe(t['id'])}.xml"
        index[report.name] = t["id"]
        env = {**os.environ, "TEST_ARGS": t["args"], "TEST_REPORT_PATH": str(report), "TEST_ID": t["id"]}
        start = time.monotonic()
        print(f"::group::{t['id']}", flush=True)
        rc = subprocess.call(["bash", f".github/test_scripts/{t['script']}"], env=env)
        print("::endgroup::", flush=True)
        durations[t["id"]] = round(time.monotonic() - start, 2)
        if rc != 0:
            failed.append(t["id"])
            print(f"::error title=test failed::{t['id']} (rc={rc})")
    job = safe(os.environ.get("JOB_NAME", "local"))
    (out / f"durations-{job}.json").write_text(json.dumps(durations))
    # report file -> suite id, so the ETL can recover hw/image without parsing filenames
    (out / f"index-{job}.json").write_text(json.dumps(index))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

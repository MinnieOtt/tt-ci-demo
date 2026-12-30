#!/usr/bin/env python3
"""ETL one workflow run -> NDJSON records (run, job, test).

Source: GitHub REST (via `gh api`, which handles auth/redirects) + JUnit XML
artifacts written by ci/run_batch.py. Output is append-only and schema-light so
it can land in a git branch (demo), S3, BigQuery or Postgres unchanged.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

SUITE_RE = re.compile(r"^(?P<suite>[^\[]+)\[(?P<hw>[^,\]]+),(?P<image>[^\]]+)\]$")


def gh_api(path: str):
    out = subprocess.run(["gh", "api", "--paginate", "--slurp", path], check=True, capture_output=True, text=True)
    pages = json.loads(out.stdout)
    return pages


def ts(s: str | None) -> float | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


def run_records(run: dict, jobs: list[dict]) -> list[dict]:
    recs = [{
        "kind": "run",
        "run_id": run["id"],
        "attempt": run.get("run_attempt", 1),
        "workflow": run.get("name"),
        "event": run.get("event"),
        "branch": run.get("head_branch"),
        "sha": run.get("head_sha"),
        "pr": (run.get("pull_requests") or [{}])[0].get("number"),
        "conclusion": run.get("conclusion"),
        "created_at": run.get("created_at"),
        "updated_at": run.get("updated_at"),
        "actor": (run.get("actor") or {}).get("login"),
    }]
    for j in jobs:
        created, started, done = ts(j.get("created_at")), ts(j.get("started_at")), ts(j.get("completed_at"))
        recs.append({
            "kind": "job",
            "run_id": run["id"],
            "job_id": j["id"],
            "name": j["name"],
            "conclusion": j.get("conclusion"),
            "runner_name": j.get("runner_name"),
            "labels": j.get("labels", []),
            "started_at": j.get("started_at"),
            "queue_s": round(started - created, 1) if created and started else None,
            "duration_s": round(done - started, 1) if started and done else None,
        })
    return recs


def file_from_classname(classname: str) -> str | None:
    """pytest xunit2 omits file=; recover tests/core/test_x.py from tests.core.test_x[.Class]."""
    parts = classname.split(".")
    for i, p in enumerate(parts):
        if p.startswith("test_"):  # not the "tests" package dir
            return "/".join(parts[: i + 1]) + ".py"
    return None


def parse_junit(path: Path, suite_id: str, run: dict) -> list[dict]:
    m = SUITE_RE.match(suite_id)
    suite, hw, image = (m["suite"], m["hw"], m["image"]) if m else (suite_id, None, None)
    recs = []
    root = ET.parse(path).getroot()
    for tc in root.iter("testcase"):
        status, message, text = "pass", None, None
        for tag in ("failure", "error", "skipped"):
            el = tc.find(tag)
            if el is not None:
                status = {"failure": "fail", "error": "error", "skipped": "skip"}[tag]
                message = (el.get("message") or "")[:500]
                text = (el.text or "")[-2000:]  # tail of traceback carries the signal
                break
        cls = tc.get("classname", "")
        recs.append({
            "kind": "test",
            "run_id": run["id"],
            "attempt": run.get("run_attempt", 1),
            "sha": run.get("head_sha"),
            "branch": run.get("head_branch"),
            "event": run.get("event"),
            "ts": run.get("created_at"),
            "suite": suite,
            "hw": hw,
            "image": image,
            "test_id": f"{suite}[{hw},{image}]::{cls}::{tc.get('name')}",
            "file": tc.get("file") or file_from_classname(cls),
            "status": status,
            "duration_s": float(tc.get("time") or 0),
            "message": message,
            "text": text,
        })
    return recs


def collect(run: dict, jobs: list[dict], artifacts: Path) -> list[dict]:
    recs = run_records(run, jobs)
    index = {}
    for f in artifacts.rglob("index-*.json"):
        index.update(json.loads(f.read_text()))
    for xml in sorted(artifacts.rglob("*.xml")):
        recs += parse_junit(xml, index.get(xml.name, xml.stem), run)
    return recs


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=False)
    p.add_argument("--run-id", required=True)
    p.add_argument("--attempt", default="1")
    p.add_argument("--artifacts", default="artifacts")
    p.add_argument("--out", default="record.ndjson")
    p.add_argument("--offline-run", help="JSON file with {run, jobs} instead of calling the API")
    a = p.parse_args()

    if a.offline_run:
        blob = json.loads(Path(a.offline_run).read_text())
        run, jobs = blob["run"], blob["jobs"]
    else:
        base = f"repos/{a.repo}/actions/runs/{a.run_id}"
        run = gh_api(f"{base}/attempts/{a.attempt}")[0]
        jobs = [j for page in gh_api(f"{base}/attempts/{a.attempt}/jobs?per_page=100") for j in page["jobs"]]

    recs = collect(run, jobs, Path(a.artifacts))
    Path(a.out).write_text("".join(json.dumps(r) + "\n" for r in recs))
    kinds = {k: sum(r["kind"] == k for r in recs) for k in ("run", "job", "test")}
    print(f"wrote {a.out}: {kinds}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Generate 14 days of realistic CI history (same NDJSON schema as collect.py).

Planted scenarios, so the demo has known ground truth:
  * REGRESSION  unit-ops::test_matmul_pcc goes red on main at a specific commit
                (PCC drops below 0.99) and stays red: expect a bisect window.
  * FLAKY       hw-sanity[n300]::test_eth_link_training fails ~20% at random;
                some failed runs were re-run (attempt 2) and passed on the same SHA.
  * INFRA       llmbox jobs intermittently hit "Device timeout on chip N" across
                every test in the job: one cluster, many tests, infra category.
  * PR NOISE    PR-only failures that must NOT be broadcast or treated as main breakage.
  * CAPACITY    llmbox is scarce: queue times an order of magnitude above cpu.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

NOW = datetime(2026, 11, 27, 20, 0, tzinfo=timezone.utc)

SUITES = [  # (suite, hw, image, [(classname, test, file)])
    ("unit-core", "cpu", "py312", [("tests.core.test_core", "test_tile_layout_pads"),
                                   ("tests.core.test_core", "test_tile_layout_exact")]),
    ("unit-ops", "cpu", "py312", [("tests.ops.test_ops", "test_matmul_identity"),
                                  ("tests.ops.test_ops", "test_matmul_pcc")]),
    *[("hw-sanity", hw, "py312", [("tests.hw.test_device", "test_device_opens"),
                                  ("tests.hw.test_device", "test_eth_link_training"),
                                  ("tests.hw.test_device", "test_multichip_allreduce")])
      for hw in ("n150", "n300", "p150")],
    *[("hw-multichip", "llmbox", img, [("tests.hw.test_device", "test_multichip_allreduce"),
                                       ("tests.hw.test_device", "test_device_opens")])
      for img in ("py312", "py311")],
]
QUEUE = {"cpu": (5, 40), "n150": (30, 240), "n300": (60, 420), "p150": (90, 600), "llmbox": (600, 2400)}


def sha(i: int, salt: str = "") -> str:
    return hashlib.sha1(f"{salt}{i}".encode()).hexdigest()


def iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def gen(rng: random.Random, n_main=42, n_nightly=14, n_pr=30, regress_at=36):
    recs, run_id = [], 9_000_000
    events = []
    start = NOW - timedelta(days=14)
    for i in range(n_main):
        events.append(("push", "main", start + timedelta(hours=8 * i + rng.uniform(0, 3)), sha(i), i))
    for i in range(n_nightly):
        events.append(("schedule", "main", start + timedelta(days=i, hours=9.3), None, None))
    for i in range(n_pr):
        events.append(("pull_request", f"feature/{i % 9}", start + timedelta(hours=rng.uniform(0, 336)), sha(i, "pr"), None))
    events.sort(key=lambda e: e[2])

    last_main_sha, last_main_idx = sha(0), 0
    for event, branch, t, s, idx in events:
        if branch == "main":
            if event == "push":
                last_main_sha, last_main_idx = s, idx
            else:
                s, idx = last_main_sha, last_main_idx  # nightly tests current HEAD
        regressed = branch == "main" and idx >= regress_at
        attempts = [1]
        run_id += 1
        for attempt in attempts:
            run_fail, flaky_hit = False, False
            jobs, tests = [], []
            for suite, hw, image, cases in SUITES:
                if event == "pull_request" and hw != "cpu" and rng.random() < 0.5:
                    continue  # change-gating skips hw on many PRs
                q = rng.uniform(*QUEUE[hw])
                started = t + timedelta(seconds=60 + q)
                dur = rng.uniform(60, 400) * (3 if hw == "llmbox" else 1)
                infra_hang = hw == "llmbox" and rng.random() < 0.12
                job_failed = False
                for cls, name in cases:
                    file = cls.replace(".", "/") + ".py"
                    status, msg, text = "pass", None, None
                    if infra_hang:
                        chip = rng.randint(0, 7)
                        status = "error"
                        msg = f"RuntimeError: Device timeout on chip {chip} after {rng.choice([3000, 5000])}ms"
                        text = (f"src/ttdemo/device.py:{rng.randint(8, 14)}: in open_device\n"
                                f"RuntimeError: Device timeout on chip {chip}")
                    elif name == "test_matmul_pcc" and regressed:
                        v = rng.uniform(0.97, 0.989)
                        status = "fail"
                        msg = f"AssertionError: PCC {v:.4f} < 0.99 (out tensor at 0x{rng.getrandbits(48):x})"
                        text = f"{file}:11: in test_matmul_pcc\n    assert pcc(out, ref) > 0.99\nE   {msg}"
                    elif name == "test_eth_link_training" and hw == "n300" and attempt == 1 and rng.random() < 0.2:
                        status, flaky_hit = "fail", True
                        msg = "AssertionError: eth link training timeout on chip 1"
                        text = f"{file}:18: in test_eth_link_training\nE   {msg}"
                    elif event == "pull_request" and name == "test_tile_layout_pads" and rng.random() < 0.25:
                        status = "fail"
                        msg = "AssertionError: assert (32, 32) == (32, 64)"
                        text = f"{file}:5: in test_tile_layout_pads\nE   {msg}"
                    elif name == "test_multichip_allreduce" and hw in ("n150", "p150"):
                        status = "skip"
                    job_failed |= status in ("fail", "error")
                    tests.append({
                        "kind": "test", "run_id": run_id, "attempt": attempt, "sha": s, "branch": branch,
                        "event": event, "ts": iso(t), "suite": suite, "hw": hw, "image": image,
                        "test_id": f"{suite}[{hw},{image}]::{cls}::{name}", "file": file, "status": status,
                        "duration_s": round(rng.uniform(0.1, 30), 2), "message": msg, "text": text,
                    })
                run_fail |= job_failed
                jobs.append({
                    "kind": "job", "run_id": run_id, "job_id": run_id * 100 + len(jobs), "name": f"test {hw}/{image}#0",
                    "conclusion": "failure" if job_failed else "success", "runner_name": f"{hw}-runner-{rng.randint(1, 4)}",
                    "labels": [hw], "started_at": iso(started), "queue_s": round(q, 1), "duration_s": round(dur, 1),
                })
            recs.append({
                "kind": "run", "run_id": run_id, "attempt": attempt, "workflow": "Merge Gate", "event": event,
                "branch": branch, "sha": s, "pr": None if branch == "main" else 100 + int(branch.split("/")[1]),
                "conclusion": "failure" if run_fail else "success", "created_at": iso(t),
                "updated_at": iso(t + timedelta(minutes=40)), "actor": "dev",
            })
            recs += jobs + tests
            # a human hits "re-run failed jobs" on main flakes about half the time
            if flaky_hit and branch == "main" and attempt == 1 and not regressed and rng.random() < 0.5:
                attempts.append(2)
    return recs


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="demo-data/runs")
    p.add_argument("--seed", type=int, default=7)
    a = p.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.ndjson"):
        f.unlink()
    recs = gen(random.Random(a.seed))
    by_run = {}
    for r in recs:
        by_run.setdefault((r["run_id"], r.get("attempt", 1)), []).append(r)
    for (rid, att), rs in by_run.items():
        (out / f"{rid}-{att}.ndjson").write_text("".join(json.dumps(r) + "\n" for r in rs))
    print(f"wrote {len(by_run)} run files, {len(recs)} records -> {out}")


if __name__ == "__main__":
    main()

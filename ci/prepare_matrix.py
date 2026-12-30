#!/usr/bin/env python3
"""Expand tests.json into a GitHub Actions matrix of duration-balanced batches.

Mirrors tt-mlir's prepare-run: group rows by (hardware label, image), then
bin-pack tests into batches so short tests don't each pay runner setup cost.
Durations come from the last push-to-main run (test-durations artifact).
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

DEFAULT_DURATION_S = 60.0


def as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def expand(tests: list[dict]) -> list[dict]:
    """Fan out array-valued runs-on/image into concrete rows; enforce uniqueness."""
    rows, seen = [], set()
    for t in tests:
        for hw, image in itertools.product(as_list(t["runs-on"]), as_list(t["image"])):
            row = {**t, "hw": hw, "image": image}
            row.pop("runs-on", None)
            row["id"] = f"{t['name']}[{hw},{image}]"
            key = (hw, image, t["script"], t.get("args", ""))
            if key in seen:
                raise ValueError(f"duplicate matrix row (hw, image, script, args): {key}")
            seen.add(key)
            rows.append(row)
    return rows


def select(rows, changes: set[str], full: bool, suites: set[str] | None, hw: set[str] | None):
    out = []
    for r in rows:
        if suites and r["name"] not in suites:
            continue
        if hw and r["hw"] not in hw:
            continue
        cond = set(as_list(r.get("if")))
        if full or suites or not cond or cond & changes:
            out.append(r)
    return out


def lpt_pack(items: list[tuple[str, float]], n_bins: int) -> list[list[tuple[str, float]]]:
    """Longest-processing-time-first greedy packing: within 4/3 of optimal makespan."""
    bins = [[] for _ in range(n_bins)]
    loads = [0.0] * n_bins
    for item in sorted(items, key=lambda x: (-x[1], x[0])):
        i = min(range(n_bins), key=lambda k: (loads[k], k))
        bins[i].append(item)
        loads[i] += item[1]
    return [b for b in bins if b]


def build_matrix(rows, runners, durations, target_batch_s, setup_s):
    groups = defaultdict(list)
    for r in rows:
        groups[(r["hw"], r["image"])].append(r)

    include = []
    for (hw, image), grp in sorted(groups.items()):
        if hw not in runners["labels"]:
            raise ValueError(f"unknown hardware label {hw!r}; add it to runners.json")
        lab = runners["labels"][hw]
        timed = [(r["id"], float(durations.get(r["id"], DEFAULT_DURATION_S))) for r in grp]
        total = sum(d for _, d in timed)
        n_bins = max(1, min(len(timed), math.ceil(total / target_batch_s)))
        by_id = {r["id"]: r for r in grp}
        for idx, b in enumerate(lpt_pack(timed, n_bins)):
            include.append({
                "name": f"{hw}/{image}#{idx}",
                "hw": hw,
                "runner": lab["runs-on"],
                "image": image,
                "container": runners["images"][image],
                "sim": lab.get("sim", False),
                "chips": lab.get("chips", 0),
                "est_seconds": round(sum(d for _, d in b) + setup_s),
                "tests": json.dumps([
                    {"id": i, "script": by_id[i]["script"], "args": by_id[i].get("args", "")}
                    for i, _ in b
                ]),
            })
    return {"include": include}


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--tests", default=".github/settings/tests.json")
    p.add_argument("--runners", default=".github/settings/runners.json")
    p.add_argument("--durations", default="", help="JSON {test_id: seconds}; missing is fine")
    p.add_argument("--changes", default="[]", help="JSON list of change flags from paths-filter")
    p.add_argument("--full", action="store_true", help="manual or CI change: ignore 'if' gating")
    p.add_argument("--suites", default="", help="comma list; restricts and bypasses gating")
    p.add_argument("--hw", default="", help="comma list of hardware labels")
    p.add_argument("--target-batch-seconds", type=float, default=600)
    p.add_argument("--setup-seconds", type=float, default=240, help="per-job runner setup cost")
    a = p.parse_args(argv)

    tests = json.loads(Path(a.tests).read_text())["tests"]
    runners = json.loads(Path(a.runners).read_text())
    durations = {}
    if a.durations and Path(a.durations).exists():
        durations = json.loads(Path(a.durations).read_text())

    rows = select(
        expand(tests),
        changes=set(json.loads(a.changes or "[]")),
        full=a.full,
        suites={s for s in a.suites.split(",") if s} or None,
        hw={h for h in a.hw.split(",") if h} or None,
    )
    matrix = build_matrix(rows, runners, durations, a.target_batch_seconds, a.setup_seconds)
    print(json.dumps(matrix))
    print(f"{len(rows)} tests -> {len(matrix['include'])} jobs", file=sys.stderr)


if __name__ == "__main__":
    main()

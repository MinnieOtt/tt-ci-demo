#!/usr/bin/env python3
"""Open (or update) one GitHub issue per main regression, deduped by signature.

Marker `<!-- ci-sig:<sig> -->` in the body is the idempotency key, so re-running
the aggregator comments on the existing issue instead of spamming new ones.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--report", default="report.json")
    p.add_argument("--label", default="ci-regression")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    rep = json.loads(Path(a.report).read_text())

    existing = {}
    if not a.dry_run:
        gh("label", "create", a.label, "--color", "B60205", "--force")
        for i in json.loads(gh("issue", "list", "--label", a.label, "--state", "open", "--json", "number,body", "--limit", "200")):
            for part in i["body"].split("<!-- ci-sig:")[1:]:
                existing[part.split(" ")[0]] = i["number"]

    for r in rep["regressions"]:
        sig = f"{r['signature']}-{r['test_id']}"
        body = (f"<!-- ci-sig:{sig} -->\n**Test:** `{r['test_id']}`\n**Hardware:** {r['hw']}\n"
                f"**Red for:** {r['streak']} consecutive main runs\n"
                f"**Bisect window:** `{r['last_good_sha']}..{r['first_bad_sha']}`\n"
                f"**Owners:** {' '.join(r['owners']) or 'unowned'}\n\n"
                f"`git log --oneline {r['last_good_sha'][:12]}..{r['first_bad_sha'][:12]}`")
        if a.dry_run:
            print(f"[dry-run] would {'update' if sig in existing else 'open'}: {r['test_id']}")
        elif sig in existing:
            gh("issue", "comment", str(existing[sig]), "--body", f"Still red: {r['streak']} runs.")
        else:
            args = ["issue", "create", "--title", f"[CI regression] {r['test_id']}", "--body", body, "--label", a.label]
            for o in r["owners"]:
                if not o.startswith("@") or "/" in o:
                    continue  # teams can't be assignees; they're @-mentioned in the body
                args += ["--assignee", o.lstrip("@")]
            print(gh(*args).strip())


if __name__ == "__main__":
    main()

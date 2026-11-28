#!/usr/bin/env python3
"""Post the elevated part of report.json to Slack, pinging owners.

Owner handles map through .github/settings/owners.json (GitHub team -> Slack
user/group ID). Unmapped owners are printed as-is so nothing is silently dropped.
No-op (prints the payload) when SLACK_WEBHOOK_URL is unset.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.request
from pathlib import Path


def mention(owner: str, mapping: dict) -> str:
    sid = mapping.get(owner)
    if not sid:
        return owner
    return f"<!subteam^{sid}>" if sid.startswith("S") else f"<@{sid}>"


def build(rep: dict, mapping: dict, elevate: int, run_url: str) -> dict:
    h = rep["health"]
    lines = [f"*CI digest* · main {'🔴 red' if h['main_currently_red'] else '🟢 green'} · "
             f"success {round((h['main_success_rate'] or 0) * 100, 1)}% · "
             f"queue p90 {h['job_queue_s_p90']}s"]
    for r in rep["regressions"]:
        who = " ".join(mention(o, mapping) for o in r["owners"]) or "unowned"
        lines.append(f"• *Regression* `{r['test_id']}` red {r['streak']} runs, "
                     f"window `{r['last_good_sha'][:8]}..{r['first_bad_sha'][:8]}` → {who}")
    for c in rep["clusters"][:elevate]:
        if not c["on_main"]:
            continue  # PR-only failures are the author's problem, not a broadcast
        who = " ".join(mention(o, mapping) for o in c["owners"]) or "unowned"
        lines.append(f"• *{c['category']}* `{c['pattern'][:90]}` · {c['runs']} runs · {len(c['tests'])} tests → {who}")
    flaky = rep["flaky"][:3]
    if flaky:
        lines.append("• *Flaky:* " + ", ".join(f"`{f['test_id']}` ({round(f['fail_rate'] * 100)}%)" for f in flaky))
    if run_url:
        lines.append(f"<{run_url}|full report>")
    return {"text": "\n".join(lines)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--report", default="report.json")
    p.add_argument("--owners-map", default=".github/settings/owners.json")
    p.add_argument("--elevate", type=int, default=5)
    p.add_argument("--run-url", default=os.environ.get("RUN_URL", ""))
    a = p.parse_args()
    rep = json.loads(Path(a.report).read_text())
    mapping = json.loads(Path(a.owners_map).read_text()).get("slack", {}) if Path(a.owners_map).exists() else {}
    payload = build(rep, mapping, a.elevate, a.run_url)
    hook = os.environ.get("SLACK_WEBHOOK_URL")
    if not hook:
        print(payload["text"])
        return
    req = urllib.request.Request(hook, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10).read()
    print("posted to Slack")


if __name__ == "__main__":
    main()

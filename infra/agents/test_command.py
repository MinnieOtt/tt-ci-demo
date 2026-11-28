#!/usr/bin/env python3
"""/test PR command: parse -> (optionally) ask an LLM -> intersect with allowlist.

Grammar
  /test                      change-gated run (same selection as a push)
  /test all                  full matrix
  /test unit-ops hw-sanity   named suites
  /test hw=n150,p150         restrict hardware (combinable)
  /test auto                 LLM picks suites from the diff; allowlist still wins

Prints GitHub step outputs: suites, hw, full, summary. Never dispatches itself;
the workflow does that with a scoped token, so this script can't exceed policy.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "ci"))
import llm  # noqa: E402
from prepare_matrix import expand, select  # noqa: E402


def parse(body: str) -> dict:
    first = body.strip().splitlines()[0] if body.strip() else ""
    toks = first.split()
    if not toks or toks[0] != "/test":
        raise ValueError("not a /test command")
    req = {"suites": [], "hw": [], "full": False, "auto": False, "unknown": []}
    for t in toks[1:]:
        if t == "all":
            req["full"] = True
        elif t == "auto":
            req["auto"] = True
        elif t.startswith("hw="):
            req["hw"] += [h for h in t[3:].split(",") if h]
        elif t.replace("-", "").isalnum():
            req["suites"].append(t)
        else:
            req["unknown"].append(t)
    return req


def llm_pick(files: list[str], tests: list[dict], allow: dict) -> tuple[list[str], str]:
    system = ("You select CI test suites for a pull request. Reply with JSON only: "
              '{"suites": [...], "reason": "<one sentence>"}. Choose only from the provided suite names. '
              "Prefer the smallest set that covers the changed code; include hardware suites only if "
              "device/kernel code changed.")
    user = json.dumps({"changed_files": files[:300], "suites": [
        {"name": t["name"], "args": t.get("args"), "gated_by": t.get("if")} for t in tests
        if t["name"] in allow["suites"]]})
    out = llm.extract_json(llm.complete(system, user, 400))
    return [s for s in out.get("suites", []) if isinstance(s, str)], str(out.get("reason", ""))[:300]


def resolve(req: dict, allow: dict, files: list[str], tests: list[dict]) -> dict:
    notes, reason = [], ""
    suites = list(req["suites"])
    if req["auto"]:
        if not llm.available():
            notes.append("`auto` needs ANTHROPIC_API_KEY; falling back to change gating.")
        else:
            try:
                picked, reason = llm_pick(files, tests, allow)
                suites += picked
            except Exception as e:  # model failure degrades to deterministic path, never blocks
                notes.append(f"LLM selection failed ({type(e).__name__}); falling back to change gating.")

    ok_suites = sorted({s for s in suites if s in allow["suites"]})
    ok_hw = sorted({h for h in req["hw"] if h in allow["hw"]})
    rejected = sorted(set(suites) - set(ok_suites)) + sorted(set(req["hw"]) - set(ok_hw)) + req["unknown"]
    if rejected:
        notes.append("Rejected (not allowlisted): " + ", ".join(f"`{r}`" for r in rejected))

    # Plan before dispatch: an explicit selection that matches nothing must not become a green no-op.
    plan, dispatch = None, True
    if ok_suites or ok_hw:
        rows = select(expand(tests), set(), req["full"], set(ok_suites) or None, set(ok_hw) or None)
        plan = [r["id"] for r in rows]
        if not plan:
            dispatch = False
            where = {}
            for r in expand(tests):
                if not ok_suites or r["name"] in ok_suites:
                    where.setdefault(r["name"], set()).add(r["hw"])
            hint = "; ".join(f"`{s}` runs on {', '.join(sorted(h))}" for s, h in sorted(where.items()))
            notes.append(f"Nothing to run: no suite matches that hardware. {hint}.")

    mode = "full matrix" if req["full"] else (f"suites {', '.join(ok_suites)}" if ok_suites else "change-gated")
    target = mode + (f" on {', '.join(ok_hw)}" if ok_hw else "")
    head = f"**/test** → dispatching Merge Gate: {target}" if dispatch else f"**/test** → ⛔ not dispatched ({target})"
    summary = [head]
    if plan:
        summary.append("Plan: " + ", ".join(f"`{p}`" for p in plan))
    if reason:
        summary.append(f"> 🤖 {reason}")
    summary += [f"- {n}" for n in notes]
    return {"suites": ",".join(ok_suites), "hw": ",".join(ok_hw), "full": str(req["full"]).lower(),
            "dispatch": str(dispatch).lower(), "summary": "\n".join(summary)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--allowlist", default=".github/settings/test-command-allowlist.json")
    p.add_argument("--tests", default=".github/settings/tests.json")
    p.add_argument("--files", default="changed_files.txt")
    a = p.parse_args()
    allow = json.loads(Path(a.allowlist).read_text())
    tests = json.loads(Path(a.tests).read_text())["tests"]
    files = Path(a.files).read_text().split() if Path(a.files).exists() else []
    res = resolve(parse(os.environ["COMMENT_BODY"]), allow, files, tests)

    out = os.environ.get("GITHUB_OUTPUT")
    with open(out, "a") if out else sys.stdout as fh:
        for k in ("suites", "hw", "full", "dispatch"):
            fh.write(f"{k}={res[k]}\n")
        fh.write(f"summary<<EOF\n{res['summary']}\nEOF\n")


if __name__ == "__main__":
    main()

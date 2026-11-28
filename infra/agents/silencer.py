#!/usr/bin/env python3
"""Silencer: find recurring log noise on green main runs, propose a minimal fix as a draft PR.

Pipeline
  1. Pull logs of the last N *successful* Merge Gate jobs on main (noise on green
     runs is pure cost: it buries real failures).
  2. Normalize lines, keep warning-like ones, score by share of jobs they appear in.
  3. For the top candidate that points at a file in an allowed path, ask the LLM
     for a unified diff that fixes the cause (not a suppression).
  4. Mechanical guardrails, all must pass, or no PR:
       - patch applies cleanly, touches only allowed paths, <= MAX_DIFF_LINES
       - tests still pass
       - the noisy line count drops (re-run pytest locally and grep)
       - no open silencer PR already exists for this signature
  5. Open a DRAFT PR labeled `silencer`. Never merges, never pushes to main.

No ANTHROPIC_API_KEY or --dry-run -> writes silencer-report.md only.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import llm  # noqa: E402

sys.path.insert(0, str(Path(__file__).parents[1] / "analysis"))
from analyze import normalize  # noqa: E402

NOISE_RX = re.compile(r"(?i)\b(warn(ing)?|deprecat\w*|userwarning|futurewarning)\b")
FILE_LINE_RX = re.compile(r"(?P<file>(?:src|tests)/[\w/.\-]+\.py):(?P<line>\d+): (?P<cat>\w+Warning)")
TS_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}T[\d:.]+Z\s?")
ALLOWED_PREFIXES = ("src/", "tests/")
MAX_DIFF_LINES = 40


def sh(*cmd, check=True, **kw) -> str:
    return subprocess.run(cmd, check=check, capture_output=True, text=True, **kw).stdout


def gh_json(path: str):
    return json.loads(sh("gh", "api", path))


def fetch_logs(repo: str, runs: int) -> list[str]:
    data = gh_json(f"repos/{repo}/actions/workflows/merge-gate.yml/runs?branch=main&status=success&per_page={runs}")
    logs = []
    for run in data["workflow_runs"]:
        raw = subprocess.run(["gh", "api", f"repos/{repo}/actions/runs/{run['id']}/logs"],
                             capture_output=True, check=True).stdout
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for name in z.namelist():
                # top-level <n>_<job>.txt = whole-job log; subfolders repeat it per step
                if name.count("/") == 0 and name.endswith(".txt"):
                    logs.append(z.read(name).decode(errors="replace"))
    return logs


def score_noise(logs: list[str]) -> list[dict]:
    seen_in = Counter()
    total = Counter()
    raw_example = {}
    for log in logs:
        here = set()
        for line in log.splitlines():
            line = TS_PREFIX.sub("", line).strip()
            if not NOISE_RX.search(line):
                continue
            key = normalize(line)
            total[key] += 1
            here.add(key)
            raw_example.setdefault(key, line)
        seen_in.update(here)
    out = []
    for key, n_jobs in seen_in.items():
        m = FILE_LINE_RX.search(raw_example[key])
        out.append({
            "signature": hashlib.sha1(key.encode()).hexdigest()[:10],
            "pattern": key,
            "example": raw_example[key],
            "job_share": round(n_jobs / max(1, len(logs)), 3),
            "occurrences": total[key],
            "file": m["file"] if m else None,
            "line": int(m["line"]) if m else None,
        })
    return sorted(out, key=lambda c: (-c["job_share"], -c["occurrences"]))


def count_in_local_run(pattern_example: str) -> tuple[bool, int]:
    """Run the suite locally; return (passed, occurrences of the warning text)."""
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-W", "default", "tests"],
                          capture_output=True, text=True)
    needle = re.sub(r"^.*?Warning: ", "", pattern_example).strip()[:80]
    return proc.returncode == 0, (proc.stdout + proc.stderr).count(needle)


def propose_patch(cand: dict) -> str:
    src = Path(cand["file"]).read_text().splitlines()
    lo = max(0, cand["line"] - 30)
    context = "\n".join(f"{i + 1:5d}  {s}" for i, s in enumerate(src[lo: cand["line"] + 30], start=lo))
    # include the module the warning names, so the model can see the replacement API
    extra = ""
    for mod in sorted(set(re.findall(r"\b([a-z_]+)\(\)", cand["example"]))):
        for f in Path("src").rglob("*.py"):
            if f"def {mod}(" in f.read_text():
                extra += f"\n--- {f} ---\n{f.read_text()}"
    system = ("You fix the root cause of a recurring CI warning with the smallest possible change. "
              "Do NOT suppress warnings (no filterwarnings, no warnings.simplefilter, no pytest -W). "
              "Return ONLY a unified diff (git format, a/ b/ prefixes) in a ```diff block.")
    user = (f"Warning seen in {cand['job_share'] * 100:.0f}% of green CI jobs:\n{cand['example']}\n\n"
            f"--- {cand['file']} (around line {cand['line']}) ---\n{context}\n{extra}")
    return llm.extract_diff(llm.complete(system, user, 1500))


def touched_files(diff: str) -> set[str]:
    return set(re.findall(r"^\+\+\+ b/(\S+)", diff, re.M))


def guard(diff: str) -> list[str]:
    problems = []
    files = touched_files(diff)
    if not files:
        problems.append("diff touches no files")
    if any(not f.startswith(ALLOWED_PREFIXES) for f in files):
        problems.append(f"touches disallowed paths: {sorted(files)}")
    changed = sum(1 for l in diff.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---")))
    if changed > MAX_DIFF_LINES:
        problems.append(f"diff too large ({changed} > {MAX_DIFF_LINES} lines)")
    if re.search(r"^\+.*(filterwarnings|simplefilter|-W\s*ignore)", diff, re.M):
        problems.append("diff suppresses warnings instead of fixing them")
    return problems


def open_pr(cand: dict, diff: str) -> str:
    branch = f"silencer/{cand['signature']}"
    sh("git", "checkout", "-b", branch)
    Path("silencer.patch").write_text(diff)
    sh("git", "apply", "silencer.patch")
    Path("silencer.patch").unlink()
    sh("git", "add", *touched_files(diff))
    sh("git", "-c", "user.name=silencer-bot", "-c", "user.email=silencer-bot@users.noreply.github.com",
       "commit", "-m", f"silencer: fix recurring warning ({cand['signature']})")
    sh("git", "push", "origin", branch)
    sh("gh", "label", "create", "silencer", "--color", "C5DEF5", "--force")
    body = (f"<!-- silencer-sig:{cand['signature']} -->\n"
            f"Recurring warning in **{cand['job_share'] * 100:.0f}%** of green Merge Gate jobs "
            f"({cand['occurrences']} occurrences):\n```\n{cand['example']}\n```\n"
            "Guardrails passed: applies cleanly · allowed paths only · small diff · no suppression · "
            "tests pass · warning count dropped locally.\n\n_Draft by Silencer. A human must review and merge._")
    return sh("gh", "pr", "create", "--draft", "--label", "silencer", "--base", "main", "--head", branch,
              "--title", f"silencer: {cand['pattern'][:60]}", "--body", body).strip()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo")
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--min-share", type=float, default=0.5)
    p.add_argument("--logs-dir", help="offline: read *.txt logs from here instead of the API")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()

    logs = ([f.read_text() for f in sorted(Path(a.logs_dir).glob("*.txt"))] if a.logs_dir
            else fetch_logs(a.repo, a.runs))
    cands = [c for c in score_noise(logs) if c["job_share"] >= a.min_share]
    report = ["# Silencer report", "", f"Scanned {len(logs)} green job logs.", "",
              "| share | count | pattern | file |", "|---|---|---|---|"]
    report += [f"| {c['job_share'] * 100:.0f}% | {c['occurrences']} | `{c['pattern'][:80]}` | {c['file'] or '—'} |"
               for c in cands[:10]]

    open_sigs = set()
    if not a.dry_run and not a.logs_dir:
        for pr in json.loads(sh("gh", "pr", "list", "--label", "silencer", "--state", "open", "--json", "body")):
            open_sigs.update(re.findall(r"silencer-sig:(\w+)", pr["body"]))

    actionable = [c for c in cands if c["file"] and c["file"].startswith(ALLOWED_PREFIXES)
                  and c["signature"] not in open_sigs]
    outcome = "No actionable candidate."
    if actionable and (a.dry_run or not llm.available()):
        outcome = f"Dry run: would propose a fix for `{actionable[0]['signature']}` in {actionable[0]['file']}."
    elif actionable:
        cand = actionable[0]  # one PR per run, max: reviewers' attention is the scarce resource
        try:
            diff = propose_patch(cand)
            problems = guard(diff)
            if not problems:
                chk = subprocess.run(["git", "apply", "--check", "-"], input=diff, text=True, capture_output=True)
                if chk.returncode:
                    problems.append("patch does not apply: " + chk.stderr.strip()[:200])
            if not problems:
                _, before = count_in_local_run(cand["example"])
                subprocess.run(["git", "apply", "-"], input=diff, text=True, check=True)
                passed, after = count_in_local_run(cand["example"])
                subprocess.run(["git", "apply", "-R", "-"], input=diff, text=True, check=True)
                if not passed:
                    problems.append("tests fail with patch")
                if after >= before:
                    problems.append(f"warning count did not drop ({before} -> {after})")
            outcome = ("Rejected LLM patch: " + "; ".join(problems)) if problems else f"Opened {open_pr(cand, diff)}"
        except Exception as e:
            outcome = f"Agent error ({type(e).__name__}: {e}); no PR opened."

    report += ["", f"**Outcome:** {outcome}"]
    Path("silencer-report.md").write_text("\n".join(report) + "\n")
    print("\n".join(report))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Turn CI history into decisions: what broke, who owns it, is it real.

Outputs report.json (machine) + report.md (human / Slack / step summary).

  clusters     failures grouped by normalized signature (one root cause, many tests)
  regressions  tests green on main, then red for >= N consecutive main runs;
               reports last-good / first-bad SHA (the bisect window);
               a flip on an unchanged SHA is a flake, not a regression
  flaky        tests that flip pass/fail on main without a sustained streak,
               or pass and fail on the same SHA
  health       main success rate, time-to-green, queue + duration p50/p90
  owners       routed via CODEOWNERS (last match wins, like GitHub)
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAIN_EVENTS = {"push", "schedule"}
FAIL = {"fail", "error"}

# Order matters: strip the most specific things first.
NORMALIZERS = [
    (re.compile(r"0x[0-9a-fA-F]+"), "0x?"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"), "<uuid>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?Z?"), "<ts>"),
    (re.compile(r"(/[\w.\-]+)+/"), "<path>/"),
    (re.compile(r"\b\d+(\.\d+)?(ms|s|MB|GB)?\b"), "N"),
    (re.compile(r"\s+"), " "),
]

INFRA_PATTERNS = re.compile(
    r"(?i)device timeout|hang|runner .*lost|no space left|oom|killed|connection reset|"
    r"pcie|eth link|chip \w+ not (found|responding)|docker pull|rate limit"
)


def normalize(msg: str) -> str:
    s = msg or ""
    for rx, rep in NORMALIZERS:
        s = rx.sub(rep, s)
    return s.strip()[:300]


def signature(rec: dict) -> tuple[str, str]:
    """Signature = normalized message + last 'file:line' frame of the traceback."""
    msg = rec.get("message") or ""
    frame = ""
    frames = re.findall(r"^([\w/.\-]+\.py):\d+", rec.get("text") or "", re.M)
    if frames:
        frame = frames[-1]
    lines = msg.splitlines() or (rec.get("text") or "").strip().splitlines()[-1:]
    norm = normalize(lines[0] if lines else "")
    key = f"{norm}|{frame}"
    return hashlib.sha1(key.encode()).hexdigest()[:10], norm


# ---------------------------------------------------------------- CODEOWNERS
def load_codeowners(path: Path) -> list[tuple[str, list[str]]]:
    rules = []
    if not path.exists():
        return rules
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            pat, *owners = line.split()
            rules.append((pat, owners))
    return rules


def _match(pattern: str, path: str) -> bool:
    anchored = pattern.startswith("/")
    pat = pattern.lstrip("/")
    if pat.endswith("/"):
        pat += "**"
    candidates = [path] if anchored or "/" in pat.rstrip("*") else [path, path.split("/")[-1]]
    for c in candidates:
        if fnmatch.fnmatch(c, pat) or fnmatch.fnmatch(c, pat.replace("/**", "/*")):
            return True
        if pat.endswith("/**") and c.startswith(pat[:-2]):
            return True
    return False


def owners_for(path: str | None, rules) -> list[str]:
    if not path:
        return []
    found: list[str] = []
    for pat, owners in rules:  # last match wins
        if _match(pat, path):
            found = owners
    return found


# ---------------------------------------------------------------- loading
def load(data_dir: Path, days: float, now: datetime):
    cutoff = now - timedelta(days=days)
    runs, jobs, tests = {}, [], []
    for f in sorted(data_dir.rglob("*.ndjson")):
        for line in f.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r["kind"] == "run":
                if _dt(r["created_at"]) >= cutoff:
                    runs[(r["run_id"], r.get("attempt", 1))] = r
            elif r["kind"] == "job":
                jobs.append(r)
            elif r["kind"] == "test":
                tests.append(r)
    keep = {rid for rid, _ in runs}
    return runs, [j for j in jobs if j["run_id"] in keep], [t for t in tests if t["run_id"] in keep]


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


# ---------------------------------------------------------------- analyses
def main_history(tests):
    """test_id -> chronologically ordered [(ts, sha, status, rec)] on main only."""
    hist = defaultdict(list)
    for t in tests:
        if t["branch"] == "main" and t["event"] in MAIN_EVENTS and t["status"] != "skip":
            hist[t["test_id"]].append((t["ts"], t["sha"], t["status"], t))
    for v in hist.values():
        v.sort(key=lambda x: (x[0], x[3].get("attempt", 1)))
    return hist


def find_regressions(hist, min_streak: int):
    out = []
    for tid, h in hist.items():
        streak = 0
        for _, _, st, _ in reversed(h):
            if st in FAIL:
                streak += 1
            else:
                break
        if streak >= min_streak and streak < len(h):
            first_bad = h[-streak]
            last_good = h[-streak - 1]
            if last_good[1] == first_bad[1]:
                # Same commit passed and failed: nothing to bisect. find_flaky reports it (same_sha_mixed).
                continue
            out.append({
                "test_id": tid,
                "streak": streak,
                "first_bad_sha": first_bad[1],
                "first_bad_at": first_bad[0],
                "last_good_sha": last_good[1],
                "file": first_bad[3].get("file"),
                "hw": first_bad[3].get("hw"),
                "signature": signature(first_bad[3])[0],
            })
    return sorted(out, key=lambda r: r["first_bad_at"])


def find_flaky(hist, tests, regressed: set[str], min_flips: int):
    # same SHA saw both outcomes (re-runs / attempts) -> flaky by definition
    by_sha = defaultdict(set)
    for t in tests:
        if t["status"] != "skip":
            by_sha[(t["test_id"], t["sha"])].add("fail" if t["status"] in FAIL else "pass")
    same_sha = defaultdict(int)
    for (tid, _), outcomes in by_sha.items():
        if len(outcomes) == 2:
            same_sha[tid] += 1

    out = []
    for tid, h in hist.items():
        if tid in regressed:
            continue
        sts = ["fail" if s in FAIL else "pass" for _, _, s, _ in h]
        flips = sum(a != b for a, b in zip(sts, sts[1:]))
        fails = sts.count("fail")
        if (flips >= min_flips and 0 < fails < len(sts)) or same_sha[tid]:
            # Is the flake the test's fault or the machine's? Decides quarantine vs. fix-the-runner.
            n_infra = sum(bool(INFRA_PATTERNS.search(r.get("message") or "")) for _, _, s, r in h if s in FAIL)
            cause = "infra" if fails and n_infra / fails >= 0.5 else "test"
            out.append({
                "cause": cause,
                "action": "fix runner / hardware pool" if cause == "infra" else "quarantine + assign owner",
                "test_id": tid,
                "runs": len(sts),
                "fail_rate": round(fails / len(sts), 3),
                "flips": flips,
                "same_sha_mixed": same_sha[tid],
                "flake_score": round(flips / max(1, len(sts) - 1), 3),
                "file": h[-1][3].get("file"),
                "hw": h[-1][3].get("hw"),
            })
    return sorted(out, key=lambda r: (-r["flake_score"], -r["fail_rate"]))


def cluster_failures(tests, rules):
    clusters = {}
    for t in tests:
        if t["status"] not in FAIL:
            continue
        sig, norm = signature(t)
        c = clusters.setdefault(sig, {
            "signature": sig, "pattern": norm, "count": 0, "runs": set(), "tests": set(),
            "hw": set(), "branches": set(), "owners": set(), "first_seen": t["ts"], "last_seen": t["ts"],
            "example": (t.get("text") or t.get("message") or "")[-600:],
        })
        c["count"] += 1
        c["runs"].add(t["run_id"])
        c["tests"].add(t["test_id"])
        c["hw"].add(t.get("hw"))
        c["branches"].add(t["branch"])
        c["owners"].update(owners_for(t.get("file"), rules))
        c["first_seen"] = min(c["first_seen"], t["ts"])
        c["last_seen"] = max(c["last_seen"], t["ts"])
    out = []
    for c in clusters.values():
        cat = "infra" if INFRA_PATTERNS.search(c["pattern"] + " " + c["example"]) else "product"
        out.append({
            **{k: v for k, v in c.items() if not isinstance(v, set)},
            "category": cat,
            "runs": len(c["runs"]),
            "tests": sorted(c["tests"]),
            "hw": sorted(h for h in c["hw"] if h),
            "on_main": "main" in c["branches"],
            "owners": sorted(c["owners"]) or (["@your-org/infra"] if cat == "infra" else []),
        })
    # rank: breadth of impact first, then volume, then recency
    return sorted(out, key=lambda c: (-c["runs"], -len(c["tests"]), -c["count"], c["last_seen"]))


def health(runs, jobs):
    main = sorted((r for r in runs.values() if r["branch"] == "main" and r["event"] in MAIN_EVENTS),
                  key=lambda r: r["created_at"])
    concluded = [r for r in main if r["conclusion"] in ("success", "failure")]
    ok = sum(r["conclusion"] == "success" for r in concluded)

    # time-to-green: from first red main run to next green one
    ttg, red_since = [], None
    for r in concluded:
        if r["conclusion"] == "failure" and red_since is None:
            red_since = _dt(r["created_at"])
        elif r["conclusion"] == "success" and red_since is not None:
            ttg.append((_dt(r["created_at"]) - red_since).total_seconds() / 3600)
            red_since = None

    test_jobs = [j for j in jobs if j["name"].startswith("test ")]
    by_hw = defaultdict(list)
    for j in test_jobs:
        by_hw[j["name"].split()[1].split("/")[0]].append(j["queue_s"])
    return {
        "main_runs": len(concluded),
        "main_success_rate": round(ok / len(concluded), 3) if concluded else None,
        "main_currently_red": red_since is not None,
        "red_since": red_since.isoformat() if red_since else None,
        "time_to_green_h_median": round(statistics.median(ttg), 2) if ttg else None,
        "time_to_green_h_max": round(max(ttg), 2) if ttg else None,
        "job_queue_s_p50": pct([j["queue_s"] for j in test_jobs], 0.5),
        "job_queue_s_p90": pct([j["queue_s"] for j in test_jobs], 0.9),
        "job_duration_s_p50": pct([j["duration_s"] for j in test_jobs], 0.5),
        "job_duration_s_p90": pct([j["duration_s"] for j in test_jobs], 0.9),
        "queue_s_p90_by_hw": {hw: pct(q, 0.9) for hw, q in sorted(by_hw.items())},
    }


# ---------------------------------------------------------------- report
def render_md(rep: dict, elevate: int) -> str:
    h = rep["health"]
    L = [f"# CI report — last {rep['window_days']}d (generated {rep['generated_at'][:16]}Z)", ""]
    state = "🔴 RED since " + h["red_since"][:16] if h["main_currently_red"] else "🟢 green"
    L += ["## Health", "",
          "| metric | value |", "|---|---|",
          f"| main status | {state} |",
          f"| main success rate | {_p(h['main_success_rate'])} over {h['main_runs']} runs |",
          f"| time to green (median / max) | {h['time_to_green_h_median']}h / {h['time_to_green_h_max']}h |",
          f"| queue p50 / p90 | {h['job_queue_s_p50']}s / {h['job_queue_s_p90']}s |",
          f"| job duration p50 / p90 | {h['job_duration_s_p50']}s / {h['job_duration_s_p90']}s |",
          f"| queue p90 by hw | {', '.join(f'{k}: {v}s' for k, v in h['queue_s_p90_by_hw'].items())} |",
          ""]
    L += ["## Regressions on main", ""]
    if rep["regressions"]:
        L += ["| test | hw | red for | bisect window | owners |", "|---|---|---|---|---|"]
        for r in rep["regressions"]:
            L.append(f"| `{r['test_id']}` | {r['hw']} | {r['streak']} runs | "
                     f"`{r['last_good_sha'][:8]}..{r['first_bad_sha'][:8]}` | {' '.join(r['owners']) or '—'} |")
    else:
        L.append("None. ✅")
    L += ["", f"## Top {elevate} failure clusters", ""]
    for c in rep["clusters"][:elevate]:
        L += [f"### `{c['signature']}` · {c['category']} · {c['runs']} runs · {len(c['tests'])} tests",
              f"- **Pattern:** `{c['pattern']}`",
              f"- **Hardware:** {', '.join(c['hw']) or '—'} · **on main:** {c['on_main']} · "
              f"**seen:** {c['first_seen'][:10]} → {c['last_seen'][:10]}",
              f"- **Owners:** {' '.join(c['owners']) or 'unowned ⚠️'}",
              f"- **Tests:** " + ", ".join(f"`{t}`" for t in c["tests"][:5]) + (" …" if len(c["tests"]) > 5 else ""),
              ""]
    L += ["## Flaky tests", ""]
    if rep["flaky"]:
        L += ["| test | fail rate | flips/runs | same-SHA mixed | cause → action | owners |",
              "|---|---|---|---|---|---|"]
        for f in rep["flaky"][:15]:
            L.append(f"| `{f['test_id']}` | {_p(f['fail_rate'])} | {f['flips']}/{f['runs']} | "
                     f"{f['same_sha_mixed']} | {f['cause']} → {f['action']} | {' '.join(f['owners']) or '—'} |")
    else:
        L.append("None detected.")
    return "\n".join(L) + "\n"


def _p(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def analyze(data_dir: Path, codeowners: Path, days: float, min_streak=2, min_flips=3, now=None):
    now = now or datetime.now(timezone.utc)
    rules = load_codeowners(codeowners)
    runs, jobs, tests = load(data_dir, days, now)
    hist = main_history(tests)
    regs = find_regressions(hist, min_streak)
    for r in regs:
        r["owners"] = owners_for(r["file"], rules)
    flaky = find_flaky(hist, tests, {r["test_id"] for r in regs}, min_flips)
    for f in flaky:
        f["owners"] = owners_for(f["file"], rules)
    return {
        "generated_at": now.isoformat(),
        "window_days": days,
        "counts": {"runs": len(runs), "jobs": len(jobs), "test_results": len(tests)},
        "health": health(runs, jobs),
        "regressions": regs,
        "flaky": flaky,
        "clusters": cluster_failures(tests, rules),
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="ci-data/data/runs")
    p.add_argument("--codeowners", default=".github/CODEOWNERS")
    p.add_argument("--days", type=float, default=14)
    p.add_argument("--elevate", type=int, default=5, help="top N clusters to surface")
    p.add_argument("--min-streak", type=int, default=2)
    p.add_argument("--min-flips", type=int, default=3)
    p.add_argument("--now", help="ISO timestamp (for reproducible demos)")
    p.add_argument("--out", default="report")
    a = p.parse_args()
    now = _dt(a.now) if a.now else None
    rep = analyze(Path(a.data), Path(a.codeowners), a.days, a.min_streak, a.min_flips, now)
    rep["elevate"] = a.elevate
    Path(f"{a.out}.json").write_text(json.dumps(rep, indent=2))
    Path(f"{a.out}.md").write_text(render_md(rep, a.elevate))
    print(f"{a.out}.json/.md: {len(rep['regressions'])} regressions, {len(rep['flaky'])} flaky, "
          f"{len(rep['clusters'])} clusters, main success {_p(rep['health']['main_success_rate'])}")


if __name__ == "__main__":
    main()

import hashlib
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

import analyze

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import seed_history  # noqa: E402

NOW = datetime(2026, 11, 27, 20, 0, tzinfo=timezone.utc)


def _seeded(tmp_path):
    recs = seed_history.gen(random.Random(7))
    import json
    (tmp_path / "all.ndjson").write_text("".join(json.dumps(r) + "\n" for r in recs))
    return analyze.analyze(tmp_path, ROOT / ".github/CODEOWNERS", 14, now=NOW)


def test_normalize_collapses_volatile_tokens():
    a = analyze.normalize("PCC 0.9813 < 0.99 at 0x7f3a2b at /tmp/x/y/file.py 2026-11-27T10:00:00Z")
    b = analyze.normalize("PCC 0.9702 < 0.99 at 0xdeadbeef at /home/a/file.py 2025-01-01T00:00:00Z")
    assert a == b


def test_codeowners_last_match_wins():
    rules = analyze.load_codeowners(ROOT / ".github/CODEOWNERS")
    assert analyze.owners_for("tests/ops/test_ops.py", rules) == ["@your-org/ops-team"]
    assert analyze.owners_for("src/ttdemo/core.py", rules) == ["@your-org/core-team"]
    assert analyze.owners_for("README.md", rules) == ["@your-org/maintainers"]
    assert analyze.owners_for(".github/workflows/x.yml", rules) == ["@your-org/infra"]


def test_planted_regression_found_with_exact_bisect_window(tmp_path):
    rep = _seeded(tmp_path)
    [reg] = rep["regressions"]
    assert reg["test_id"].endswith("test_matmul_pcc")
    assert reg["last_good_sha"] == hashlib.sha1(b"35").hexdigest()
    assert reg["first_bad_sha"] == hashlib.sha1(b"36").hexdigest()
    assert reg["owners"] == ["@your-org/ops-team"]


def test_planted_flake_found_and_regression_not_called_flaky(tmp_path):
    rep = _seeded(tmp_path)
    flaky = {f["test_id"]: f for f in rep["flaky"]}
    eth = next(v for k, v in flaky.items() if "n300" in k and "eth_link" in k)
    assert eth["same_sha_mixed"] >= 1 and eth["cause"] == "infra"
    assert not any("matmul_pcc" in k for k in flaky)


def test_clusters_collapse_and_categorize(tmp_path):
    rep = _seeded(tmp_path)
    by_pat = {c["pattern"]: c for c in rep["clusters"]}
    hang = next(c for p, c in by_pat.items() if "Device timeout" in p)
    assert hang["category"] == "infra" and len(hang["tests"]) == 4 and hang["hw"] == ["llmbox"]
    pr_only = next(c for p, c in by_pat.items() if p.startswith("AssertionError: assert"))
    assert pr_only["on_main"] is False


def test_health_reports_red_main_and_scarce_hardware(tmp_path):
    h = _seeded(tmp_path)["health"]
    assert h["main_currently_red"] is True
    assert h["queue_s_p90_by_hw"]["llmbox"] > 10 * h["queue_s_p90_by_hw"]["cpu"]

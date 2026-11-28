import json
from pathlib import Path

import pytest

import silencer
import test_command

ROOT = Path(__file__).parents[2]
FIX = Path(__file__).parent / "fixtures"
ALLOW = json.loads((ROOT / ".github/settings/test-command-allowlist.json").read_text())
TESTS = json.loads((ROOT / ".github/settings/tests.json").read_text())["tests"]


# ------------------------------------------------------------------ /test
@pytest.mark.parametrize("body,suites,hw,full", [
    ("/test", "", "", "false"),
    ("/test all", "", "", "true"),
    ("/test unit-ops hw-sanity hw=n150", "hw-sanity,unit-ops", "n150", "false"),
    ("/test unit-ops\nplease and thanks", "unit-ops", "", "false"),
])
def test_command_parsing(body, suites, hw, full):
    r = test_command.resolve(test_command.parse(body), ALLOW, [], TESTS)
    assert (r["suites"], r["hw"], r["full"]) == (suites, hw, full)


def test_empty_selection_is_refused_not_dispatched():
    # Regression: "/test unit-ops hw=n150" dispatched a run with zero tests that went green.
    r = test_command.resolve(test_command.parse("/test unit-ops hw=n150,gpu9"), ALLOW, [], TESTS)
    assert r["dispatch"] == "false"
    assert "not dispatched" in r["summary"] and "`unit-ops` runs on cpu" in r["summary"]
    assert "gpu9" in r["summary"]


def test_valid_selection_shows_plan():
    r = test_command.resolve(test_command.parse("/test hw-sanity hw=n150"), ALLOW, [], TESTS)
    assert r["dispatch"] == "true" and "`hw-sanity[n150,py312]`" in r["summary"]


def test_command_rejects_non_allowlisted_and_injection():
    r = test_command.resolve(test_command.parse("/test deploy-prod hw=gpu9 $(curl)"), ALLOW, [], TESTS)
    assert r["suites"] == "" and r["hw"] == ""
    assert "deploy-prod" in r["summary"] and "gpu9" in r["summary"] and "$(curl)" in r["summary"]


def test_llm_output_is_intersected_with_allowlist(monkeypatch):
    monkeypatch.setattr(test_command.llm, "available", lambda: True)
    monkeypatch.setattr(test_command, "llm_pick", lambda *a: (["unit-ops", "rm-rf-everything"], "ops.py changed"))
    r = test_command.resolve(test_command.parse("/test auto"), ALLOW, ["src/ttdemo/ops.py"], TESTS)
    assert r["suites"] == "unit-ops"
    assert "rm-rf-everything" in r["summary"] and "ops.py changed" in r["summary"]


def test_llm_failure_degrades_gracefully(monkeypatch):
    monkeypatch.setattr(test_command.llm, "available", lambda: True)
    monkeypatch.setattr(test_command, "llm_pick", lambda *a: (_ for _ in ()).throw(TimeoutError()))
    r = test_command.resolve(test_command.parse("/test auto"), ALLOW, [], TESTS)
    assert r["suites"] == "" and "falling back" in r["summary"]


# ------------------------------------------------------------------ silencer
def test_noise_scoring_finds_file_and_line():
    logs = [(FIX / "green_job.log").read_text()] * 3
    [top, *_] = silencer.score_noise(logs)
    assert top["job_share"] == 1.0 and top["file"] == "src/ttdemo/ops.py" and top["line"] == 6


def test_guard_accepts_real_fix():
    assert silencer.guard((FIX / "silencer_fix.diff").read_text()) == []


@pytest.mark.parametrize("diff,problem", [
    ("--- a/.github/workflows/x.yml\n+++ b/.github/workflows/x.yml\n@@ -1 +1 @@\n-a\n+b\n", "disallowed"),
    ("--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1,2 @@\n a\n+warnings.filterwarnings('ignore')\n", "suppresses"),
    ("--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1,50 @@\n" + "+x = 1\n" * 50, "too large"),
    ("no diff here", "no files"),
])
def test_guard_rejects(diff, problem):
    assert any(problem in p for p in silencer.guard(diff))

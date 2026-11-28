# tt-ci-demo: hardware-aware CI with a program-intelligence layer

A small, working version of the CI architecture Tenstorrent runs across `tt-metal` and `tt-mlir`:
change-gated merge gate → test matrix kept as data → duration-balanced batches on hardware-labeled runners →
per-run ETL → failure clustering, flake and regression detection, owner routing → guardrailed agents.

Real TT hardware is replaced by **logical runner labels** (`n150`, `n300`, `llmbox`, `p150`) mapped to
GitHub-hosted runners in `runners.json`. Changing one line points a label at a self-hosted pool.

```
 PR / merge queue / push / nightly / "/test"
        │
        ▼
 ┌─ Merge Gate ───────────────────────────────────────────────────────────┐
 │ find-changes ─► prepare (tests.json × runners.json × durations) ─► run │
 │   paths-filter     expand · gate · LPT bin-pack                 matrix │
 │                                                    JUnit + durations ──┼──► gate (1 required check)
 └────────────────────────────────────────────────────────────────────────┘
        │ workflow_run: completed
        ▼
 Produce CI Data ── collect.py (REST + JUnit → NDJSON) ── publish.sh ──► ci-data branch
                                                                             │ every 3h
                                                                             ▼
 Aggregate CI Data ── analyze.py ─► report.md (step summary) · Slack digest · regression issues
 Silencer (2×/day) ── green-run logs ─► noise ranking ─► LLM patch ─► guardrails ─► DRAFT PR
 Test Command ────── /test comment ─► authz ─► parse/LLM ─► ∩ allowlist ─► dispatch Merge Gate
```

## Quick start (no GitHub needed)

```bash
pip install -e . pytest
make test            # 30 tests: matrix, analysis ground truth, agent guardrails
make demo            # 14 days of synthetic history → report.md + Slack digest
make matrix          # batched matrix for a PR touching ops/
make silencer-demo   # Silencer ranking against a captured green log
```

`make demo` plants known problems and the analyzer has to find them. The tests assert that it does:

| Planted | What the report shows |
|---|---|
| `test_matmul_pcc` goes red at commit #36 | Regression, bisect window **exactly** `sha(35)..sha(36)`, routed to `@ops-team` |
| n300 eth-link test fails ~20%, sometimes passes on rerun | Flaky, same-SHA mixed results, **cause: infra → fix the runner, don't quarantine** |
| llmbox "Device timeout on chip N" across every test in the job | **One** cluster (4 tests × 2 images), infra category, routed to `@hw-team` |
| PR-only test failures | Clustered but `on_main: false`, kept out of the Slack broadcast |
| Scarce llmbox capacity | Queue p90 by hardware: llmbox ≈ 60× cpu |

Sample outputs: [`docs/sample-report.md`](docs/sample-report.md) · [`docs/sample-slack-digest.txt`](docs/sample-slack-digest.txt) · [`docs/sample-silencer-report.md`](docs/sample-silencer-report.md)

## Deploy to a real repo

1. Push this repo to GitHub. Enable **merge queue** on `main`; the only required check is `gate`.
2. Settings → Actions → General → Workflow permissions: **read and write**, and allow Actions to create PRs (Silencer).
3. Optional secrets: `ANTHROPIC_API_KEY` (`/test auto`, Silencer patches) and `SLACK_WEBHOOK_URL`. Optional variable: `ANTHROPIC_MODEL`.
4. Optional repo variable `TT_DEMO_FLAKY=1` turns on the intentionally flaky hardware test on **main pushes and nightly only**, so the aggregator gets real flake history without blocking PRs (effectively a quarantine).
5. Fill `.github/settings/owners.json` with Slack IDs and replace `@your-org/*` in `CODEOWNERS`.
6. Real hardware: register self-hosted runners with labels, then in `runners.json` set e.g.
   `"n150": {"runs-on": ["self-hosted", "n150"], "sim": false}`. **Don't do this on a public repo**
   without ephemeral runners plus "require approval for fork PRs". `/test` already refuses fork PRs.

## Layout

| Path | Role | Tenstorrent analogue |
|---|---|---|
| `.github/settings/tests.json` | test matrix as data; arrays fan out; `if` = change flags | tt-mlir `.github/settings/tests.json` |
| `.github/settings/runners.json` | logical HW label → runner + container | tt-metal `sku-config.yaml` |
| `ci/prepare_matrix.py` | expand, dedupe, gate, **LPT bin-pack by recorded duration** (pays ~4 min setup once per batch, not per test) | tt-mlir `prepare-run` |
| `.github/workflows/merge-gate.yml` | PR / merge_group / push / nightly / dispatch; never cancels main; `fail-fast: false` | tt-metal `merge-gate.yaml` |
| `infra/data_collection/collect.py` | run + jobs + JUnit → NDJSON (queue time, duration, per-test status) | `infra/data_collection/cicd.py` |
| `.github/workflows/produce-data.yml` | `workflow_run` trigger → ETL → `ci-data` branch | `_produce-data.yaml` |
| `infra/analysis/analyze.py` | signature normalization, clustering, infra/product split, flakes, regressions + bisect window, CODEOWNERS routing, health KPIs | `aggregate-workflow-data`, `regression-analysis`, `grouping-ci-failures`, `codeowners-group-analysis` |
| `infra/analysis/notify.py`, `file_issues.py` | Slack digest with owner pings; idempotent regression issues | `select_owners_to_ping.py`, `owners.json` |
| `infra/agents/test_command.py` | `/test` grammar, LLM suite selection, allowlist intersection | `test-command.md` |
| `infra/agents/silencer.py` | log-noise ranking, LLM fix, mechanical guardrails, draft PR | `silencer.md` |

## Agent guardrails (the part worth talking about)

The model is treated as **untrusted input**. Every action is checked mechanically before it happens.

**`/test`**
- Command logic runs from the **base** branch, never from PR code.
- The commenter must have `admin/maintain/write`; fork PRs are refused.
- LLM suggestions are intersected with `test-command-allowlist.json`. Anything outside it is dropped *and reported*.
- If the LLM fails, it falls back to change gating rather than blocking the PR.
- One in-flight `/test` per PR.

**Silencer**
- Scans green main runs only, where noise is pure cost.
- At most one PR per run, deduped by signature.
- The patch must apply, touch only `src/` or `tests/`, stay within 40 changed lines, and contain no suppression (`filterwarnings`, `-W ignore`).
- Tests must pass with the patch, and the warning count must drop on a local re-run.
- Opens as a draft and **never merges**.

## Design choices and how they'd evolve

- **Storage:** NDJSON on a git branch means no infra and a diffable history. At TT scale it's the same records into BigQuery or ClickHouse behind Superset; only `publish.sh` changes.
- **Flake policy:** flakes are classified by cause because the action differs. Infra flakes go to whoever runs the hardware pool; test flakes get quarantined with an owner and an SLA.
- **Regression detection:** a streak on main with a last-good/first-bad window. Next steps: auto-dispatch a bisect across the window on idle runners, and attribute the culprit PR.
- **KPIs to manage against:** main success rate, time-to-green, queue p90 *by hardware* (the capacity-planning signal), share of failures that are infra, flake count trend, and the agents' precision (merged ÷ opened Silencer PRs).

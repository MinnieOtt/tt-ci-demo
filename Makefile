.PHONY: demo test lint matrix silencer-demo

demo:            ## seed 14 days of CI history and render the report
	python3 scripts/seed_history.py --out demo-data/runs
	python3 infra/analysis/analyze.py --data demo-data/runs --now 2026-11-27T20:00:00Z --out report
	python3 infra/analysis/notify.py --report report.json
	@echo "\n-> open report.md"

matrix:          ## show the batched matrix for a PR touching ops/
	python3 ci/prepare_matrix.py --changes '["ops"]' | python3 -m json.tool

silencer-demo:   ## run Silencer offline against a captured green log
	mkdir -p /tmp/silencer-logs && for i in 1 2 3; do cp tests/ci/fixtures/green_job.log /tmp/silencer-logs/$$i.txt; done
	python3 infra/agents/silencer.py --logs-dir /tmp/silencer-logs --dry-run

test:
	python3 -m pytest -q

lint:
	actionlint

import json

import pytest

from prepare_matrix import build_matrix, expand, lpt_pack, select

RUNNERS = {"labels": {"cpu": {"runs-on": "ubuntu-latest"}, "n150": {"runs-on": ["self-hosted", "n150"], "sim": False}},
           "images": {"py312": "python:3.12-slim", "py311": "python:3.11-slim"}}


def test_expand_fans_out_and_ids_are_unique():
    rows = expand([{"name": "s", "runs-on": ["cpu", "n150"], "image": ["py312", "py311"], "script": "x.sh"}])
    assert [r["id"] for r in rows] == ["s[cpu,py312]", "s[cpu,py311]", "s[n150,py312]", "s[n150,py311]"]


def test_duplicate_rows_rejected():
    t = {"name": "a", "runs-on": "cpu", "image": "py312", "script": "x.sh"}
    with pytest.raises(ValueError, match="duplicate"):
        expand([t, {**t, "name": "b"}])


def test_change_gating_and_overrides():
    rows = expand([
        {"name": "core", "runs-on": "cpu", "image": "py312", "script": "x.sh", "args": "a", "if": ["core"]},
        {"name": "ops", "runs-on": "cpu", "image": "py312", "script": "x.sh", "args": "b", "if": ["ops"]},
        {"name": "always", "runs-on": "cpu", "image": "py312", "script": "x.sh", "args": "c"},
    ])
    names = lambda rs: sorted(r["name"] for r in rs)  # noqa: E731
    assert names(select(rows, {"ops"}, False, None, None)) == ["always", "ops"]
    assert names(select(rows, set(), True, None, None)) == ["always", "core", "ops"]
    assert names(select(rows, set(), False, {"core"}, None)) == ["core"]  # named suite bypasses gating


def test_lpt_balances_batches():
    items = [("a", 300), ("b", 300), ("c", 200), ("d", 200), ("e", 100), ("f", 100)]
    loads = sorted(sum(d for _, d in b) for b in lpt_pack(items, 2))
    assert loads == [600, 600]


def test_build_matrix_batches_by_duration_and_maps_runner():
    rows = expand([{"name": f"t{i}", "runs-on": "n150", "image": "py312", "script": "x.sh", "args": str(i)}
                   for i in range(6)])
    durations = {f"t{i}[n150,py312]": 200 for i in range(6)}  # 1200s total
    m = build_matrix(rows, RUNNERS, durations, target_batch_s=600, setup_s=240)["include"]
    assert len(m) == 2 and all(j["runner"] == ["self-hosted", "n150"] for j in m)
    assert sorted(len(json.loads(j["tests"])) for j in m) == [3, 3]
    assert all(j["est_seconds"] == 840 for j in m)


def test_unknown_label_is_an_error():
    rows = expand([{"name": "x", "runs-on": "galaxy", "image": "py312", "script": "x.sh"}])
    with pytest.raises(ValueError, match="unknown hardware label"):
        build_matrix(rows, RUNNERS, {}, 600, 240)

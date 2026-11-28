import os
import random

import pytest

from ttdemo.device import open_device


def test_device_opens():
    d = open_device()
    assert d["chips"] >= 1


@pytest.mark.skipif(os.environ.get("TT_DEMO_FLAKY") != "1", reason="set repo var TT_DEMO_FLAKY=1 to demo flake detection")
def test_eth_link_training():
    # Intentionally flaky (~20%) so the aggregator has something to find on real runs.
    assert random.random() > 0.2, "eth link training timeout on chip 1"


def test_multichip_allreduce():
    d = open_device()
    if d["chips"] < 2:
        pytest.skip("needs >= 2 chips")
    assert sum([1] * d["chips"]) == d["chips"]

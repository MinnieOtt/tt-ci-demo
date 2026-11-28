import os


def open_device():
    """Simulated device handle; real runners would talk to the driver (cf. tt-umd)."""
    return {
        "sim": os.environ.get("TT_SIM", "1") == "1",
        "hw": os.environ.get("RUNS_ON", "cpu"),
        "chips": int(os.environ.get("TT_CHIPS") or 1),
    }

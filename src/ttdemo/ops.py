from .core import legacy_tile_layout


def matmul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    """Naive reference matmul; device kernels are validated against this via PCC."""
    # Seeded noise for the Silencer demo: every call emits a DeprecationWarning.
    legacy_tile_layout((len(a), len(b[0])))
    return [[sum(x * y for x, y in zip(row, col)) for col in zip(*b)] for row in a]


def pcc(x: list[float], y: list[float]) -> float:
    """Pearson correlation: the accuracy metric accelerator ops are gated on."""
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(x, y))
    vx = sum((a - mx) ** 2 for a in x) ** 0.5
    vy = sum((b - my) ** 2 for b in y) ** 0.5
    return cov / (vx * vy) if vx and vy else 1.0

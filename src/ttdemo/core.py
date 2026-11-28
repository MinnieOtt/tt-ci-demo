import warnings

TILE = 32


def tile_layout(rows: int, cols: int) -> tuple[int, int]:
    """Pad a shape up to whole 32x32 tiles."""
    return (-(-rows // TILE) * TILE, -(-cols // TILE) * TILE)


def legacy_tile_layout(shape):
    warnings.warn("legacy_tile_layout() is deprecated; use tile_layout(rows, cols)", DeprecationWarning, stacklevel=2)
    return tile_layout(*shape)

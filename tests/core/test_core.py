from ttdemo.core import tile_layout


def test_tile_layout_pads():
    assert tile_layout(1, 33) == (32, 64)


def test_tile_layout_exact():
    assert tile_layout(64, 32) == (64, 32)

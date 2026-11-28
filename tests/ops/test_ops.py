from ttdemo.ops import matmul, pcc


def test_matmul_identity():
    assert matmul([[1, 2], [3, 4]], [[1, 0], [0, 1]]) == [[1, 2], [3, 4]]


def test_matmul_pcc():
    out = [v for row in matmul([[1, 2], [3, 4]], [[5, 6], [7, 8]]) for v in row]
    assert pcc(out, [19, 22, 43, 50]) > 0.99

import math

from weiyu.metrics import curve


def test_curve_interpolates_and_clamps():
    pts = [(0, 0), (10, 100)]
    assert curve(5, pts) == 50
    assert curve(-3, pts) == 0
    assert curve(30, pts) == 100
    assert curve(math.nan, pts) == 0

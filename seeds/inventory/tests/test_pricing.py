import pytest

from inventory.pricing import order_total, unit_price


def test_unit_price_known():
    assert unit_price("widget") == 4.50


def test_unit_price_unknown():
    with pytest.raises(KeyError):
        unit_price("sprocket")


def test_order_total():
    assert order_total([("widget", 2), ("gizmo", 1)]) == 16.25

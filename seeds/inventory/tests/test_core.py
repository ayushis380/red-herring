from inventory.core import (
    available_units,
    is_low_stock,
    needs_reorder,
    reorder_quantity,
    restock,
)


def test_reorder_at_threshold():
    """Items sitting exactly at the reorder threshold are not being flagged for reorder."""
    assert needs_reorder(10, 10) is True
    assert needs_reorder(9, 10) is True
    assert needs_reorder(11, 10) is False


def test_available_never_negative():
    """Available units for over-reserved items look wrong (negative or off by some units)."""
    assert available_units(5, 8) == 0
    assert available_units(8, 5) == 3
    assert available_units(5, 5) == 0


def test_reorder_quantity_rounds_to_packs():
    """Suggested reorder quantities don't match what suppliers expect in whole packs."""
    assert reorder_quantity(3, 10, 4) == 8
    assert reorder_quantity(2, 10, 4) == 8
    assert reorder_quantity(10, 10, 4) == 0
    assert reorder_quantity(12, 10, 4) == 0


def test_low_stock_warning():
    """The low-stock warning fires at the wrong times compared with lead-time cover."""
    assert is_low_stock(9, 2, 5) is True
    assert is_low_stock(10, 2, 5) is False
    assert is_low_stock(11, 2, 5) is False


def test_restock_respects_capacity():
    """After deliveries, stock levels exceed or fall short of warehouse capacity limits."""
    assert restock(90, 20, 100) == 100
    assert restock(50, 20, 100) == 70
    assert restock(80, 20, 100) == 100

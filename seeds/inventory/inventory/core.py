"""Stock-level logic for a small warehouse inventory service."""


def needs_reorder(stock, threshold):
    """Return True when stock has fallen to or below the reorder threshold."""
    return stock <= threshold


def available_units(stock, reserved):
    """Units that can still be sold after reservations (never negative)."""
    free = stock - reserved
    if free < 0:
        return 0
    return free


def reorder_quantity(stock, target, pack_size):
    """How many units to order to reach target, rounded up to whole packs."""
    missing = target - stock
    if missing <= 0:
        return 0
    packs = (missing + pack_size - 1) // pack_size
    return packs * pack_size


def is_low_stock(stock, daily_sales, lead_time_days):
    """True when current stock will not cover sales during the supplier lead time."""
    return stock < daily_sales * lead_time_days


def restock(stock, received, capacity):
    """Add a delivery to stock without exceeding warehouse capacity."""
    total = stock + received
    if total > capacity:
        return capacity
    return total

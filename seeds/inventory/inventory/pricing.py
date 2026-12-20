"""Price lookup for catalogue items."""

PRICE_TABLE = {
    "widget": 4.50,
    "gadget": 12.00,
    "gizmo": 7.25,
    "doohickey": 3.10,
}


def unit_price(sku):
    """Look up the list price of a SKU."""
    if sku not in PRICE_TABLE:
        raise KeyError(f"unknown sku: {sku}")
    return PRICE_TABLE[sku]


def order_total(lines):
    """Total price for a list of (sku, quantity) order lines."""
    return round(sum(unit_price(sku) * qty for sku, qty in lines), 2)

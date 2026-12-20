"""Helpers for paging through product listings."""


def page_count(total_items, page_size):
    """Number of pages needed to show all items (0 items -> 0 pages)."""
    if total_items == 0:
        return 0
    return (total_items + page_size - 1) // page_size


def get_page(items, page, page_size):
    """Return the items on a 1-indexed page."""
    start = (page - 1) * page_size
    end = start + page_size
    return items[start:end]


def has_next_page(page, total_items, page_size):
    """True when there is a page after the given 1-indexed page."""
    return page < page_count(total_items, page_size)

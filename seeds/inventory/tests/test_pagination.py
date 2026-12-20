from inventory.pagination import get_page, has_next_page, page_count


def test_page_count():
    """The product listing shows the wrong number of pages."""
    assert page_count(0, 10) == 0
    assert page_count(10, 10) == 1
    assert page_count(11, 10) == 2
    assert page_count(25, 10) == 3


def test_get_page_contents():
    """Product listing pages show the wrong items, or skip or repeat some items."""
    items = list(range(1, 26))
    assert get_page(items, 1, 10) == list(range(1, 11))
    assert get_page(items, 2, 10) == list(range(11, 21))
    assert get_page(items, 3, 10) == list(range(21, 26))


def test_has_next_page():
    """The 'next page' button appears on the last page or is missing before it."""
    assert has_next_page(1, 25, 10) is True
    assert has_next_page(2, 25, 10) is True
    assert has_next_page(3, 25, 10) is False
    assert has_next_page(1, 10, 10) is False

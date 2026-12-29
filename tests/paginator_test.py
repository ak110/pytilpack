import pytest

import pytilpack.paginator


def test_paginator_basic() -> None:
    paginator = pytilpack.paginator.Paginator(page=1, per_page=3, items=[1, 2, 3], total=10)
    assert paginator.page == 1
    assert paginator.per_page == 3
    assert paginator.total_items == 10
    assert paginator.pages == 4
    assert paginator.has_prev is False
    assert paginator.has_next is True
    assert paginator.next_num == 2
    with pytest.raises(RuntimeError):
        paginator.next()
    second = pytilpack.paginator.Paginator(page=2, per_page=3, items=[4, 5, 6], total=10)
    assert second.prev_num == 1
    with pytest.raises(RuntimeError):
        second.prev()


def test_paginator_invalid_page() -> None:
    with pytest.raises(ValueError, match="page"):
        pytilpack.paginator.Paginator(page=0, per_page=3, items=[], total=0)

    with pytest.raises(ValueError, match="page"):
        pytilpack.paginator.Paginator(page=-1, per_page=3, items=[], total=0)


def test_paginator_invalid_per_page() -> None:
    with pytest.raises(ValueError, match="per_page"):
        pytilpack.paginator.Paginator(page=1, per_page=0, items=[], total=0)

    with pytest.raises(ValueError, match="per_page"):
        pytilpack.paginator.Paginator(page=1, per_page=-1, items=[], total=0)


def test_paginator_invalid_total() -> None:
    with pytest.raises(ValueError, match="total"):
        pytilpack.paginator.Paginator(page=1, per_page=3, items=[], total=-1)


def test_paginator_no_page_messages() -> None:
    paginator = pytilpack.paginator.Paginator[int](page=1, per_page=10, items=[], total=0)
    with pytest.raises(ValueError, match="Check has_next before calling next\\(\\)"):
        paginator.next()
    with pytest.raises(ValueError, match="Check has_prev before calling prev\\(\\)"):
        paginator.prev()


@pytest.mark.parametrize(
    "page,pages,widths,expected",
    [
        pytest.param(10, 20, (2, 2, 4, 2), [1, 2, None, 8, 9, 10, 11, 12, 13, 14, None, 19, 20], id="間が空く"),
        pytest.param(5, 11, (2, 2, 4, 2), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11], id="隣り合う"),
        pytest.param(6, 13, (2, 2, 4, 2), [1, 2, None, 4, 5, 6, 7, 8, 9, 10, None, 12, 13], id="1ページだけ空く"),
        pytest.param(1, 3, (2, 2, 4, 2), [1, 2, 3], id="重なる"),
        pytest.param(9, 10, (1, 1, 1, 5), [1, None, 6, 7, 8, 9, 10], id="末尾の範囲が現在地の範囲より前から始まる"),
        pytest.param(3, 6, (6, 1, 1, 1), [1, 2, 3, 4, 5, 6], id="先頭の範囲が現在地と末尾の範囲を含む"),
        pytest.param(5, 9, (0, 1, 1, 0), [None, 4, 5, 6], id="両端を表示しない"),
        pytest.param(20, 6, (1, 2, 2, 1), [1, None, 6], id="現在地が総ページ数を超える"),
        pytest.param(1, 10**15, (2, 2, 4, 2), [1, 2, 3, 4, 5, None, 10**15 - 1, 10**15], id="1000兆ページ"),
    ],
)
def test_paginator_iter_pages(page: int, pages: int, widths: tuple[int, int, int, int], expected: list[int | None]) -> None:
    paginator = pytilpack.paginator.Paginator[int](page=page, per_page=1, items=[], total=pages)
    assert paginator.iter_pages(*widths) == expected

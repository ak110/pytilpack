__lazy_modules__ = ["typing"]

import typing


class Paginator[T]:
    def __init__(self, page: int, per_page: int, items: list[T], total: int):
        if page < 1:
            raise ValueError(f"pageは1以上でなければなりません: page={page}")
        if per_page < 1:
            raise ValueError(f"per_pageは1以上でなければなりません: per_page={per_page}")
        if total < 0:
            raise ValueError(f"totalは0以上でなければなりません: total={total}")
        self.page = page
        self.per_page = per_page
        self.items = items
        self.total_items = total
        self._load_page: typing.Callable[[int], typing.Self] | None = None
        self._aload_page: typing.Callable[[int], typing.Awaitable[typing.Self]] | None = None

    @property
    def pages(self) -> int:
        if self.total_items <= 0:
            return 1
        return (self.total_items + self.per_page - 1) // self.per_page

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    @property
    def prev_num(self) -> int:
        return self.page - 1

    @property
    def next_num(self) -> int:
        return self.page + 1

    def next(self) -> typing.Self:
        if not self.has_next:
            raise ValueError("No next page. Check has_next before calling next().")
        return self._move(self.next_num)

    def prev(self) -> typing.Self:
        if not self.has_prev:
            raise ValueError("No previous page. Check has_prev before calling prev().")
        return self._move(self.prev_num)

    def _move(self, page: int) -> typing.Self:
        if self._load_page is None:
            if self._aload_page is not None:
                raise RuntimeError("非同期のページ移動にはawait page.anext()またはawait page.aprev()を使う")
            raise RuntimeError("移動先の行を取得できません。next_numまたはprev_numでページ番号を参照する")
        return self._load_page(page)

    async def anext(self) -> typing.Self:
        if not self.has_next:
            raise ValueError("No next page. Check has_next before calling anext().")
        return await self._amove(self.next_num)

    async def aprev(self) -> typing.Self:
        if not self.has_prev:
            raise ValueError("No previous page. Check has_prev before calling aprev().")
        return await self._amove(self.prev_num)

    async def _amove(self, page: int) -> typing.Self:
        if self._aload_page is None:
            raise RuntimeError("非同期のページ移動には非同期版のpaginate()またはapaginate()を使う")
        return await self._aload_page(page)

    def iter_pages(
        self,
        left_edge: int = 2,
        left_current: int = 2,
        right_current: int = 4,
        right_edge: int = 2,
    ) -> list[int | None]:
        pages = self.pages
        ranges = [
            (1, left_edge),
            (self.page - left_current, self.page + right_current),
            (pages - right_edge + 1, pages),
        ]
        last = 0
        result: list[int | None] = []
        for start, end in sorted(ranges):
            for num in range(max(start, last + 1), min(end, pages) + 1):
                if last + 1 != num:
                    result.append(None)
                result.append(num)
                last = num
        return result

import asyncio
from collections.abc import Callable

import pytest

from async_lru import alru_cache


async def test_cache_invalidate(check_lru: Callable[..., None]) -> None:
    @alru_cache()
    async def coro(val: int) -> int:
        return val

    inputs = [1, 2, 3]

    coro.cache_invalidate(1)
    coro.cache_invalidate(2)
    coro.cache_invalidate(3)

    coros = [coro(v) for v in inputs]

    ret = await asyncio.gather(*coros)

    assert ret == inputs
    check_lru(coro, hits=0, misses=3, cache=3, tasks=0)

    coro.cache_invalidate(1)
    check_lru(coro, hits=0, misses=3, cache=2, tasks=0)
    coro.cache_invalidate(2)
    check_lru(coro, hits=0, misses=3, cache=1, tasks=0)
    coro.cache_invalidate(3)
    check_lru(coro, hits=0, misses=3, cache=0, tasks=0)

    inputs = [1, 2, 3]
    coros = [coro(v) for v in inputs]

    ret = await asyncio.gather(*coros)

    assert ret == inputs
    check_lru(coro, hits=0, misses=6, cache=3, tasks=0)


async def test_cache_invalidate_multiple_args(check_lru: Callable[..., None]) -> None:
    @alru_cache()
    async def coro(*args: int) -> int:
        return len(args)

    for i, size in enumerate(range(10)):
        args = tuple(range(size))
        ret = await coro(*args)
        assert ret == size
        check_lru(coro, hits=0, misses=i + 1, cache=1, tasks=0)
        coro.cache_invalidate(*args)
        check_lru(coro, hits=0, misses=i + 1, cache=0, tasks=0)

    for size in range(10):
        args = tuple(range(size))
        ret = await coro(*args)
        assert ret == size
    check_lru(coro, hits=0, misses=20, cache=10, tasks=0)


async def test_cache_invalidate_multiple_args_different_order(
    check_lru: Callable[..., None]
) -> None:
    @alru_cache()
    async def coro(*args: int) -> int:
        return len(args)

    for i, size in enumerate(range(2, 10)):
        args = tuple(range(size))
        rev_args = tuple(reversed(args))
        ret = await coro(*args)
        assert ret == size
        check_lru(coro, hits=0, misses=2 * i + 1, cache=i + 1, tasks=0)
        ret = await coro(*rev_args)
        # The reversed args should be a miss
        check_lru(coro, hits=0, misses=2 * i + 2, cache=i + 2, tasks=0)
        coro.cache_invalidate(*rev_args)
        # The reversed args should be invalidated
        check_lru(coro, hits=0, misses=2 * i + 2, cache=i + 1, tasks=0)

    for i, size in enumerate(range(2, 10)):
        args = tuple(range(size))
        ret = await coro(*args)
        assert ret == size
        check_lru(coro, hits=i + 1, misses=16, cache=8, tasks=0)


async def test_cache_invalidate_cancelled_stale_call_keeps_new_entry() -> None:
    calls = 0

    @alru_cache()
    async def coro(val: int) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.sleep(10)
        return calls

    stale = asyncio.create_task(coro(1))
    await asyncio.sleep(0)

    coro.cache_invalidate(1)
    assert await coro(1) == 2

    stale.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stale
    await asyncio.sleep(0)

    assert coro.cache_contains(1)
    assert await coro(1) == 2
    assert calls == 2


async def test_cache_invalidate_failed_stale_call_keeps_new_entry() -> None:
    calls = 0
    event = asyncio.Event()

    @alru_cache()
    async def coro(val: int) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            await event.wait()
            raise ZeroDivisionError
        return calls

    stale = asyncio.create_task(coro(1))
    await asyncio.sleep(0)

    coro.cache_invalidate(1)
    assert await coro(1) == 2

    event.set()
    with pytest.raises(ZeroDivisionError):
        await stale
    await asyncio.sleep(0)

    assert coro.cache_contains(1)
    assert await coro(1) == 2
    assert calls == 2


async def test_cache_invalidate_stale_call_does_not_set_ttl_on_new_entry() -> None:
    calls = 0
    event = asyncio.Event()

    @alru_cache(ttl=10)
    async def coro(val: int) -> int:
        nonlocal calls
        calls += 1
        call = calls
        if call == 1:
            await event.wait()
        return call

    stale = asyncio.create_task(coro(1))
    await asyncio.sleep(0)

    coro.cache_invalidate(1)
    assert await coro(1) == 2
    await asyncio.sleep(0)
    cache_item = coro._LRUCacheWrapper__cache[1]  # type: ignore[attr-defined]
    later_call = cache_item.later_call
    assert later_call is not None

    event.set()
    assert await stale == 1
    await asyncio.sleep(0)

    assert cache_item.later_call is later_call
    coro.cache_invalidate(1)
    assert later_call.cancelled()

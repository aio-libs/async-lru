import asyncio
from collections.abc import Callable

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


async def test_invalidation_allows_replacement_while_old_call_finishes() -> None:
    started = [asyncio.Event(), asyncio.Event()]
    finish = [asyncio.Event(), asyncio.Event()]
    calls = 0

    @alru_cache(maxsize=1)
    async def coro(val: int) -> int:
        nonlocal calls
        index = calls
        calls += 1
        started[index].set()
        await finish[index].wait()
        return index

    old = asyncio.create_task(coro(1))
    await started[0].wait()
    assert coro.cache_invalidate(1)

    replacement = asyncio.create_task(coro(1))
    await started[1].wait()
    finish[1].set()
    assert await replacement == 1
    finish[0].set()
    assert await old == 0

    assert await coro(1) == 1
    assert calls == 2


async def test_cache_invalidate_evicted_inflight_key() -> None:
    calls: list[int] = []
    finish = asyncio.Event()

    @alru_cache(maxsize=1)
    async def coro(val: int) -> int:
        calls.append(val)
        await finish.wait()
        return val

    first = asyncio.create_task(coro(1))
    await asyncio.sleep(0)
    second = asyncio.create_task(coro(2))
    await asyncio.sleep(0)  # evicts key 1 while its computation is in flight
    assert not coro.cache_contains(1)

    assert coro.cache_invalidate(1)
    assert not coro.cache_invalidate(1)

    replacement = asyncio.create_task(coro(1))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert calls == [1, 2, 1]

    finish.set()
    assert list(await asyncio.gather(first, second, replacement)) == [1, 2, 1]

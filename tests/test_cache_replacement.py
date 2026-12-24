import asyncio
from unittest import mock

import pytest

from async_lru import alru_cache


@pytest.mark.parametrize("removal", ("invalidate", "clear", "evict_invalidate"))
@pytest.mark.parametrize("outcome", ("result", "error", "cancel", "cancel_waiter"))
async def test_old_task_does_not_modify_replacement(removal: str, outcome: str) -> None:
    started = [asyncio.Event(), asyncio.Event()]
    release = [asyncio.Event(), asyncio.Event()]
    calls = 0

    @alru_cache(maxsize=1, ttl=60)
    async def cached(key: str) -> int:
        nonlocal calls
        if key == "other":
            return -1
        index = calls
        calls += 1
        started[index].set()
        await release[index].wait()
        if index == 0:
            if outcome == "error":
                raise RuntimeError("old task failed")
            if outcome == "cancel":
                raise asyncio.CancelledError
        return index

    old = asyncio.create_task(cached("key"))
    replacement = None
    try:
        await started[0].wait()
        if removal == "invalidate":
            assert cached.cache_invalidate("key")
        elif removal == "clear":
            cached.cache_clear()
        else:
            # Eviction alone keeps the running call shared, so invalidate it too.
            assert await cached("other") == -1
            assert cached.cache_invalidate("key")

        replacement = asyncio.create_task(cached("key"))
        await started[1].wait()
        loop = asyncio.get_running_loop()
        with mock.patch.object(loop, "call_later", wraps=loop.call_later) as call_later:
            if outcome == "cancel_waiter":
                old.cancel()
            else:
                release[0].set()
            if outcome == "error":
                with pytest.raises(RuntimeError, match="old task failed"):
                    await old
            elif outcome in ("cancel", "cancel_waiter"):
                with pytest.raises(asyncio.CancelledError):
                    await old
            else:
                assert await old == 0

            # A detached task must neither evict nor start the replacement's TTL.
            assert cached.cache_contains("key")
            assert not replacement.done()
            call_later.assert_not_called()

            release[1].set()
            assert await replacement == 1
            assert call_later.call_count == 1
            assert await cached("key") == 1
            assert calls == 2
    finally:
        for event in release:
            event.set()
        tasks = [old] if replacement is None else [old, replacement]
        await asyncio.gather(*tasks, return_exceptions=True)
        await cached.cache_close()
        cached.cache_clear()


@pytest.mark.parametrize("outcome", ("finish", "cancel_waiter"))
async def test_old_call_does_not_unshare_evicted_replacement(outcome: str) -> None:
    started = [asyncio.Event(), asyncio.Event()]
    release = [asyncio.Event(), asyncio.Event()]
    calls = 0

    @alru_cache(maxsize=1)
    async def cached(key: str) -> int:
        nonlocal calls
        if key == "other":
            return -1
        index = calls
        calls += 1
        started[index].set()
        await release[index].wait()
        return index

    old = asyncio.create_task(cached("key"))
    replacement = joiner = None
    try:
        async with asyncio.timeout(5):
            await started[0].wait()
            assert cached.cache_invalidate("key")
            replacement = asyncio.create_task(cached("key"))
            await started[1].wait()

            # Evicting the replacement leaves it running and joinable only
            # through the evicted entry, which the old call must not remove.
            assert await cached("other") == -1
            assert not cached.cache_contains("key")

            if outcome == "cancel_waiter":
                old.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await old
            else:
                release[0].set()
                assert await old == 0
            # Let the old task's done-callback run.
            await asyncio.sleep(0)
            await asyncio.sleep(0)

            joiner = asyncio.create_task(cached("key"))
            await asyncio.sleep(0)
            assert calls == 2
            assert cached.cache_info().hits == 1

            release[1].set()
            assert list(await asyncio.gather(replacement, joiner)) == [1, 1]
            assert calls == 2
    finally:
        for event in release:
            event.set()
        tasks = [old, replacement, joiner]
        await asyncio.gather(*[t for t in tasks if t], return_exceptions=True)
        await cached.cache_close()

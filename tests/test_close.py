import asyncio
import gc
import sys
import weakref
from collections.abc import Callable

import pytest

from async_lru import AlruCacheLoopResetWarning, alru_cache


async def test_cache_close(check_lru: Callable[..., None]) -> None:
    @alru_cache()
    async def coro(val: int) -> int:
        await asyncio.sleep(0.2)

        return val

    assert not coro.cache_parameters()["closed"]

    inputs = [1, 2, 3, 4, 5]

    coros = [coro(v) for v in inputs]

    gather = asyncio.gather(*coros)

    await asyncio.sleep(0.1)

    check_lru(coro, hits=0, misses=5, cache=5, tasks=5)

    close = coro.cache_close()

    check_lru(coro, hits=0, misses=5, cache=5, tasks=5)

    await close

    check_lru(coro, hits=0, misses=5, cache=0, tasks=0)
    assert coro.cache_parameters()["closed"]

    with pytest.raises(asyncio.CancelledError):
        await gather

    check_lru(coro, hits=0, misses=5, cache=0, tasks=0)
    assert coro.cache_parameters()["closed"]

    # double call is no-op
    await coro.cache_close()


async def test_cache_close_wait_bound_method(check_lru: Callable[..., None]) -> None:
    class Foo:
        @alru_cache()
        async def coro(self, val: int) -> int:
            await asyncio.sleep(0.02)
            return val

    foo = Foo()
    inputs = [1, 2, 3]

    coros = [foo.coro(v) for v in inputs]
    gather = asyncio.gather(*coros)

    # Yield to loop to start tasks
    await asyncio.sleep(0)

    # wait=True should allow tasks to finish (no cancellation)
    await foo.coro.cache_close(wait=True)

    results = await gather
    assert results == inputs

    check_lru(foo.coro, hits=0, misses=3, cache=3, tasks=0)
    assert foo.coro.cache_parameters()["closed"]


@pytest.mark.parametrize("removal", ("evict", "invalidate", "clear", "uncached"))
@pytest.mark.parametrize("wait", (False, True))
async def test_cache_close_detached_task(removal: str, wait: bool) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()

    @alru_cache(maxsize=0 if removal == "uncached" else 1)
    async def coro(key: str) -> str:
        if key == "other":
            return key
        started.set()
        try:
            await release.wait()
            return key
        finally:
            finished.set()

    caller = asyncio.create_task(coro("key"))
    close = None
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        if removal == "evict":
            assert await coro("other") == "other"
        elif removal == "invalidate":
            assert coro.cache_invalidate("key")
        elif removal == "clear":
            coro.cache_clear()

        assert not coro.cache_contains("key")
        close = asyncio.create_task(coro.cache_close(wait=wait))
        if wait:
            await asyncio.sleep(0)
            assert not close.done()
            assert not finished.is_set()
            release.set()
            assert await asyncio.wait_for(caller, timeout=5) == "key"
        else:
            await asyncio.wait_for(close, timeout=5)
            assert finished.is_set()
            with pytest.raises(asyncio.CancelledError):
                await caller

        await asyncio.wait_for(close, timeout=5)
        assert coro.cache_parameters()["tasks"] == 0
        assert not coro._LRUCacheWrapper__pending_tasks  # type: ignore[attr-defined]
        assert coro.cache_parameters()["closed"]
        await coro.cache_close(wait=wait)
    finally:
        release.set()
        await asyncio.gather(caller, return_exceptions=True)
        if close is not None:  # pragma: no branch
            await close
        await coro.cache_close()


@pytest.mark.parametrize("cancel_source", ("caller", "close"))
@pytest.mark.parametrize("wait", (False, True))
async def test_cache_close_during_cancelled_task_cleanup(
    cancel_source: str, wait: bool
) -> None:
    started = asyncio.Event()
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()
    cleanup_finished = asyncio.Event()
    cleanup_interrupted = asyncio.Event()

    @alru_cache()
    async def coro() -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleanup_started.set()
            try:
                await release_cleanup.wait()
            except asyncio.CancelledError:  # pragma: no cover
                cleanup_interrupted.set()
                raise
            cleanup_finished.set()

    caller = asyncio.create_task(coro())
    closes: list[asyncio.Task[None]] = []
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        if cancel_source == "caller":
            caller.cancel()
            with pytest.raises(asyncio.CancelledError):
                await caller
        else:
            closes.append(asyncio.create_task(coro.cache_close()))

        await asyncio.wait_for(cleanup_started.wait(), timeout=5)
        closes.append(asyncio.create_task(coro.cache_close(wait=wait)))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not cleanup_interrupted.is_set()
        assert not cleanup_finished.is_set()
        assert all(not close.done() for close in closes)

        release_cleanup.set()
        await asyncio.wait_for(asyncio.gather(*closes), timeout=5)
        assert cleanup_finished.is_set()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert coro.cache_parameters()["tasks"] == 0
    finally:
        release_cleanup.set()
        await asyncio.gather(caller, *closes, return_exceptions=True)
        await coro.cache_close()


@pytest.mark.parametrize("cancel_source", ("caller", "close"))
@pytest.mark.parametrize("wait", (False, True))
async def test_cache_close_after_task_uncancel(cancel_source: str, wait: bool) -> None:
    started = asyncio.Event()
    resumed = asyncio.Event()
    release = asyncio.Event()
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()
    cleanup_finished = asyncio.Event()

    @alru_cache()
    async def coro() -> None:
        task = asyncio.current_task()
        assert task is not None
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            assert task.uncancel() == 0
            resumed.set()
            try:
                await release.wait()
            finally:
                cleanup_started.set()
                await release_cleanup.wait()
                cleanup_finished.set()

    caller = asyncio.create_task(coro())
    closes: list[asyncio.Task[None]] = []
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        if cancel_source == "caller":
            caller.cancel()
            with pytest.raises(asyncio.CancelledError):
                await caller
        else:
            closes.append(asyncio.create_task(coro.cache_close()))

        await asyncio.wait_for(resumed.wait(), timeout=5)
        closes.append(asyncio.create_task(coro.cache_close(wait=wait)))
        if wait:
            await asyncio.sleep(0)
            assert not cleanup_started.is_set()
            assert all(not close.done() for close in closes)
            release.set()
        await asyncio.wait_for(cleanup_started.wait(), timeout=5)

        # A fresh cancellation must not allow later closes to interrupt cleanup.
        closes.append(asyncio.create_task(coro.cache_close(wait=wait)))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not cleanup_finished.is_set()
        assert all(not close.done() for close in closes)
        release_cleanup.set()
        await asyncio.wait_for(asyncio.gather(*closes), timeout=5)
        assert cleanup_finished.is_set()
        if cancel_source == "caller" or not wait:
            with pytest.raises(asyncio.CancelledError):
                await caller
        else:
            await caller
        assert coro.cache_parameters()["tasks"] == 0
    finally:
        release.set()
        release_cleanup.set()
        await asyncio.gather(caller, *closes, return_exceptions=True)
        await coro.cache_close()


@pytest.mark.skipif(
    sys.implementation.name == "pypy",
    reason="PyPy's garbage collector does not free the result right away",
)
async def test_completed_uncached_call_releases_result() -> None:
    class Result:
        pass

    @alru_cache(maxsize=0)
    async def coro() -> Result:
        return Result()

    result_ref = weakref.ref(await coro())
    await asyncio.sleep(0)
    gc.collect()
    assert coro.cache_parameters()["tasks"] == 0
    assert result_ref() is None
    assert not coro._LRUCacheWrapper__pending_tasks  # type: ignore[attr-defined]
    await coro.cache_close()


def test_cache_close_after_loop_reset_with_pending_task() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    @alru_cache()
    async def coro(key: str) -> str:
        if key == "old":
            started.set()
            await release.wait()
        return key

    old_loop = asyncio.new_event_loop()
    new_loop = asyncio.new_event_loop()
    caller = old_loop.create_task(coro("old"))
    try:
        old_loop.run_until_complete(asyncio.wait_for(started.wait(), timeout=5))
        assert coro.cache_parameters()["tasks"] == 1

        with pytest.warns(AlruCacheLoopResetWarning):
            assert new_loop.run_until_complete(coro("new")) == "new"

        assert coro.cache_parameters()["tasks"] == 0
        new_loop.run_until_complete(coro.cache_close(wait=True))
        assert not caller.done()
    finally:
        release.set()
        old_loop.run_until_complete(caller)
        old_loop.close()
        new_loop.close()


@pytest.mark.parametrize("wait", (False, True))
def test_cache_close_is_first_operation_on_new_loop(wait: bool) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    @alru_cache()
    async def coro() -> int:
        started.set()
        await release.wait()
        return 42

    old_loop = asyncio.new_event_loop()
    new_loop = asyncio.new_event_loop()
    caller = old_loop.create_task(coro())
    try:
        old_loop.run_until_complete(asyncio.wait_for(started.wait(), timeout=5))
        assert coro.cache_parameters()["tasks"] == 1

        with pytest.warns(AlruCacheLoopResetWarning):
            new_loop.run_until_complete(coro.cache_close(wait=wait))

        assert coro.cache_parameters()["closed"]
        assert coro.cache_parameters()["tasks"] == 0
        assert not coro.cache_contains()
        assert not caller.done()
    finally:
        release.set()
        old_loop.run_until_complete(asyncio.wait({caller}, timeout=5))
        old_loop.close()
        new_loop.close()

    assert caller.result() == 42


@pytest.mark.parametrize("wait", (False, True))
async def test_cache_close_from_pending_call(wait: bool) -> None:
    @alru_cache()
    async def coro() -> int:
        # Invalidation removes the entry but leaves this task pending.
        assert coro.cache_invalidate()
        with pytest.raises(RuntimeError, match="cannot close"):
            await coro.cache_close(wait=wait)
        return 42

    assert await coro() == 42
    assert not coro.cache_parameters()["closed"]
    await coro.cache_close(wait=wait)
    assert coro.cache_parameters()["closed"]


@pytest.mark.parametrize("wait", (False, True))
async def test_cache_close_from_eager_call(wait: bool) -> None:
    if sys.version_info < (3, 12):
        pytest.skip("Eager tasks require Python 3.12+")

    @alru_cache()
    async def coro() -> int:
        with pytest.raises(RuntimeError, match="cannot close"):
            await coro.cache_close(wait=wait)
        return 42

    loop = asyncio.get_running_loop()
    previous = loop.get_task_factory()
    loop.set_task_factory(asyncio.eager_task_factory)
    try:
        assert await coro() == 42
        assert not coro.cache_parameters()["closed"]
    finally:
        loop.set_task_factory(previous)
        await coro.cache_close(wait=wait)

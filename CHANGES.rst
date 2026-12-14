=======
CHANGES
=======

.. towncrier release notes start


2.5.0 (2026-12-07)
==================

- Dropped support for Python 3.10 and added support for Python 3.15.
- Fixed a call that was invalidated, cleared or evicted while still running removing
  the cache entry that replaced it, or starting that entry's TTL early.
- Fixed ``cache_close()`` not cancelling or awaiting calls that were removed from the
  cache while still running. ``cache_parameters()["tasks"]`` now counts these calls too.
- ``cache_close()`` and cancelling the last waiter now cancel a running call at most
  once, so cleanup in its ``finally`` block is not interrupted. A call that catches
  ``CancelledError`` and keeps running without ``Task.uncancel()`` is no longer
  cancelled again by a later ``cache_close()``.
- Fixed ``asyncio.iscoroutinefunction()`` returning ``False`` on Python 3.11 for a
  function that wraps a cached function or method with ``functools.wraps()``.
- Updated the README to describe the auto-reset on event loop change, which replaced
  the ``RuntimeError`` in 2.3.0.


2.4.0 (2026-10-11)
==================

- Added a ``key`` parameter for custom cache key computation.
- Fixed a ``NameError`` when decorating a function whose annotations refer to names
  defined later, on Python 3.14.
- On Python 3.14, cached functions expose ``__annotate__`` instead of
  ``__annotations__``, as ``functools.lru_cache`` wrappers do; read their annotations
  with ``annotationlib.get_annotations()``.


2.3.0 (2026-03-18)
==================

- Added ``cache_contains()`` for read-only key lookup.
- Changed cross-loop cache access to auto-reset and rebind to the current event loop.
- Added ``AlruCacheLoopResetWarning`` when an auto-reset happens due to event loop change.
- Forwarded ``cache_close(wait=...)`` for bound methods.


2.2.0 (2026-02-20)
==================

- Added a ``jitter`` parameter to randomise TTL.
- Raise ``RuntimeError`` when cache is used by different loop.


2.1.0 (2026-01-17)
==================

- Fixed cancelling of task when all tasks waiting on it have been cancelled.
- Fixed DeprecationWarning from asyncio.iscoroutinefunction.

2.0.5 (2025-03-16)
==================

- Fixed a memory leak on exceptions and minor performance improvement.

2.0.4 (2023-07-27)
==================

- Fixed an error when there are pending tasks while calling ``.cache_clear()``.

2.0.3 (2023-07-07)
==================

- Fixed a ``KeyError`` that could occur when using ``ttl`` with ``maxsize``.
- Dropped ``typing-extensions`` dependency in Python 3.11+.

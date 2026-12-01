"""Running many provider requests at once: each distinct request once, under a concurrency cap.

Two equal requests started together would each reserve budget and each submit before the cache
could answer the second (#14), so a fan-out sends each distinct request once and hands every
caller of it the same result. A semaphore per provider keeps the calls in flight within the
account's `max_concurrent` (models.yaml, ADR 0021).
"""

import asyncio
from collections.abc import Awaitable, Callable, Hashable, Mapping, Sequence

from brstudio.config.models import ModelRegistry, Provider
from brstudio.errors import BrStudioError


class ProviderSemaphores:
    """One semaphore per provider, sized by the registry, for the fan-outs of one stage attempt."""

    def __init__(self, registry: ModelRegistry) -> None:
        self._registry = registry
        self._semaphores: dict[Provider, asyncio.Semaphore] = {}

    def for_model(self, model_key: str) -> asyncio.Semaphore:
        """The semaphore of the provider behind `model_key`."""
        provider = self._registry.get(model_key).provider
        semaphore = self._semaphores.get(provider)
        if semaphore is None:
            semaphore = asyncio.Semaphore(self._registry.max_concurrent(provider))
            self._semaphores[provider] = semaphore
        return semaphore


async def fan_out[R: Hashable, T](
    requests: Sequence[R], call: Callable[[R], Awaitable[T]], limit: asyncio.Semaphore
) -> Mapping[R, T]:
    """Each distinct request's result, by request. At most `limit`'s value run at once.

    Equal requests are sent once. If any call fails, the others are cancelled. When every
    failure is a typed error (a BrStudioError, such as a budget pause), the first is raised
    alone, so the CLI can report it; otherwise the TaskGroup's ExceptionGroup is raised whole.
    """

    async def one(request: R) -> T:
        async with limit:
            return await call(request)

    try:
        async with asyncio.TaskGroup() as group:
            unique = dict.fromkeys(requests)
            tasks = {request: group.create_task(one(request)) for request in unique}
    except ExceptionGroup as failed:
        typed, rest = failed.split(BrStudioError)
        if typed is None or rest is not None:  # a bug is never hidden behind a typed error
            raise
        raise _first(typed) from failed
    return {request: task.result() for request, task in tasks.items()}


def _first(group: BaseExceptionGroup[BrStudioError]) -> BrStudioError:
    """The first error in `group`, looking inside nested groups."""
    first = group.exceptions[0]
    return _first(first) if isinstance(first, BaseExceptionGroup) else first

"""Running many provider requests at once: each distinct request once, under a concurrency cap.

Two equal requests started together would each reserve budget and each submit before the cache
could answer the second (#14), so a fan-out sends each distinct request once and hands every
caller of it the same result. A semaphore per provider keeps the calls in flight within the
account's `max_concurrent` (models.yaml, ADR 0021).
"""

import asyncio
from collections.abc import Awaitable, Callable, Hashable, Mapping, Sequence

from brstudio.config.models import ModelRegistry, Provider


class ProviderLimits:
    """One semaphore per provider, sized by the registry, shared by every fan-out of a run."""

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

    Equal requests are sent once. If any call fails, the others are cancelled and the error
    is raised (an ExceptionGroup, as from a TaskGroup).
    """

    async def one(request: R) -> T:
        async with limit:
            return await call(request)

    async with asyncio.TaskGroup() as group:
        tasks = {request: group.create_task(one(request)) for request in dict.fromkeys(requests)}
    return {request: task.result() for request, task in tasks.items()}

"""A fake clock: `sleep` returns at once and moves time forward, so tests never wait."""

from datetime import UTC, datetime, timedelta


class FakeClock:
    """Records every sleep. `monotonic()` and `now()` advance by exactly the time slept."""

    def __init__(self, start: datetime = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)) -> None:
        self._start = start
        self._elapsed = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self._elapsed

    def now(self) -> datetime:
        return self._start + timedelta(seconds=self._elapsed)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self._elapsed += seconds

"""Privacy-safe timing and operation counters for Letterboxd imports."""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Lock
from time import perf_counter


@dataclass
class ImportPerformance:
    """Accumulate stage durations without recording any movie-history values."""

    durations: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    _started_at: float = field(default_factory=perf_counter, repr=False)
    _lock: Lock = field(default_factory=Lock, repr=False)

    @contextmanager
    def stage(self, name: str):
        started_at = perf_counter()
        try:
            yield
        finally:
            with self._lock:
                self.durations[name] += perf_counter() - started_at

    def increment(self, name: str, amount: int = 1):
        with self._lock:
            self.counts[name] += int(amount)

    def set_count(self, name: str, value: int):
        with self._lock:
            self.counts[name] = int(value)

    def finish(self):
        with self._lock:
            self.durations["total_import"] = perf_counter() - self._started_at

    def log_fields(self):
        """Return bounded, non-identifying values suitable for structured logs."""
        return {
            "durations_ms": {
                name: round(seconds * 1000, 2)
                for name, seconds in sorted(self.durations.items())
            },
            "counts": dict(sorted(self.counts.items())),
        }

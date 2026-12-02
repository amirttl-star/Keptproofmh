"""Clocks. The demo uses a simulated clock so a 30-second window costs no real time."""

from __future__ import annotations

import time


class RealClock:
    kind = "real"

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)

    def sleep_until(self, t: float) -> None:
        self.sleep(t - self.now())


class SimulatedClock:
    kind = "simulated"

    def __init__(self, start: float = 1_800_000_000.0):
        self._t = float(start)

    def now(self) -> float:
        return self._t

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self._t += seconds

    def sleep_until(self, t: float) -> None:
        if t > self._t:
            self._t = t

    def advance(self, seconds: float) -> None:
        """Used by simulated products to model their own response time."""
        self.sleep(seconds)


def make_clock(kind: str):
    return SimulatedClock() if kind == "simulated" else RealClock()

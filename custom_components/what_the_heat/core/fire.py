"""A fireplace with a water jacket: whether it burns, and what each room learns about it.

The fire heats the room it stands in directly, and the house through the buffer. While it
burns, a room that feels it needs less heat, and what the room does then says nothing about
the sun or the weather, so their learning pauses.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class FireConfig:
    """How a burning fire is recognised."""

    # The water jacket warming by this much within the window means a fire has been lit,
    # usually some minutes before its pump starts.
    rise_k: float = 2.0
    rise_window_s: float = 15 * 60.0
    # Below this the jacket is only warming up from the buffer or the room.
    min_temperature: float = 30.0
    # A room stays warm for a while after a fire, so learning of the sun and the weather
    # stays paused this long after it.
    pause_after_s: float = 2 * 3600.0


class FireDetector:
    """Burning while the fireplace pump runs, or while the jacket is warming quickly."""

    def __init__(self, config: FireConfig | None = None, last_burning_s: float | None = None) -> None:
        self._config = config or FireConfig()
        self._last_burning_s = last_burning_s
        self._samples: deque[tuple[float, float]] = deque()
        self._burning: bool | None = None
        self._jacket: float | None = None
        self._pump: bool | None = None

    @property
    def burning(self) -> bool | None:
        """Return whether the fire burns, or None while nothing about it is known."""
        return self._burning

    @property
    def jacket(self) -> float | None:
        """Return the latest temperature of the water jacket."""
        return self._jacket

    @property
    def pump(self) -> bool | None:
        """Return whether the fireplace pump runs, or None while that is unknown."""
        return self._pump

    def recent(self, now_s: float) -> bool:
        """Return whether the fire burns now or burnt a short while ago."""
        if self._burning:
            return True
        last = self._last_burning_s
        return last is not None and now_s - last < self._config.pause_after_s

    def update(self, now_s: float, jacket: float | None, pump_on: bool | None) -> bool | None:
        """Add the latest readings and return whether the fire burns."""
        config = self._config
        self._jacket = jacket
        self._pump = pump_on
        rising = False
        if jacket is not None:
            self._samples.append((now_s, jacket))
            while self._samples and now_s - self._samples[0][0] > config.rise_window_s:
                self._samples.popleft()
            lowest = min(value for _, value in self._samples)
            rising = jacket >= config.min_temperature and jacket - lowest >= config.rise_k
        if jacket is None and pump_on is None:
            self._burning = None
        else:
            self._burning = bool(pump_on) or rising
        if self._burning:
            self._last_burning_s = now_s
        return self._burning

    def snapshot(self) -> dict[str, float | None]:
        """Return the state worth keeping across a restart."""
        return {"last_burning_s": self._last_burning_s}


@dataclass(frozen=True)
class FireLearningConfig:
    """How a room learns what a fire does to it."""

    # Change of the weight per hour and per kelvin the room is above its target while the
    # fire burns, in the controller's percent.
    rate: float = 10.0
    max_weight: float = 60.0


class FireCorrection:
    """How much less heat a room needs while the fire burns.

    The weight is subtracted from the controller output while the fire burns. It learns
    from the room itself: a room above its target during a fire asks for less heat the next
    time, and one below it for more. It is never negative, so a fire never opens a valve,
    and a room the fire does not reach learns nothing.
    """

    def __init__(self, config: FireLearningConfig | None = None, weight: float = 0.0) -> None:
        self._config = config or FireLearningConfig()
        self._weight = weight

    @property
    def weight(self) -> float:
        """Return the learned weight, in the controller's percent."""
        return self._weight

    def feedforward(self, burning: bool | None) -> float:
        """Return the change of the controller output while the fire burns. It is never positive."""
        return -self._weight if burning else 0.0

    def learn(self, error: float, dt_s: float, burning: bool | None) -> None:
        """Move the weight by the room's error, the target minus the room temperature."""
        if not burning or dt_s <= 0:
            return
        config = self._config
        change = -config.rate * error * dt_s / 3600.0
        self._weight = min(config.max_weight, max(0.0, self._weight + change))

    def reset(self) -> None:
        """Forget the weight."""
        self._weight = 0.0

    def snapshot(self) -> dict[str, float]:
        """Return the state worth keeping across a restart."""
        return {"weight": self._weight}

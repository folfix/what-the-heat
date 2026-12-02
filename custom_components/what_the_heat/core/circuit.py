"""One floor circuit: a mixing valve that sets the water temperature for all rooms on it.

The circuit looks for the lowest water temperature at which its neediest room still keeps
up, so that the loops stay open for long at low water. The rooms on it get the water the
circuit measures, which scales their open time.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

from .runner import Mode
from .smoothing import ExponentialFilter

NOT_FOLLOWING = "not_following"
_TOLERANCE = 0.05


@dataclass(frozen=True)
class RoomDemand:
    """What one room on the circuit asks for."""

    name: str
    duty: float  # percent of the time the room wants its valve open
    error: float  # the target minus the room temperature, in kelvin


@dataclass(frozen=True)
class CircuitConfig:
    """Limits and pace of a circuit."""

    min_setpoint: float = 25.0
    max_setpoint: float = 38.0
    step: float = 1.0
    # Warmer water once a room has been fully open and below its target for this long.
    raise_duty: float = 95.0
    raise_error: float = 0.2
    raise_after_s: float = 3600.0
    # Cooler water once no room has needed this much opening for this long.
    lower_duty: float = 70.0
    lower_after_s: float = 3 * 3600.0
    # The rooms get the measured water, smoothed over defrost cycles of the heat pump.
    water_smoothing_s: float = 15 * 60.0
    # Without a measurement for this long, the rooms get the valve's setpoint instead.
    stale_s: float = 30 * 60.0
    # Water this much below the valve's setpoint for this long means the source cannot
    # deliver it. Raising the setpoint then changes nothing, so it waits.
    below_margin: float = 1.0
    below_after_s: float = 30 * 60.0
    # A setpoint the valve does not take is sent again after this long, and reported after
    # this many attempts.
    retry_s: float = 10 * 60.0
    alert_after: int = 3
    # Longer gaps between steps count only this much towards the timers.
    max_step_s: float = 5 * 60.0


class CircuitStatus(Enum):
    """How the circuit's water compares with its setpoint."""

    NORMAL = "normal"
    BELOW_SETPOINT = "below_setpoint"
    NO_READINGS = "no_readings"


@dataclass(frozen=True)
class CircuitStep:
    """Result of one step."""

    mode: Mode
    status: CircuitStatus
    setpoint: float | None  # what the circuit asks of the mixing valve
    actual: float | None  # what the mixing valve is set to
    water: float | None  # the water temperature the rooms on the circuit get
    below: bool
    highest_duty: float | None
    neediest: str | None
    command: float | None  # a setpoint to write to the mixing valve now
    problems: frozenset[str]
    writes: int

    @property
    def need(self) -> float | None:
        """Return the setpoint the heat source has to make possible."""
        return self.setpoint if self.mode is not Mode.HANDBACK else self.actual


class CircuitRunner:
    """Decides the mixing valve setpoint of one circuit, from the rooms on it.

    In observe mode the setpoint is worked out but never written. In hand back mode the
    valve keeps whatever it is set to. On switching to active mode, the setpoint starts
    from the valve's own.
    """

    def __init__(
        self,
        config: CircuitConfig | None = None,
        mode: Mode = Mode.ACTIVE,
        setpoint: float | None = None,
        writes: int = 0,
    ) -> None:
        self._config = config or CircuitConfig()
        self._mode = mode
        self._setpoint = setpoint
        self._writes = writes
        self._water = ExponentialFilter(self._config.water_smoothing_s)
        self._last_step_s: float | None = None
        self._last_supply_s: float | None = None
        self._raise_s = 0.0
        self._lower_s = 0.0
        self._below_s = 0.0
        self._commanded: float | None = None
        self._sent_s = 0.0
        self._failures = 0

    @property
    def mode(self) -> Mode:
        """Return the current mode."""
        return self._mode

    @property
    def config(self) -> CircuitConfig:
        """Return the circuit's settings."""
        return self._config

    def set_mode(self, mode: Mode) -> None:
        """Change who is in charge of the mixing valve."""
        if mode is self._mode:
            return
        self._mode = mode
        if mode is Mode.ACTIVE:
            self._setpoint = None
        self._raise_s = self._lower_s = 0.0
        self._commanded = None
        self._failures = 0

    def snapshot(self) -> dict:
        """Return the state worth keeping across a restart."""
        return {"mode": self._mode.value, "setpoint": self._setpoint, "writes": self._writes}

    def _limits(self, device_min: float | None, device_max: float | None) -> tuple[float, float]:
        config = self._config
        low = config.min_setpoint if device_min is None else max(config.min_setpoint, device_min)
        high = config.max_setpoint if device_max is None else min(config.max_setpoint, device_max)
        return low, max(low, high)

    def _clamp(self, value: float, low: float, high: float) -> float:
        step = self._config.step
        rounded = round(value / step) * step
        # Rounding must not leave the limits, so the limits are rounded inwards.
        return min(math.floor(high / step) * step, max(math.ceil(low / step) * step, rounded))

    def step(
        self,
        now_s: float,
        rooms: list[RoomDemand],
        supply: float | None,
        actual: float | None,
        device_min: float | None = None,
        device_max: float | None = None,
    ) -> CircuitStep:
        """Advance by one step.

        `rooms` are the rooms on the circuit that the controller is calculating for, `supply`
        the measured water going into the floor and `actual` the mixing valve's setpoint as
        it reports it, each None while unknown.
        """
        config = self._config
        dt_s = 0.0 if self._last_step_s is None else max(0.0, now_s - self._last_step_s)
        self._last_step_s = now_s
        step_s = min(dt_s, config.max_step_s)
        if supply is not None:
            self._water.update(supply, dt_s if self._last_supply_s is not None else 0.0)
            self._last_supply_s = now_s
        fresh = self._last_supply_s is not None and now_s - self._last_supply_s <= config.stale_s
        low, high = self._limits(device_min, device_max)

        if self._mode is Mode.HANDBACK:
            self._setpoint = actual
        elif self._setpoint is None and actual is not None:
            self._setpoint = self._clamp(actual, low, high)
        elif self._setpoint is not None:
            self._setpoint = self._clamp(self._setpoint, low, high)

        water = self._water.value if fresh else (actual if actual is not None else self._setpoint)
        reference = actual if actual is not None else self._setpoint
        if fresh and reference is not None and water is not None and water < reference - config.below_margin:
            self._below_s += step_s
        else:
            self._below_s = 0.0
        below = self._below_s >= config.below_after_s

        highest = max((room.duty for room in rooms), default=None)
        neediest = max(rooms, key=lambda room: room.duty).name if rooms else None
        if self._mode is not Mode.HANDBACK and self._setpoint is not None:
            self._adjust(rooms, highest, below, step_s, low, high)

        command = None
        if self._mode is Mode.ACTIVE and self._setpoint is not None and actual is not None:
            command = self._command(now_s, actual)
        status = CircuitStatus.NO_READINGS if not fresh else CircuitStatus.BELOW_SETPOINT if below else CircuitStatus.NORMAL
        problems = frozenset({NOT_FOLLOWING}) if self._failures >= config.alert_after else frozenset()
        return CircuitStep(
            self._mode, status, self._setpoint, actual, water, below, highest, neediest, command, problems, self._writes
        )

    def _adjust(
        self, rooms: list[RoomDemand], highest: float | None, below: bool, step_s: float, low: float, high: float
    ) -> None:
        config = self._config
        setpoint = self._setpoint
        assert setpoint is not None
        wants_more = any(room.duty >= config.raise_duty and room.error >= config.raise_error for room in rooms)
        wants_less = highest is not None and highest < config.lower_duty
        if wants_more and not below and setpoint + config.step <= high + _TOLERANCE:
            self._raise_s += step_s
            if self._raise_s >= config.raise_after_s:
                self._setpoint = setpoint + config.step
                self._raise_s = 0.0
        else:
            self._raise_s = 0.0
        if wants_less and setpoint - config.step >= low - _TOLERANCE:
            self._lower_s += step_s
            if self._lower_s >= config.lower_after_s:
                self._setpoint = setpoint - config.step
                self._lower_s = 0.0
        else:
            self._lower_s = 0.0

    def _command(self, now_s: float, actual: float) -> float | None:
        setpoint = self._setpoint
        assert setpoint is not None
        if abs(actual - setpoint) < _TOLERANCE:
            self._failures = 0
            self._commanded = setpoint
            return None
        if self._commanded == setpoint and now_s - self._sent_s < self._config.retry_s:
            return None
        if self._commanded == setpoint:
            self._failures += 1
        self._commanded = setpoint
        self._sent_s = now_s
        self._writes += 1
        return setpoint

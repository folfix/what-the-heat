"""One floor circuit: a mixing valve that sets the water temperature for all rooms on it.

The circuit looks for the lowest water temperature at which its neediest room still keeps
up, so that the loops stay open for long at low water. A room may be left out of that, such
as a bathroom whose shortfall should not decide the water of the whole floor. While the heat
pump is away heating hot water or defrosting, nothing is learned from the water or the rooms.
A supply sensor that reads too low, such as one strapped on a pipe, gets a correction: the
rooms and the heat source work with the corrected water, and the valve, which keeps working
with its own reading, gets its setpoint lowered by the same amount. The correction starts from
a configured value and is learned while the valve stands fully open and the heat pump runs
steadily, when the water reaching the valve is the water the heat pump makes.
The rooms on it get the water the
circuit measures, which scales their open time. While no room on it heats, the circuit is
switched off, so that its pump does not run against closed loops. A device of the circuit that
stays unavailable, such as a gateway that dropped off the network, is reported as a problem.
A circuit that is switched off may give no readings, since some controllers measure no water then.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

from .runner import Mode
from .smoothing import ExponentialFilter

NOT_FOLLOWING = "not_following"
READINGS_MISSING = "readings_missing"
_TOLERANCE = 0.05


@dataclass(frozen=True)
class RoomDemand:
    """What one room on the circuit asks for."""

    name: str
    duty: float  # percent of the time the room wants its valve open
    error: float  # the target minus the room temperature, in kelvin
    # False for a room, such as a bathroom, whose shortfall should not decide the water of
    # the whole floor: it still gets all the opening it asks for, but neither raises the
    # circuit's water nor holds it up.
    raises_water: bool = True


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
    # The circuit is switched off once no room on it has heated for this long, and on as soon
    # as one heats. Stopping the pump while the actuators still close does no harm.
    off_after_s: float = 0.0
    # After the circuit comes back on, its water needs this long to arrive, so the rooms keep
    # the water from before it went off.
    restart_s: float = 10 * 60.0
    # Added to the supply sensor's reading: the value learning starts from. A change of the
    # correction in force takes this many kelvin an hour, so that the rooms, which scale their
    # open time by the water, can follow.
    supply_offset: float = 0.0
    offset_rate: float = 0.25
    max_offset: float = 10.0
    # Learning the correction: once the valve has been this far open for this long, the water
    # reaching it is the heat pump's, and their difference is the sensor's error. The estimate
    # follows it with this time constant, counted only while it can learn.
    full_open: float = 99.0
    full_open_after_s: float = 10 * 60.0
    learn_time_s: float = 6 * 3600.0
    # A device of the circuit unavailable for this long is reported, so that a gateway that
    # dropped off does not go unnoticed. Short drops, such as a restart, are not.
    missing_after_s: float = 10 * 60.0


class CircuitStatus(Enum):
    """How the circuit's water compares with its setpoint."""

    NORMAL = "normal"
    BELOW_SETPOINT = "below_setpoint"
    NO_READINGS = "no_readings"
    SWITCHED_OFF = "switched_off"


@dataclass(frozen=True)
class CircuitStep:
    """Result of one step."""

    mode: Mode
    status: CircuitStatus
    setpoint: float | None  # what the circuit asks of the mixing valve, by the valve's own reading
    actual: float | None  # what the mixing valve is set to, by its own reading
    water: float | None  # the water temperature the rooms on the circuit get, corrected
    below: bool
    highest_duty: float | None
    neediest: str | None
    command: float | None  # a setpoint to write to the mixing valve now
    problems: frozenset[str]
    writes: int
    switch_command: bool | None = None  # switch the circuit on (True) or off (False) now
    wants_on: bool = True  # whether a room on the circuit needs it
    offset: float = 0.0  # the correction of the supply sensor in force
    arriving: float | None = None  # the water arriving at the floors now, corrected
    learned: float = 0.0  # the correction learned so far, which the one in force moves towards
    learning: bool = False  # whether this step taught the correction
    learned_s: float = 0.0  # how long the correction has learned since its start value
    # A room that decides the water falls behind its target with its valve open.
    wants_more: bool = False
    # The devices of the circuit that have been unavailable for too long.
    missing: tuple[str, ...] = ()

    @property
    def need(self) -> float | None:
        """Return the water the heat source has to make possible, corrected."""
        setpoint = self.setpoint if self.mode is not Mode.HANDBACK else self.actual
        return None if setpoint is None else setpoint + self.offset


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
        offset: float = 0.0,
        learned: float | None = None,
        start: float | None = None,
        learned_s: float = 0.0,
        raise_s: float = 0.0,
        lower_s: float = 0.0,
    ) -> None:
        self._config = config or CircuitConfig()
        self._mode = mode
        self._suspended = False
        self._setpoint = setpoint
        self._writes = writes
        self._offset = offset  # the correction in force, moving towards the learned one
        # A new start value replaces what was learned from the old one.
        fresh_start = learned is None or start is None or abs(start - self._config.supply_offset) > 1e-9
        self._learned = self._config.supply_offset if fresh_start else learned
        self._learned_s = 0.0 if fresh_start else learned_s
        self._open_s = 0.0
        self._water = ExponentialFilter(self._config.water_smoothing_s)
        self._last_step_s: float | None = None
        self._last_supply_s: float | None = None
        # The timers towards warmer or cooler water carry on after a restart, so that frequent
        # restarts do not hold the water where it is.
        self._raise_s = raise_s
        self._lower_s = lower_s
        self._below_s = 0.0
        self._commanded: float | None = None
        self._sent_s = 0.0
        self._failures = 0
        self._idle_s = 0.0
        self._was_on: bool | None = None
        self._held_until_s = 0.0
        self._switch_sent: bool | None = None
        self._switch_sent_s = 0.0
        self._switch_failures = 0
        self._missing_since_s: float | None = None

    @property
    def mode(self) -> Mode:
        """Return the current mode."""
        return self._mode

    @property
    def config(self) -> CircuitConfig:
        """Return the circuit's settings."""
        return self._config

    @property
    def _acting(self) -> Mode:
        """Return the mode in force. While the whole integration is switched off, nothing is
        written and nothing is watched, as in observe mode, so the owner may change anything.
        """
        return Mode.OBSERVE if self._suspended else self._mode

    @property
    def suspended(self) -> bool:
        """Return whether the whole integration is switched off."""
        return self._suspended

    def set_suspended(self, suspended: bool) -> None:
        """Stop writing to the mixing valve and the switch while the whole integration is off, keeping the circuit's own mode."""
        if suspended == self._suspended:
            return
        self._suspended = suspended
        self._commanded = None
        self._failures = 0
        self._switch_sent = None
        self._switch_failures = 0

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
        self._switch_sent = None
        self._switch_failures = 0

    def snapshot(self) -> dict:
        """Return the state worth keeping across a restart."""
        return {
            "mode": self._mode.value,
            "setpoint": self._setpoint,
            "writes": self._writes,
            "offset": self._offset,
            "learned": self._learned,
            "start": self._config.supply_offset,
            "learned_s": self._learned_s,
            "raise_s": self._raise_s,
            "lower_s": self._lower_s,
        }

    def _limits(
        self, device_min: float | None, device_max: float | None, max_water: float | None = None
    ) -> tuple[float, float]:
        """Return the lowest and highest setpoint, by the valve's own reading.

        The circuit's limits and the highest allowed water are real water temperatures, so
        the correction comes off them. The valve's own limits are by its reading already.
        """
        config = self._config
        top = config.max_setpoint if max_water is None else min(config.max_setpoint, max_water)
        low = config.min_setpoint - self._offset
        high = top - self._offset
        if device_min is not None:
            low = max(low, device_min)
        if device_max is not None:
            high = min(high, device_max)
        return low, max(low, high)

    def _learn(self, step_s: float, supply: float | None, valve_opening: float | None, reference: float | None, running: bool) -> bool:
        """Learn the correction while the valve stands fully open and the heat pump runs steadily."""
        config = self._config
        if running and supply is not None and valve_opening is not None and valve_opening >= config.full_open:
            self._open_s += step_s
        else:
            self._open_s = 0.0
        if self._open_s < config.full_open_after_s or reference is None or supply is None or step_s <= 0:
            return False
        weight = min(1.0, step_s / config.learn_time_s)
        learned = self._learned + (reference - supply - self._learned) * weight
        self._learned = max(-config.max_offset, min(config.max_offset, learned))
        self._learned_s += step_s
        return True

    def _move_offset(self, step_s: float) -> None:
        """Bring the correction in force towards the learned one, at its pace."""
        config = self._config
        allowed = config.offset_rate * step_s / 3600.0
        change = max(-allowed, min(allowed, self._learned - self._offset))
        # Reaching the configured value, the change is exactly what is left.
        self._offset = self._offset + change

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
        heating: list[bool | None] | None = None,
        switch_on: bool | None = None,
        disturbed: bool = False,
        max_water: float | None = None,
        valve_opening: float | None = None,
        reference: float | None = None,
        unavailable: tuple[str, ...] = (),
        silent: tuple[str, ...] = (),
    ) -> CircuitStep:
        """Advance by one step.

        `rooms` are the rooms on the circuit that the controller is calculating for, `supply`
        the measured water going into the floor and `actual` the mixing valve's setpoint as
        it reports it, each None while unknown. `heating` holds whether each room's
        thermostat heats, and `switch_on` whether the circuit is switched on, None without a
        switch. `disturbed` is True while the heat pump is away heating hot water or
        defrosting, or recovering from it: the water and the rooms then say nothing about the
        setpoint, so the timers that raise it and that find it out of reach stand still.
        `supply`, `actual` and the device limits are by the valve's own reading, and
        `max_water` is the highest allowed real water temperature. `valve_opening` is the
        valve's opening in percent, and `reference` the heat pump's water while it runs
        steadily, None otherwise; together they teach the correction. `unavailable` names
        the circuit's valve and switch if they cannot be reached now, and `silent` its
        sensors that give no reading, which is normal while the circuit is switched off.
        """
        config = self._config
        dt_s = 0.0 if self._last_step_s is None else max(0.0, now_s - self._last_step_s)
        self._last_step_s = now_s
        step_s = min(dt_s, config.max_step_s)
        learning = self._learn(step_s, supply, valve_opening, reference, switch_on is not False)
        self._move_offset(step_s)
        offset = self._offset
        wants_on = self._wants_on(heating or [], step_s, switch_on)
        if switch_on and self._was_on is False:
            self._held_until_s = now_s + config.restart_s
        if switch_on is not None:
            self._was_on = switch_on
        # While the circuit is off, and until its water arrives again, the rooms keep the water from before.
        held = self._water.value is not None and (switch_on is False or now_s < self._held_until_s)
        if supply is not None and not held:
            self._water.update(supply, dt_s if self._last_supply_s is not None else 0.0)
            self._last_supply_s = now_s
        fresh = held or (self._last_supply_s is not None and now_s - self._last_supply_s <= config.stale_s)
        low, high = self._limits(device_min, device_max, max_water)

        if self._acting is Mode.HANDBACK:
            self._setpoint = actual
        elif self._setpoint is None and actual is not None:
            self._setpoint = self._clamp(actual, low, high)
        elif self._setpoint is not None:
            self._setpoint = self._clamp(self._setpoint, low, high)

        # By the valve's own reading, like its setpoint.
        water = self._water.value if fresh else (actual if actual is not None else self._setpoint)
        reference = actual if actual is not None else self._setpoint
        if not held and fresh and reference is not None and water is not None and water < reference - config.below_margin:
            # While the heat pump is away, falling short says nothing about the source.
            if not disturbed:
                self._below_s += step_s
        else:
            self._below_s = 0.0
        below = self._below_s >= config.below_after_s

        # The rooms that decide the water. If none may, all do, so the circuit never freezes.
        deciding = [room for room in rooms if room.raises_water] or rooms
        highest = max((room.duty for room in deciding), default=None)
        neediest = max(deciding, key=lambda room: room.duty).name if deciding else None
        wants_more = any(room.duty >= config.raise_duty and room.error >= config.raise_error for room in deciding)
        if self._acting is not Mode.HANDBACK and self._setpoint is not None:
            self._adjust(wants_more, highest, below, step_s, low, high, disturbed)

        command = None
        if self._acting is Mode.ACTIVE and self._setpoint is not None and actual is not None:
            command = self._command(now_s, actual)
        switch_command = None
        if self._acting is not Mode.OBSERVE and switch_on is not None:
            # Hand back leaves the circuit switched on, as it is without this integration.
            switch_command = self._switch(now_s, switch_on, wants_on or self._acting is Mode.HANDBACK)
        if unavailable or (silent and switch_on is not False):
            if self._missing_since_s is None:
                self._missing_since_s = now_s
        elif not silent:
            self._missing_since_s = None
        elif self._missing_since_s is not None:
            # Off, a silent sensor proves nothing, so the time stands still until the circuit runs
            # again. A sensor that is really gone is then reported even if the circuit runs briefly.
            self._missing_since_s += dt_s
        missing = self._missing_since_s is not None and now_s - self._missing_since_s >= config.missing_after_s
        if switch_on is False:
            status = CircuitStatus.SWITCHED_OFF
        elif not fresh or missing:
            status = CircuitStatus.NO_READINGS
        else:
            status = CircuitStatus.BELOW_SETPOINT if below else CircuitStatus.NORMAL
        problems: set[str] = set()
        if max(self._failures, self._switch_failures) >= config.alert_after:
            problems.add(NOT_FOLLOWING)
        if missing:
            problems.add(READINGS_MISSING)
        return CircuitStep(
            self._acting,
            status,
            self._setpoint,
            actual,
            None if water is None else water + offset,
            below,
            highest,
            neediest,
            command,
            frozenset(problems),
            self._writes,
            switch_command,
            wants_on,
            offset,
            None if supply is None else supply + offset,
            self._learned,
            learning,
            self._learned_s,
            wants_more and switch_on is not False,
            (*silent, *unavailable) if missing else (),
        )

    def _wants_on(self, heating: list[bool | None], step_s: float, switch_on: bool | None) -> bool:
        """Return whether the circuit should run: while a room heats.

        A room whose state is unknown keeps a running circuit on, but never starts a stopped
        one, so that a thermostat dropping out for a moment does not start the pump.
        """
        unknown_keeps = switch_on is not False and any(value is None for value in heating)
        if not heating or any(value is True for value in heating) or unknown_keeps:
            self._idle_s = 0.0
            return True
        self._idle_s += step_s
        return self._idle_s < self._config.off_after_s

    def _switch(self, now_s: float, switch_on: bool, wanted: bool) -> bool | None:
        if switch_on == wanted:
            self._switch_failures = 0
            self._switch_sent = None
            return None
        if self._switch_sent == wanted:
            if now_s - self._switch_sent_s < self._config.retry_s:
                return None
            self._switch_failures += 1
        self._switch_sent = wanted
        self._switch_sent_s = now_s
        self._writes += 1
        return wanted

    def _adjust(
        self,
        wants_more: bool,
        highest: float | None,
        below: bool,
        step_s: float,
        low: float,
        high: float,
        disturbed: bool = False,
    ) -> None:
        config = self._config
        setpoint = self._setpoint
        assert setpoint is not None
        wants_less = highest is not None and highest < config.lower_duty
        if wants_more and not below and setpoint + config.step <= high + _TOLERANCE:
            # A room falling behind while the heat pump is away is not short of warmer water.
            if not disturbed:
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

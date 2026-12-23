"""The heat pump behind the buffer: the water temperature it should make.

The circuits say which water temperature they need, and the heat pump is asked for the
highest of them plus a margin for the buffer and the mixing valves. While every circuit is
switched off because no room heats, the heat pump is asked for its lowest temperature,
which stops the compressor without switching the heat pump off. The margin learns from
the circuits: it grows while one of them cannot reach its setpoint although the heat pump
delivers what it is asked for, and shrinks again while none falls short. Nothing is learned
while the heat pump heats hot water or defrosts, nor while the buffer recovers afterwards.
While the fireplace burns and the buffer is already warm enough, the heat pump is asked for
its lowest temperature, so that the fire does the work. The temperature is asked to a tenth
of a degree, so that the margin can settle close to the smallest that works.
With longer cycles switched on, the heat pump also rests after each run: see cycles.py.

While the heat pump runs steadily at its target, its own water is the reference that the
sensors of the buffer and the circuits are corrected by: the buffer top's correction is
learned here, and the circuits learn theirs from the same reference.

The temperature asked for never exceeds the highest allowed water temperature, which
protects the floors. When there is nothing to control, or on hand back, the heat pump goes
back to its own mode, usually its weather curve.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

from .cycles import CycleConfig, CycleEvent, CycleKeeper
from .runner import Mode

NOT_FOLLOWING = "not_following"
_TOLERANCE = 0.05


@dataclass(frozen=True)
class HeatSourceConfig:
    """Limits and pace of the heat pump control."""

    # The highest water temperature ever asked for. It protects the floors.
    max_water: float = 38.0
    min_water: float = 25.0
    # The water temperature is asked to this step.
    target_step: float = 0.1
    margin: float = 3.0
    min_margin: float = 1.0
    max_margin: float = 8.0
    # The margin grows by margin_up after a circuit has been short for this long, and shrinks
    # by margin_down after none has been short for this long: quickly up, for the rooms, and
    # in small steps down, so that it settles close to the smallest margin that works.
    margin_up: float = 1.0
    margin_down: float = 0.5
    raise_margin_after_s: float = 30 * 60.0
    lower_margin_after_s: float = 3600.0
    # A shortfall counts against the margin only while the heat pump's own water is within
    # this much of its target. Below that the heat pump itself is behind: starting, at its
    # limit or recovering, and a larger margin would not help.
    delivery_tolerance: float = 1.0
    # After hot water or a defrost the buffer and the circuits need this long to recover,
    # and the margin learns nothing meanwhile.
    recovery_s: float = 30 * 60.0
    # The heat pump's water is a reference for the sensors once it has stayed within the
    # delivery tolerance of its target this long, undisturbed and without a fire.
    steady_after_s: float = 10 * 60.0
    # The buffer top sensor's correction starts from this value, and is learned from the
    # reference with this time constant, counted only while it can learn.
    buffer_offset: float = 0.0
    buffer_learn_time_s: float = 12 * 3600.0
    max_offset: float = 10.0
    # The fire takes over once the buffer is this much warmer than the circuits need, and
    # after giving back it waits this long before it may take over again, so that the
    # compressor does not start and stop with every swing of the buffer.
    fire_margin: float = 1.0
    fire_reentry_s: float = 3600.0
    # The heat pump waits at its lowest temperature once every circuit has been switched off
    # for this long, so that a short pause does not move it.
    idle_after_s: float = 15 * 60.0
    # Without any need from the circuits for this long, the heat pump is handed back.
    stale_s: float = 30 * 60.0
    retry_s: float = 5 * 60.0
    alert_after: int = 3
    control_mode: str = "heat"
    # The heat pump's own mode, its weather curve, under the names integrations give it:
    # SmartThings calls it auto, the ESPHome Samsung NASA climate heat_cool.
    fallback_modes: tuple[str, ...] = ("auto", "heat_cool")
    max_step_s: float = 5 * 60.0
    # How far the heat pump's water may cool during a rest, while longer cycles are on.
    cycle_band: float = 5.0
    # How much a run warms the water, before anything has been learned.
    cycle_swing: float = 4.0

    def fallback_mode(self, hvac_modes: tuple[str, ...]) -> str | None:
        """Return the heat pump's own mode among those it offers, the first name while they are unknown,
        and None when it offers none of them."""
        if not hvac_modes:
            return self.fallback_modes[0]
        return next((mode for mode in self.fallback_modes if mode in hvac_modes), None)


class HeatSourceStatus(Enum):
    """What the heat pump is doing for the house."""

    NORMAL = "normal"
    FIRE = "fire"  # the fire covers the need, and the heat pump waits
    AT_LIMIT = "at_limit"  # a circuit falls short although the water is at its highest allowed
    IDLE = "idle"  # every circuit is switched off, and the heat pump waits at its lowest
    HANDED_BACK = "handed_back"  # the heat pump runs on its own
    RESTING = "resting"  # longer cycles: stopped, and kept from starting again for a while


@dataclass(frozen=True)
class CircuitNeed:
    """What one circuit needs from the heat source."""

    setpoint: float
    below: bool  # the circuit's water stays below its setpoint
    running: bool = True  # False while the circuit is switched off
    # A room that decides the circuit's water falls behind its target with its valve open.
    wants_more: bool = False


@dataclass(frozen=True)
class HeatPumpReading:
    """What the heat pump's climate entity reports. Everything is None while it is unavailable."""

    hvac_mode: str | None = None
    target: float | None = None
    hvac_modes: tuple[str, ...] = ()
    min_temp: float | None = None
    max_temp: float | None = None
    current: float | None = None  # the water leaving the heat pump, as its climate reports it
    target_step: float | None = None  # the step the climate shows its target in


class HeatSourceCommandKind(Enum):
    """Actions on the heat pump."""

    SET_MODE = "set_mode"
    SET_TEMPERATURE = "set_temperature"


@dataclass(frozen=True)
class HeatSourceCommand:
    """One action for the Home Assistant layer to carry out."""

    kind: HeatSourceCommandKind
    mode: str | None = None
    temperature: float | None = None


@dataclass(frozen=True)
class HeatSourceStep:
    """Result of one step."""

    mode: Mode
    status: HeatSourceStatus
    target: float | None  # the water temperature asked of the heat pump, None when handed back
    need: float | None  # the highest setpoint of the circuits
    margin: float
    commands: tuple[HeatSourceCommand, ...]
    problems: frozenset[str]
    writes: int
    # The heat pump is away heating hot water or defrosting, or the buffer recovers from it.
    disturbed: bool = False
    # The heat pump's own water while it runs steadily at its target, None otherwise: the
    # reference the sensors are corrected by.
    reference: float | None = None
    buffer_top: float | None = None  # corrected
    buffer_correction: float = 0.0
    # What the circuits need, with the margin. `target` is lower during a rest, and higher
    # while a run warms the buffer.
    full_target: float | None = None
    resting: bool = False
    lifting: bool = False
    swing: float = 0.0  # how much a run warms the water, as learned so far
    cycle_event: CycleEvent | None = None


# The rules the margin was learned by. Margins kept from older rules, which also grew while
# the heat pump stood at its limit and could not tell a sensor reading low from a real
# shortfall, start again from at most the first margin.
MARGIN_RULES = 2


class HeatSourceRunner:
    """Asks the heat pump for the water the circuits need, and no more."""

    def __init__(
        self,
        config: HeatSourceConfig | None = None,
        mode: Mode = Mode.ACTIVE,
        margin: float | None = None,
        writes: int = 0,
        buffer_learned: float | None = None,
        buffer_start: float | None = None,
        margin_raise_s: float = 0.0,
        margin_lower_s: float = 0.0,
        margin_rules: int | None = None,
        resting: bool = False,
        swing: float | None = None,
    ) -> None:
        self._config = config or HeatSourceConfig()
        cycles = CycleConfig(band=self._config.cycle_band, swing=self._config.cycle_swing)
        self._cycles = CycleKeeper(cycles, resting, swing)
        # A new start value replaces what was learned from the old one.
        fresh_start = (
            buffer_learned is None or buffer_start is None or abs(buffer_start - self._config.buffer_offset) > 1e-9
        )
        self._buffer_learned = self._config.buffer_offset if fresh_start else buffer_learned
        self._steady_s = 0.0
        self._mode = mode
        self._suspended = False
        if margin is None:
            self._margin = self._config.margin
        elif margin_rules != MARGIN_RULES:
            self._margin = min(margin, self._config.margin)
        else:
            self._margin = margin
        self._writes = writes
        self._last_step_s: float | None = None
        self._start_s: float | None = None
        self._need: float | None = None
        self._need_s: float | None = None
        # The margin's timers carry on after a restart, so that frequent restarts do not hold it.
        self._raise_s = margin_raise_s
        self._lower_s = margin_lower_s
        self._fire_hold = False
        self._fire_left_s: float | None = None
        self._idle_s = 0.0
        self._recovered_s = 0.0  # until when the buffer recovers from hot water or a defrost
        self._last_command: HeatSourceCommand | None = None
        self._sent_s = 0.0
        self._failures = 0
        self._released = False

    @property
    def mode(self) -> Mode:
        """Return the current mode."""
        return self._mode

    @property
    def config(self) -> HeatSourceConfig:
        """Return the settings."""
        return self._config

    @property
    def swing(self) -> float:
        """Return how much a run of the heat pump warms its water with longer cycles, as learned so far."""
        return self._cycles.swing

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
        """Stop writing to the heat pump while the whole integration is off, keeping its own mode and margin."""
        if suspended == self._suspended:
            return
        self._suspended = suspended
        self._last_command = None
        self._failures = 0
        self._released = False

    def set_mode(self, mode: Mode) -> None:
        """Change who is in charge of the heat pump."""
        if mode is self._mode:
            return
        self._mode = mode
        self._last_command = None
        self._failures = 0
        self._released = False

    def snapshot(self) -> dict:
        """Return the state worth keeping across a restart."""
        return {
            "mode": self._mode.value,
            "margin": self._margin,
            "margin_rules": MARGIN_RULES,
            "margin_raise_s": self._raise_s,
            "margin_lower_s": self._lower_s,
            "writes": self._writes,
            "buffer_learned": self._buffer_learned,
            "buffer_start": self._config.buffer_offset,
            "resting": self._cycles.resting,
            "swing": self._cycles.swing,
        }

    def step(
        self,
        now_s: float,
        circuits: list[CircuitNeed],
        reading: HeatPumpReading,
        buffer_top: float | None = None,
        hot_water: bool | None = None,
        fire: bool | None = None,
        defrost: bool | None = None,
        compressor: bool | None = None,
        longer_cycles: bool = False,
    ) -> HeatSourceStep:
        """Advance by one step.

        `circuits` are the needs of the circuits, `buffer_top` the temperature at the top of
        the buffer as its sensor reads it, uncorrected, `hot_water` whether the heat pump is heating domestic hot water and
        `defrost` whether it defrosts, during which, and while the buffer recovers, the
        circuits may fall short without saying anything about the margin, and `fire` whether
        the fireplace burns. With `longer_cycles` the heat pump rests after a run, which needs
        to know whether the `compressor` runs.
        """
        config = self._config
        dt_s = 0.0 if self._last_step_s is None else max(0.0, now_s - self._last_step_s)
        self._last_step_s = now_s
        step_s = min(dt_s, config.max_step_s)
        if self._start_s is None:
            self._start_s = now_s

        if circuits:
            self._need = max(circuit.setpoint for circuit in circuits)
            self._need_s = now_s
        # After a start the circuits may come up a little later, so nothing is handed back yet.
        quiet_s = now_s - (self._start_s if self._need_s is None else self._need_s)
        if not circuits and quiet_s > config.stale_s:
            self._need = None
        need = self._need
        waiting = need is None and quiet_s <= config.stale_s
        short = any(circuit.below for circuit in circuits)
        low, high = self._limits(reading)
        handed_back = self._acting is Mode.HANDBACK or need is None
        away = bool(hot_water) or bool(defrost)
        if away:
            self._recovered_s = now_s + config.recovery_s
        disturbed = away or now_s < self._recovered_s

        raw_buffer = buffer_top
        buffer_top = None if raw_buffer is None else raw_buffer + self._buffer_learned
        self._update_fire(now_s, need, buffer_top, fire, handed_back)
        if circuits and not any(circuit.running for circuit in circuits):
            self._idle_s += step_s
        else:
            self._idle_s = 0.0
        idle = self._idle_s >= config.idle_after_s
        full_target = target = heating_target = None
        if not handed_back:
            assert need is not None
            heating_target = self._clamp(need + self._margin, low, high)
            full_target = target = low if self._fire_hold or idle else heating_target
        may_rest = (
            longer_cycles
            and self._acting is Mode.ACTIVE
            and reading.hvac_mode == config.control_mode
            and not handed_back
            and not self._fire_hold
        )
        needed = short or any(circuit.wants_more for circuit in circuits)
        cycle_event = None
        # Right after a start the circuits and the heat pump may not be there yet: a rest waits for them.
        # It also goes on while every circuit is off, so that a buffer still warm is used first afterwards.
        if not waiting and reading.hvac_mode is not None:
            cycle_event = self._cycles.step(step_s, compressor, reading.current, heating_target, may_rest, needed, away, high)
        resting = self._cycles.resting and not idle
        lifting = self._cycles.lifting and not idle and not away
        if full_target is not None and not handed_back:
            # In a deep rest the water is below the need on purpose, which says nothing about the margin.
            deep = resting and not self._cycles.shallow
            if self._acting is Mode.ACTIVE and not disturbed and not self._fire_hold and not idle and not deep:
                delivering = reading.current is None or reading.current >= full_target - config.delivery_tolerance
                self._learn_margin(short, full_target >= high - _TOLERANCE, delivering, step_s)
            if resting or lifting:
                target = self._clamp(full_target + self._cycles.offset, low, high)

        # During a rest the heat pump's water is only what comes back from the buffer.
        steady_target = None if resting else target
        reference = self._reference(step_s, reading, steady_target, disturbed, bool(fire), idle, handed_back)
        if reference is not None and raw_buffer is not None and step_s > 0:
            weight = min(1.0, step_s / config.buffer_learn_time_s)
            learned = self._buffer_learned + (reference - raw_buffer - self._buffer_learned) * weight
            self._buffer_learned = max(-config.max_offset, min(config.max_offset, learned))

        resting = resting and target is not None
        if handed_back:
            status = HeatSourceStatus.HANDED_BACK
        elif idle:
            status = HeatSourceStatus.IDLE
        elif self._fire_hold:
            status = HeatSourceStatus.FIRE
        elif resting:
            status = HeatSourceStatus.RESTING
        elif short and target is not None and target >= high - _TOLERANCE:
            status = HeatSourceStatus.AT_LIMIT
        else:
            status = HeatSourceStatus.NORMAL

        commands: list[HeatSourceCommand] = []
        if self._acting is not Mode.OBSERVE and reading.hvac_mode is not None and not waiting:
            self._drive(now_s, reading, target, commands)
        problems = frozenset({NOT_FOLLOWING}) if self._failures >= config.alert_after else frozenset()
        return HeatSourceStep(
            self._acting,
            status,
            target,
            need,
            self._margin,
            tuple(commands),
            problems,
            self._writes,
            disturbed,
            reference,
            buffer_top,
            self._buffer_learned,
            full_target,
            resting,
            lifting and target is not None,
            self._cycles.swing,
            cycle_event,
        )

    def _reference(
        self,
        step_s: float,
        reading: HeatPumpReading,
        target: float | None,
        disturbed: bool,
        fire: bool,
        idle: bool,
        handed_back: bool,
    ) -> float | None:
        """Return the heat pump's water once it has run steadily at its target for a while."""
        config = self._config
        steady = (
            not handed_back
            and not disturbed
            and not fire
            and not self._fire_hold
            and not idle
            and target is not None
            and reading.current is not None
            and reading.hvac_mode == config.control_mode
            and abs(reading.current - target) <= config.delivery_tolerance
        )
        self._steady_s = self._steady_s + step_s if steady else 0.0
        return reading.current if steady and self._steady_s >= config.steady_after_s else None

    def _limits(self, reading: HeatPumpReading) -> tuple[float, float]:
        config = self._config
        low = config.min_water if reading.min_temp is None else max(config.min_water, reading.min_temp)
        high = config.max_water if reading.max_temp is None else min(config.max_water, reading.max_temp)
        # The highest allowed water temperature always wins.
        return min(low, config.max_water), max(min(low, config.max_water), high)

    def _clamp(self, value: float, low: float, high: float) -> float:
        step = self._config.target_step
        # Rounded up, so that the margin is never cut short, and the limits rounded inwards.
        rounded = min(math.floor(high / step + 1e-9) * step, max(math.ceil(low / step - 1e-9) * step, math.ceil(value / step - 1e-9) * step))
        return round(rounded, 6)

    def _learn_margin(self, short: bool, at_limit: bool, delivering: bool, step_s: float) -> None:
        config = self._config
        if short:
            self._lower_s = 0.0
            if at_limit:
                self._raise_s = 0.0
                return
            # While the heat pump itself is behind its target, a larger margin would not help.
            if not delivering:
                return
            self._raise_s += step_s
            if self._raise_s >= config.raise_margin_after_s:
                self._margin = round(min(config.max_margin, self._margin + config.margin_up), 6)
                self._raise_s = 0.0
        else:
            self._raise_s = 0.0
            self._lower_s += step_s
            if self._lower_s >= config.lower_margin_after_s:
                self._margin = round(max(config.min_margin, self._margin - config.margin_down), 6)
                self._lower_s = 0.0

    def _update_fire(
        self, now_s: float, need: float | None, buffer_top: float | None, fire: bool | None, handed_back: bool
    ) -> None:
        config = self._config
        if self._fire_hold:
            if handed_back or not fire or buffer_top is None or need is None or buffer_top < need:
                self._fire_hold = False
                self._fire_left_s = now_s
            return
        if handed_back or not fire or buffer_top is None or need is None:
            return
        if self._fire_left_s is not None and now_s - self._fire_left_s < config.fire_reentry_s:
            return
        if buffer_top >= need + config.fire_margin:
            self._fire_hold = True

    def _drive(
        self, now_s: float, reading: HeatPumpReading, target: float | None, commands: list[HeatSourceCommand]
    ) -> None:
        config = self._config
        if target is None:
            # Back to the heat pump's own mode, once. Whatever happens to it after that is
            # the owner's business.
            fallback = config.fallback_mode(reading.hvac_modes)
            if self._released or fallback is None:
                return
            if reading.hvac_mode == fallback:
                self._released = True
                self._failures = 0
                return
            self._send(now_s, HeatSourceCommand(HeatSourceCommandKind.SET_MODE, mode=fallback), commands)
            return
        self._released = False
        if reading.hvac_mode != config.control_mode:
            self._send(now_s, HeatSourceCommand(HeatSourceCommandKind.SET_MODE, mode=config.control_mode), commands)
            return
        command = HeatSourceCommand(HeatSourceCommandKind.SET_TEMPERATURE, temperature=target)
        exact = reading.target is not None and abs(reading.target - target) < _TOLERANCE
        # A heat pump that keeps whole degrees reports the nearest one, which counts as followed.
        tolerance = max(_TOLERANCE, (reading.target_step or 0.0) / 2 + 0.01)
        followed = reading.target is not None and abs(reading.target - target) < tolerance
        if command != self._last_command and not exact:
            # A new temperature goes out at once.
            self._send(now_s, command, commands)
        elif followed:
            self._failures = 0
        else:
            # Not taken: sent again after a while, and counted.
            self._send(now_s, command, commands)

    def _send(self, now_s: float, command: HeatSourceCommand, commands: list[HeatSourceCommand]) -> None:
        if command == self._last_command:
            if now_s - self._sent_s < self._config.retry_s:
                return
            self._failures += 1
        self._last_command = command
        self._sent_s = now_s
        self._writes += 1
        commands.append(command)

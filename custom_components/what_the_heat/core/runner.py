"""Decides what to do with a thermostat, given the zone mode and what the device reports.

This is everything between Home Assistant and the controller that needs no Home Assistant
imports, so that the simulator exercises the same code that runs in a real installation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .fire import FireCorrection, FireLearningConfig
from .outdoor import OutdoorConfig, OutdoorCorrection
from .smoothing import ExponentialFilter
from .sun import SolarConfig, SolarProfile
from .valve import ValveWatchdog, WatchdogConfig, WatchdogResult, closed_setpoint, open_setpoint
from .zone import ZoneConfig, ZoneController, ZoneDecision, ZoneStatus


class Mode(Enum):
    """Who is in charge of the thermostat."""

    OBSERVE = "observe"  # calculate and log only, never write to the device
    ACTIVE = "active"  # control the thermostat through its setpoint
    HANDBACK = "handback"  # give the plain target to the thermostat and leave it alone


class Problem(Enum):
    """Conditions that need the owner's attention."""

    THERMOSTAT_NOT_FOLLOWING = "thermostat_not_following"
    THERMOSTAT_CANNOT_HEAT = "thermostat_cannot_heat"
    READINGS_MISSING = "readings_missing"


class CommandKind(Enum):
    """Actions on the thermostat."""

    SET_TEMPERATURE = "set_temperature"
    SET_HEAT_MODE = "set_heat_mode"
    SET_PRESET = "set_preset"
    SET_PRESET_TEMPERATURE = "set_preset_temperature"


@dataclass(frozen=True)
class Command:
    """One action for the Home Assistant layer to carry out.

    `preset` names the preset to switch to, or whose temperature to set.
    """

    kind: CommandKind
    temperature: float | None = None
    preset: str | None = None


@dataclass(frozen=True)
class PresetConfig:
    """The thermostat's presets that open and close the valve, instead of setpoints.

    Their temperatures are kept at the open and closed setpoints. A step on the wall takes
    the thermostat out of the preset, which marks a change made by hand.
    """

    open: str = "comfort"
    closed: str = "sleep"


@dataclass(frozen=True)
class ThermostatReading:
    """What the thermostat reports. Everything is None while it is unavailable."""

    temperature: float | None = None
    setpoint: float | None = None
    hvac_mode: str | None = None
    hvac_action: str | None = None
    hvac_modes: tuple[str, ...] = ()
    min_temp: float | None = None
    max_temp: float | None = None
    setpoint_step: float | None = None
    preset_mode: str | None = None
    # The temperatures of the presets that open and close the valve, when presets are used.
    open_preset_temperature: float | None = None
    closed_preset_temperature: float | None = None

    @property
    def is_heating(self) -> bool | None:
        """Return whether the relay is on, or None if unknown."""
        return None if self.hvac_action is None else self.hvac_action == "heating"


@dataclass(frozen=True)
class RunnerConfig:
    """Settings around the zone controller."""

    zone: ZoneConfig = field(default_factory=ZoneConfig)
    watchdog: WatchdogConfig = field(default_factory=WatchdogConfig)
    sun: SolarConfig = field(default_factory=SolarConfig)
    outdoor: OutdoorConfig = field(default_factory=OutdoorConfig)
    fire: FireLearningConfig = field(default_factory=FireLearningConfig)
    # Presets that open and close the valve. Without them the setpoint does.
    presets: PresetConfig | None = None
    heat_mode_retry_s: float = 5 * 60.0
    heat_mode_attempts: int = 3
    heating_share_time_constant_s: float = 24 * 3600.0
    min_learning_s: float = 6 * 3600.0
    seed_max_error: float = 0.5
    # A setpoint set on the thermostat becomes the target once it has not changed for this
    # long, so that the target does not follow every step of someone still pressing.
    settle_s: float = 2 * 60.0
    # A thermostat that reports the latest command this long after it took it, past any
    # optimistic value, so a setpoint set by hand right after can be told from a lost command.
    # It must stay below the one minute step, or a change made just after can be missed.
    confirm_after_s: float = 30.0
    # A target taken over from the thermostat stays within these.
    min_target: float = 5.0
    max_target: float = 30.0
    target_step: float = 0.5
    # While nobody is at home, no room is kept warmer than this (owner decision, 2026-12-11).
    away_target: float = 17.0
    # Afterwards a room learns again once it is this close to its target, or after this long.
    recovered_within: float = 0.5
    max_recovery_s: float = 48 * 3600.0


@dataclass(frozen=True)
class LearnedState:
    """What a room has learned so far, for showing to the owner.

    `demand` is the share of time, in percent, that the valve must be open to hold the
    target at the current water temperature, or None without enough data. `source` says
    where it comes from: "controller" while it is in charge, otherwise "thermostat", from
    what the thermostat has been doing on its own. `hours` is how much data is behind it,
    and `recent_heating` the percentage of about the last day that the relay was on.
    `sun_profile` holds, for each solar hour, how much less heat the room needs at full sun,
    learned from `sunny_days` days. It acts once `sun_active` is set. `outdoor_weight` is how
    much more heat, in the integral's percent, each kelvin colder than usual outside needs,
    and `fire_weight` how much less heat the room needs while the fireplace burns.
    """

    demand: float | None
    source: str
    hours: float
    recent_heating: float | None
    sunny_days: int
    sun_active: bool
    sun_profile: tuple[float, ...]
    outdoor_weight: float
    fire_weight: float = 0.0


@dataclass(frozen=True)
class RunnerStep:
    """Result of one step."""

    mode: Mode
    decision: ZoneDecision
    commands: tuple[Command, ...]
    problems: frozenset[Problem]
    writes: int
    resends: int
    new_writes: int
    # The target before a change made on the thermostat itself during this step, if there was one.
    target_before_change: float | None = None


class ZoneRunner:
    """Connects the zone controller, the watchdog and the mode.

    In observe mode nothing is ever written. On switching to active mode, the integral
    starts from how much the thermostat has recently been heating, but only if the room
    is near its target. A room that is cold or was just warming up says nothing about its
    steady demand, so it starts from zero.

    With a share of full sun from PV, the room learns what the sun does to it while in
    active mode, and once it has learned enough, opens the valve less while the sun shines.
    With an outdoor temperature, it also learns how much more heat it needs when it is
    colder outside than usual.

    A setpoint set on the thermostat itself, on the wall or in its own app, becomes the
    target once it has stayed unchanged for a short while. With presets, leaving them marks
    such a change. Without presets, a setpoint counts as set by hand when it is none of
    those the controller sent or handed back, after the thermostat had taken the latest
    command. While the change settles, nothing is written to the thermostat.

    While the fireplace burns, it learns how much less heat it
    needs then, and the learning of the sun and the weather pauses, since the fire would
    pass for either.

    While the house is away, the room is kept at the away target, unless its own target is
    lower. Its own target stays as it is, and applies again afterwards. Until the room is
    back near it, nothing is learned: a room cooling down would pass for one the sun warms.
    """

    def __init__(
        self,
        config: RunnerConfig | None = None,
        mode: Mode = Mode.OBSERVE,
        integral: float = 0.0,
        carry_s: float = 0.0,
        start_s: float = 0.0,
        heating_share: float | None = None,
        observed_s: float = 0.0,
        writes: int = 0,
        learned_s: float = 0.0,
        solar: dict | None = None,
        outdoor: dict | None = None,
        fire: dict | None = None,
        away: bool = False,
        recovery_s: float | None = None,
    ) -> None:
        self._config = config or RunnerConfig()
        self._mode = mode
        self._suspended = False
        self._target = self._config.zone.target
        self._away = away
        # How long ago the house stopped being away, until the room is back near its target.
        self._recovery_s = None if away else recovery_s
        self._controller = ZoneController(self._config.zone, integral, carry_s, start_s)
        self._watchdog = ValveWatchdog(self._config.watchdog)
        self._heating_share = ExponentialFilter(self._config.heating_share_time_constant_s)
        if heating_share is not None:
            self._heating_share.update(heating_share, 0.0)
        self._solar = SolarProfile(self._config.sun, **(solar or {}))
        self._outdoor = OutdoorCorrection(self._config.outdoor, **(outdoor or {}))
        self._fire = FireCorrection(self._config.fire, **(fire or {}))
        self._observed_s = observed_s
        self._learned_s = learned_s
        self._writes = writes
        self._resends = 0
        self._last_step_s: float | None = None
        self._last_temperature: float | None = None
        self._last_water: float | None = None
        self._previous_commanded: float | None = None
        self._confirmed = False
        self._seen_setpoint: float | None = None
        self._candidate: tuple[float, float] | None = None  # a setpoint set by hand, and since when
        self._preset_sent: dict[str, tuple[float, float]] = {}  # temperature sent to each preset, and when
        self._next_heat_mode_s = 0.0
        self._heat_mode_tries = 0

    @property
    def mode(self) -> Mode:
        """Return the current mode."""
        return self._mode

    @property
    def target(self) -> float:
        """Return the room's own target temperature, which being away does not change."""
        return self._target

    @target.setter
    def target(self, value: float) -> None:
        self._target = value
        self._controller.target = self.effective_target

    @property
    def effective_target(self) -> float:
        """Return the temperature the room is kept at: its target, or less while away."""
        if self._away and self._acting is not Mode.OBSERVE:
            return min(self._target, self._config.away_target)
        return self._target

    @property
    def away(self) -> bool:
        """Return whether the house is away."""
        return self._away

    @property
    def learning_paused(self) -> bool:
        """Return whether the room learns nothing, because the house is away or it recovers from it."""
        return self._acting is not Mode.OBSERVE and (self._away or self._recovery_s is not None)

    @property
    def colder_than_usual(self) -> float | None:
        """Return how much colder than usual it is outside, or None while that is unknown."""
        return self._outdoor.difference

    @property
    def commanded(self) -> float | None:
        """Return the setpoint most recently commanded."""
        return self._watchdog.commanded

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
        """Stop writing to the thermostat while the whole integration is off, keeping the room's own mode and what it learned.

        Meanwhile the room only calculates, as in observe mode, and its target follows the thermostat."""
        if suspended == self._suspended:
            return
        self._suspended = suspended
        self._watchdog = ValveWatchdog(self._config.watchdog)
        self._previous_commanded = None
        self._confirmed = False
        self._candidate = None
        self._preset_sent = {}
        self._heat_mode_tries = 0
        self._next_heat_mode_s = 0.0

    def set_away(self, away: bool) -> None:
        """Keep the room at the away target, or bring it back to its own."""
        if away == self._away:
            return
        self._away = away
        self._recovery_s = None if away else 0.0

    def set_mode(self, mode: Mode) -> None:
        """Change who is in charge of the thermostat."""
        if mode is self._mode:
            return
        if mode is Mode.ACTIVE:
            seed = self._observed_integral()
            self._controller.integral = 0.0 if seed is None else seed
            self._learned_s = 0.0 if seed is None else self._observed_s
        self._mode = mode
        self._watchdog = ValveWatchdog(self._config.watchdog)
        self._previous_commanded = None
        self._confirmed = False
        self._candidate = None
        self._preset_sent = {}
        self._heat_mode_tries = 0
        self._next_heat_mode_s = 0.0

    def reset_learning(self) -> None:
        """Forget what was learned about the room. The mode, target and counters stay."""
        self._controller.reset_learning()
        self._solar.reset()
        self._outdoor.reset()
        self._fire.reset()
        self._heating_share.reset()
        self._observed_s = 0.0
        self._learned_s = 0.0

    def learned(self) -> LearnedState:
        """Return what the room has learned so far."""
        config = self._config
        share = self._heating_share.value
        recent = share * 100.0 if share is not None and self._observed_s >= config.min_learning_s else None
        if self._acting is Mode.ACTIVE:
            integral, source, seconds = self._controller.integral, "controller", self._learned_s
        else:
            integral, source, seconds = self._observed_integral(), "thermostat", self._observed_s
        demand = None
        if integral is not None and seconds >= config.min_learning_s:
            scale = self._controller.gain_scale(self._target, self._last_water)
            demand = min(100.0, integral * scale)
        solar = self._solar
        return LearnedState(
            demand,
            source,
            seconds / 3600.0,
            recent,
            solar.sunny_days,
            solar.active,
            solar.values,
            self._outdoor.weight,
            self._fire.weight,
        )

    def snapshot(self) -> dict:
        """Return the state worth keeping across a restart."""
        return {
            "mode": self._mode.value,
            "target": self._target,
            "away": self._away,
            "recovery_s": self._recovery_s,
            "heating_share": self._heating_share.value,
            "observed_s": self._observed_s,
            "learned_s": self._learned_s,
            "writes": self._writes,
            "solar": self._solar.snapshot(),
            "outdoor": self._outdoor.snapshot(),
            "fire": self._fire.snapshot(),
            **self._controller.snapshot(),
        }

    def step(
        self,
        now_s: float,
        reading: ThermostatReading,
        water_temperature: float | None = None,
        sun: float | None = None,
        date: str | None = None,
        hour: float | None = None,
        outdoor: float | None = None,
        fire: bool | None = None,
        fire_recent: bool = False,
        supply: float | None = None,
    ) -> RunnerStep:
        """Advance by one step and return what should be done.

        `sun` is the share of full sun from PV, and `date` and `hour` the solar date and
        hour of the day, which the room needs to learn what the sun does at each hour.
        `outdoor` is the outdoor temperature. `fire` says whether the fireplace burns, and
        `fire_recent` whether it burns or burnt a short while ago. `supply` is the water
        arriving at the floor now, by which the open time is counted.
        """
        dt_s = 0.0 if self._last_step_s is None else now_s - self._last_step_s
        self._last_step_s = now_s
        writes_before = self._writes
        target_before = self.target
        changed, settling = self._follow_thermostat(now_s, reading)
        self._controller.target = self.effective_target
        paused = self.learning_paused
        self._outdoor.update(outdoor, dt_s)
        self._controller.set_device_limits(reading.min_temp, reading.max_temp, reading.setpoint_step)
        decision = self._controller.step(
            now_s,
            reading.temperature,
            water_temperature,
            sun=0.0 if hour is None else self._solar.feedforward(hour, sun),
            outdoor=self._outdoor.feedforward(),
            fire=self._fire.feedforward(fire),
            supply=supply,
            hold=paused,
        )
        self._track_heating(reading, water_temperature, 0.0 if paused else dt_s)
        self._track_recovery(decision, dt_s)
        step_s = min(dt_s, self._config.zone.max_integration_step_s)
        if self._acting is Mode.ACTIVE and decision.learning:
            self._learned_s += step_s
            # Only time when the integral could move teaches the weight, as it does the integral.
            if not fire_recent:
                self._outdoor.learn(self.target - decision.temperature, step_s, sun)
        learns = self._acting is Mode.ACTIVE and not paused
        if learns and reading.temperature is not None and decision.temperature is not None:
            # Also while the valve is closed: a room the fire overheats then should close earlier next time.
            self._fire.learn(self.target - decision.temperature, step_s, fire)
        if learns and date is not None and hour is not None:
            deviation = None if reading.temperature is None or decision.temperature is None else decision.temperature - self.target
            self._solar.add(date, hour, step_s, sun, None if fire_recent else deviation)

        problems: set[Problem] = set()
        if decision.status in (ZoneStatus.DEGRADED, ZoneStatus.HANDBACK):
            problems.add(Problem.READINGS_MISSING)
        commands: list[Command] = []
        if self._acting is not Mode.OBSERVE and reading.hvac_mode is not None and not settling:
            self._drive_thermostat(now_s, reading, decision, commands, problems)
        return RunnerStep(
            self._acting,
            decision,
            tuple(commands),
            frozenset(problems),
            self._writes,
            self._resends,
            self._writes - writes_before,
            target_before if changed else None,
        )

    def _follow_thermostat(self, now_s: float, reading: ThermostatReading) -> tuple[bool, bool]:
        """Take over a setpoint set on the thermostat itself.

        Return whether the target changed, and whether such a setpoint is still settling.
        """
        setpoint = reading.setpoint
        if setpoint is None or not self._set_by_hand(now_s, reading, setpoint):
            self._candidate = None
            return False, False
        if self._candidate is None or abs(self._candidate[0] - setpoint) >= 0.01:
            self._candidate = (setpoint, now_s)
        if now_s - self._candidate[1] < self._config.settle_s:
            return False, True
        self._candidate = None
        self._seen_setpoint = setpoint
        self._confirmed = False
        return self._set_target(setpoint), False

    def _set_by_hand(self, now_s: float, reading: ThermostatReading, setpoint: float) -> bool:
        """Return whether the thermostat holds a setpoint that someone set on it."""
        if self._acting is Mode.OBSERVE:
            # The thermostat regulates on its own, so its setpoint is the target.
            seen = self._seen_setpoint
            if seen is None or abs(setpoint - seen) < 0.01:
                self._seen_setpoint = setpoint
                return False
            return True
        commanded = self._watchdog.commanded
        if commanded is None:
            return False
        if (self._away or self._recovery_s is not None) and abs(setpoint - self._config.away_target) < 0.01:
            # Handed back while away, for want of readings. It must not become the room's own target.
            return False
        if abs(setpoint - commanded) < 0.01:
            # Read straight after a write it may be an optimistic value, so it counts only later.
            if self._watchdog.settled(now_s, self._config.confirm_after_s) and self._in_own_preset(reading):
                self._confirmed = True
            return False
        if self._uses_presets():
            # Controlling with presets the integration never leaves them itself, so a thermostat
            # out of them holds what someone set. Its own hand back writes the target, which
            # taken over changes nothing.
            return reading.preset_mode is not None and not self._in_own_preset(reading)
        if not self._confirmed:
            return False
        # A command that did not arrive, or the plain target handed back before.
        known = (self._previous_commanded, self._controller.target, self._target)
        return not any(value is not None and abs(setpoint - value) < 0.01 for value in known)

    def _uses_presets(self) -> bool:
        return self._config.presets is not None and self._acting is Mode.ACTIVE

    def _in_own_preset(self, reading: ThermostatReading) -> bool:
        presets = self._config.presets
        if not self._uses_presets() or presets is None:
            return True
        return reading.preset_mode in (presets.open, presets.closed)

    def _set_target(self, value: float) -> bool:
        config = self._config
        target = round(value / config.target_step) * config.target_step
        target = min(config.max_target, max(config.min_target, target))
        if abs(target - self.target) < 0.01:
            return False
        self.target = target
        return True

    def _track_recovery(self, decision: ZoneDecision, dt_s: float) -> None:
        """Learn again once the room is back near its target after being away."""
        if self._recovery_s is None:
            return
        self._recovery_s += dt_s
        config = self._config
        temperature = decision.temperature
        if temperature is not None and temperature >= self._target - config.recovered_within:
            self._recovery_s = None
        elif self._recovery_s >= config.max_recovery_s:
            self._recovery_s = None

    def _track_heating(self, reading: ThermostatReading, water_temperature: float | None, dt_s: float) -> None:
        is_heating = reading.is_heating
        if is_heating is not None:
            self._heating_share.update(1.0 if is_heating else 0.0, dt_s)
            self._observed_s += dt_s
        if reading.temperature is not None:
            self._last_temperature = reading.temperature
        if water_temperature is not None:
            self._last_water = water_temperature

    def _observed_integral(self) -> float | None:
        """Return the integral matching what the thermostat has been doing, if that says anything."""
        config = self._config
        share = self._heating_share.value
        temperature = self._last_temperature
        if share is None or temperature is None or self._observed_s < config.min_learning_s:
            return None
        if abs(self._target - temperature) > config.seed_max_error:
            return None
        return share * 100.0 / self._controller.gain_scale(temperature, self._last_water)

    def _drive_thermostat(
        self,
        now_s: float,
        reading: ThermostatReading,
        decision: ZoneDecision,
        commands: list[Command],
        problems: set[Problem],
    ) -> None:
        if self._acting is Mode.ACTIVE and not self._ensure_heat_mode(now_s, reading, commands, problems):
            return
        desired = self._desired_setpoint(decision)
        if desired is None:
            return
        presets = self._config.presets
        preset = None
        if presets is not None and self._acting is Mode.ACTIVE and decision.status is not ZoneStatus.HANDBACK:
            self._sync_presets(now_s, reading, presets, commands)
            preset = presets.open if decision.valve_open else presets.closed
        if desired != self._watchdog.commanded:
            if preset is not None:
                if reading.preset_mode != preset:
                    self._send_preset(commands, preset)
            elif reading.setpoint != desired:
                self._send(commands, desired)
            self._previous_commanded = self._watchdog.commanded
            self._confirmed = False
            self._watchdog.command(now_s, desired)
        else:
            verdict = self._watchdog.check(now_s, reading.setpoint, reading.is_heating, reading.temperature)
            if verdict is not WatchdogResult.OK:
                self._resends += 1
                if preset is not None:
                    self._send_preset(commands, preset)
                else:
                    self._send(commands, desired)
                self._watchdog.command(now_s, desired)
        if self._watchdog.mismatches >= self._config.watchdog.alert_after:
            problems.add(Problem.THERMOSTAT_NOT_FOLLOWING)

    def _sync_presets(
        self, now_s: float, reading: ThermostatReading, presets: PresetConfig, commands: list[Command]
    ) -> None:
        """Keep the temperatures of the presets at the open and closed setpoints of the target."""
        target = self._controller.target
        valve = self._controller.valve
        wanted = (
            (presets.open, reading.open_preset_temperature, open_setpoint(target, valve)),
            (presets.closed, reading.closed_preset_temperature, closed_setpoint(target, valve)),
        )
        for name, current, temperature in wanted:
            if current is not None and abs(current - temperature) < 0.01:
                continue
            sent = self._preset_sent.get(name)
            if sent is not None and abs(sent[0] - temperature) < 0.01 and now_s - sent[1] < self._config.heat_mode_retry_s:
                continue
            self._preset_sent[name] = (temperature, now_s)
            commands.append(Command(CommandKind.SET_PRESET_TEMPERATURE, temperature, name))
            self._writes += 1

    def _send_preset(self, commands: list[Command], preset: str) -> None:
        commands.append(Command(CommandKind.SET_PRESET, preset=preset))
        self._writes += 1

    def _ensure_heat_mode(
        self,
        now_s: float,
        reading: ThermostatReading,
        commands: list[Command],
        problems: set[Problem],
    ) -> bool:
        """Keep the thermostat switched on and heating. Return False if it cannot heat."""
        if reading.hvac_modes and "heat" not in reading.hvac_modes:
            problems.add(Problem.THERMOSTAT_CANNOT_HEAT)
            return False
        if reading.hvac_mode == "heat":
            self._heat_mode_tries = 0
            return True
        if now_s >= self._next_heat_mode_s:
            commands.append(Command(CommandKind.SET_HEAT_MODE))
            self._heat_mode_tries += 1
            self._next_heat_mode_s = now_s + self._config.heat_mode_retry_s
        if self._heat_mode_tries >= self._config.heat_mode_attempts:
            problems.add(Problem.THERMOSTAT_NOT_FOLLOWING)
        return True

    def _desired_setpoint(self, decision: ZoneDecision) -> float | None:
        if self._acting is Mode.HANDBACK or decision.status is ZoneStatus.HANDBACK:
            return self._controller.target
        if decision.status is ZoneStatus.INITIALIZING:
            return None
        return decision.setpoint

    def _send(self, commands: list[Command], setpoint: float) -> None:
        commands.append(Command(CommandKind.SET_TEMPERATURE, setpoint))
        self._writes += 1

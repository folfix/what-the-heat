"""Connects a zone runner to Home Assistant: reads states, runs the step, carries out commands."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.components.climate import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_HVAC_ACTION,
    ATTR_HVAC_MODE,
    ATTR_HVAC_MODES,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    ATTR_PRESET_MODE,
    ATTR_TARGET_TEMP_STEP,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_TEMPERATURE,
)
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from .const import (
    CONF_CLOSED_PRESET,
    CONF_CLOSED_PRESET_ENTITY,
    CONF_OPEN_PRESET,
    CONF_OPEN_PRESET_ENTITY,
    CONF_PHASE_OFFSET,
    CONF_TARGET,
    CONF_THERMOSTAT,
    DEFAULT_CLOSED_PRESET,
    DEFAULT_OPEN_PRESET,
    DEFAULT_PHASE_OFFSET,
    DEFAULT_TARGET,
    DOMAIN,
    LEGACY_SETTINGS,
    MAX_LOG_STEP_S,
    MAX_TARGET,
    MIN_TARGET,
    SAVE_INTERVAL_S,
    STORAGE_VERSION,
    TARGET_STEP,
    UPDATE_INTERVAL_S,
)
from .core.daily import DailyLog
from .core.sun import solar_time
from .core.runner import (
    Command,
    CommandKind,
    LearnedState,
    Mode,
    PresetConfig,
    Problem,
    RunnerConfig,
    RunnerStep,
    ThermostatReading,
    ZoneRunner,
)
from .core.zone import ZoneConfig
from .settings import GlobalSettings

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

LOGGER = logging.getLogger(__package__)

PROBLEM_TEXT = {
    Problem.THERMOSTAT_NOT_FOLLOWING: "The thermostat is not following commands.",
    Problem.THERMOSTAT_CANNOT_HEAT: "The thermostat cannot heat. Check its summer mode.",
    Problem.READINGS_MISSING: "Room temperature readings are missing.",
}


@dataclass(frozen=True)
class ZoneData:
    """The latest state of a room, for the entities."""

    step: RunnerStep
    reading: ThermostatReading
    water: float
    outdoor: float | None
    sun: float | None
    today: dict[str, Any] | None
    learned: LearnedState
    colder_than_usual: float | None
    fire: bool | None = None
    circuit: str | None = None  # the title of the circuit the water comes from


def merged_config(entry: ConfigEntry) -> dict[str, Any]:
    """Return the entry's settings, with options replacing the initial values.

    Settings from older versions are left out.
    """
    config = {**entry.data, **entry.options}
    for key in LEGACY_SETTINGS:
        config.pop(key, None)
    return config


def _number(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _is_available(state: State | None) -> bool:
    return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)


def available_state(hass: HomeAssistant, entity_id: str | None) -> State | None:
    """Return an entity's state, or None if it is not set, unavailable or unknown."""
    state = hass.states.get(entity_id) if entity_id else None
    return state if _is_available(state) else None


def read_number(hass: HomeAssistant, entity_id: str | None) -> float | None:
    """Return an entity's state as a number, or None."""
    state = available_state(hass, entity_id)
    return None if state is None else _number(state.state)


def is_climate(entity_id: str | None) -> bool:
    """Return whether an entity is a thermostat."""
    return entity_id is not None and entity_id.split(".", 1)[0] == CLIMATE_DOMAIN


async def async_send_command(
    hass: HomeAssistant, domain: str, service: str, entity_id: str, data: dict[str, Any] | None = None
) -> None:
    """Call a service on a device and log it.

    A failure is logged instead of raised, whatever the device's integration raises: a cloud
    integration may raise its own errors, not only Home Assistant's. Raising would fail the whole
    step, and its entities would become unavailable. The next steps see that the device did not
    change, and send the command again.
    """
    if data:
        LOGGER.info("%s: %s %s", entity_id, service, data)
    else:
        LOGGER.info("%s: %s", entity_id, service)
    try:
        await hass.services.async_call(domain, service, {ATTR_ENTITY_ID: entity_id, **(data or {})}, blocking=True)
    except (HomeAssistantError, ValueError, vol.Invalid) as err:
        LOGGER.warning("Command to %s failed: %s", entity_id, err)
    except Exception as err:  # noqa: BLE001 - errors of other integrations must not stop the step
        LOGGER.warning("Command to %s failed: %s: %s", entity_id, type(err).__name__, err)


def _learning(learned: LearnedState, integral: float, sun_reference_w: float) -> dict[str, Any]:
    """Return what a room has learned, for the daily row, so that the report shows how it changed."""
    return {
        "integral": round(integral, 2),
        "demand": None if learned.demand is None else round(learned.demand, 1),
        "sunny_days": learned.sunny_days,
        "sun_active": learned.sun_active,
        "sun_profile": [round(value, 2) for value in learned.sun_profile],
        "outdoor_weight": round(learned.outdoor_weight, 4),
        "fire_weight": round(learned.fire_weight, 2),
        "sun_reference_w": round(sun_reference_w),
    }


def read_thermostat(
    state: State | None, open_preset_temperature: float | None = None, closed_preset_temperature: float | None = None
) -> ThermostatReading:
    """Translate a climate entity's state. Everything is empty while it is unavailable."""
    if not _is_available(state):
        return ThermostatReading()
    attributes = state.attributes
    action = attributes.get(ATTR_HVAC_ACTION)
    preset = attributes.get(ATTR_PRESET_MODE)
    return ThermostatReading(
        temperature=_number(attributes.get(ATTR_CURRENT_TEMPERATURE)),
        setpoint=_number(attributes.get(ATTR_TEMPERATURE)),
        hvac_mode=state.state,
        hvac_action=None if action is None else str(action),
        hvac_modes=tuple(str(mode) for mode in attributes.get(ATTR_HVAC_MODES) or ()),
        min_temp=_number(attributes.get(ATTR_MIN_TEMP)),
        max_temp=_number(attributes.get(ATTR_MAX_TEMP)),
        setpoint_step=_number(attributes.get(ATTR_TARGET_TEMP_STEP)),
        preset_mode=None if preset is None else str(preset),
        open_preset_temperature=open_preset_temperature,
        closed_preset_temperature=closed_preset_temperature,
    )


class ZoneCoordinator(DataUpdateCoordinator[ZoneData]):
    """Runs one room every minute. Failures are logged and retried, never raised."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, settings: GlobalSettings) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_S),
        )
        self._config = merged_config(entry)
        self._global = settings
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._thermostat: str = self._config[CONF_THERMOSTAT]
        # With both preset temperature entities, presets open and close the valve.
        self._preset_entities: dict[str, str] = {}
        if self._config.get(CONF_OPEN_PRESET_ENTITY) and self._config.get(CONF_CLOSED_PRESET_ENTITY):
            self._preset_entities = {
                self._config.get(CONF_OPEN_PRESET) or DEFAULT_OPEN_PRESET: self._config[CONF_OPEN_PRESET_ENTITY],
                self._config.get(CONF_CLOSED_PRESET) or DEFAULT_CLOSED_PRESET: self._config[CONF_CLOSED_PRESET_ENTITY],
            }
        self.runner: ZoneRunner
        self.log: DailyLog
        self._last_step_s: float | None = None
        self._last_save_s = dt_util.utcnow().timestamp()
        self._notified: frozenset[Problem] = frozenset()

    async def async_load(self) -> None:
        """Restore the state saved before a restart."""
        stored = await self._store.async_load() or {}
        state = stored.get("runner", {})
        now_s = dt_util.utcnow().timestamp()
        target = state.get("target", self._config.get(CONF_TARGET, DEFAULT_TARGET))
        phase_minutes = self._config.get(CONF_PHASE_OFFSET, DEFAULT_PHASE_OFFSET)
        self.runner = ZoneRunner(
            RunnerConfig(
                zone=ZoneConfig(target=target, phase_offset_s=phase_minutes * 60.0),
                min_target=MIN_TARGET,
                max_target=MAX_TARGET,
                target_step=TARGET_STEP,
                presets=self._presets(),
            ),
            Mode(state.get("mode", Mode.ACTIVE.value)),
            integral=state.get("integral", 0.0),
            carry_s=state.get("carry_s", 0.0),
            start_s=now_s,
            heating_share=state.get("heating_share"),
            observed_s=state.get("observed_s", 0.0),
            writes=state.get("writes", 0),
            learned_s=state.get("learned_s", 0.0),
            solar=state.get("solar"),
            outdoor=state.get("outdoor"),
            fire=state.get("fire"),
            away=state.get("away", False),
            recovery_s=state.get("recovery_s"),
        )
        self.log = DailyLog(**stored.get("log", {}))

    def _presets(self) -> PresetConfig | None:
        if not self._preset_entities:
            return None
        open_preset, closed_preset = self._preset_entities
        return PresetConfig(open=open_preset, closed=closed_preset)

    def snapshot(self) -> dict[str, Any]:
        """Return everything worth keeping across a restart."""
        return {"runner": self.runner.snapshot(), "log": self.log.snapshot()}

    async def _async_update_data(self) -> ZoneData:
        now_s = dt_util.utcnow().timestamp()
        from .circuit_coordinator import circuit_of_room  # noqa: PLC0415

        temperatures = [read_number(self.hass, entity) for entity in self._preset_entities.values()] or [None, None]
        reading = read_thermostat(self.hass.states.get(self._thermostat), *temperatures)
        self.runner.set_suspended(not self._global.enabled)
        self.runner.set_away(self._global.away)
        # A room on a circuit gets the circuit's water, the others the shared setting.
        water = self._global.water_temperature
        circuit = circuit_of_room(self.hass, self.config_entry.entry_id)
        circuit_title = None
        # The water arriving now, by which the open time is counted, apart from the steady water.
        supply = None
        if circuit is not None and circuit.data is not None and circuit.data.step.water is not None:
            water = circuit.data.step.water
            circuit_title = circuit.config_entry.title
            supply = circuit.data.step.arriving
        outdoor = self._read_number(self._global.outdoor_entity)
        pv_w = self._read_power(self._global.pv_entity)
        sun = self._global.sun_share(pv_w, now_s)
        fire, fire_recent = self._global.fire_state(now_s)
        # The sun is learned by solar time, which does not jump when the clocks change.
        solar_date, solar_hour = solar_time(now_s, self.hass.config.longitude)
        step = self.runner.step(now_s, reading, water, sun, solar_date, solar_hour, outdoor, fire, fire_recent, supply)
        decision = step.decision
        LOGGER.debug(
            "%s: mode=%s status=%s room=%s filtered=%s setpoint=%s hvac=%s/%s water=%s supply=%s credit=%.2f sun=%s outdoor=%s fire=%s "
            "duty=%.1f sun_correction=%.1f outdoor_correction=%.1f fire_correction=%.1f integral=%.1f valve_open=%s "
            "requested=%s commands=%d",
            self._thermostat,
            step.mode.value,
            decision.status.value,
            reading.temperature,
            decision.temperature,
            reading.setpoint,
            reading.hvac_mode,
            reading.hvac_action,
            water,
            supply,
            decision.credit,
            sun,
            outdoor,
            fire,
            decision.duty,
            decision.sun,
            decision.outdoor,
            decision.fire,
            decision.integral,
            decision.valve_open,
            decision.setpoint,
            len(step.commands),
        )
        if step.target_before_change is not None:
            LOGGER.info(
                "%s: target %s -> %s, changed on the thermostat", self._thermostat, step.target_before_change, self.runner.target
            )
            # Saved at once, so that a restart does not lose what someone set on the wall.
            self._last_save_s = now_s
            self._store.async_delay_save(self.snapshot, 1)
        for command in step.commands:
            await self._async_execute(command)
        dt_s = 0.0 if self._last_step_s is None else min(now_s - self._last_step_s, MAX_LOG_STEP_S)
        self._last_step_s = now_s
        learned = self.runner.learned()
        self.log.add(
            dt_util.now().date().isoformat(),
            dt_s,
            target=self.runner.effective_target,
            temperature=reading.temperature,
            is_heating=reading.is_heating,
            is_active=step.mode is Mode.ACTIVE,
            outdoor=outdoor,
            water=water,
            writes=step.new_writes,
            pv_w=pv_w,
            sun_correction=None if sun is None else decision.sun,
            outdoor_correction=None if outdoor is None else decision.outdoor,
            learning=_learning(learned, decision.integral, self._global.sun_reference_w),
            fire=fire,
            fire_correction=None if fire is None else decision.fire,
        )
        self._update_notification(step.problems)
        # A delayed save restarts its timer on each call, so it is only called when due.
        if now_s - self._last_save_s >= SAVE_INTERVAL_S:
            self._last_save_s = now_s
            self._store.async_delay_save(self.snapshot, 1)
        return ZoneData(
            step,
            reading,
            water,
            outdoor,
            sun,
            self.log.today,
            learned,
            self.runner.colder_than_usual,
            fire,
            circuit_title,
        )

    def _read_number(self, entity_id: str | None) -> float | None:
        return read_number(self.hass, entity_id)

    def _read_power(self, entity_id: str | None) -> float | None:
        """Return the power in watts, whatever unit the sensor reports it in."""
        state = available_state(self.hass, entity_id)
        value = None if state is None else _number(state.state)
        unit = None if state is None else state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if value is None or unit in (None, UnitOfPower.WATT):
            return value
        try:
            return PowerConverter.convert(value, unit, UnitOfPower.WATT)
        except HomeAssistantError:
            return None

    async def _async_execute(self, command: Command) -> None:
        domain, entity_id = CLIMATE_DOMAIN, self._thermostat
        if command.kind is CommandKind.SET_TEMPERATURE:
            service = SERVICE_SET_TEMPERATURE
            data: dict[str, Any] = {ATTR_TEMPERATURE: command.temperature}
        elif command.kind is CommandKind.SET_PRESET:
            service = SERVICE_SET_PRESET_MODE
            data = {ATTR_PRESET_MODE: command.preset}
        elif command.kind is CommandKind.SET_PRESET_TEMPERATURE:
            entity_id = self._preset_entities[command.preset]
            domain = entity_id.split(".", 1)[0]
            service, data = "set_value", {"value": command.temperature}
        else:
            service = SERVICE_SET_HVAC_MODE
            data = {ATTR_HVAC_MODE: "heat"}
        # If the command fails, the watchdog sees that the thermostat did not change, and sends it again.
        await async_send_command(self.hass, domain, service, entity_id, data)

    def _update_notification(self, problems: frozenset[Problem]) -> None:
        if problems == self._notified:
            return
        self._notified = problems
        notification_id = f"{DOMAIN}_{self.config_entry.entry_id}"
        if not problems:
            LOGGER.info("%s: no more problems", self._thermostat)
            persistent_notification.async_dismiss(self.hass, notification_id)
            return
        LOGGER.warning("%s: problems: %s", self._thermostat, sorted(problem.value for problem in problems))
        persistent_notification.async_create(
            self.hass,
            "\n".join(PROBLEM_TEXT[problem] for problem in sorted(problems, key=lambda item: item.value)),
            title=f"What the Heat: {self.config_entry.title}",
            notification_id=notification_id,
        )

    async def async_set_mode(self, mode: Mode) -> None:
        """Change who is in charge of the thermostat, and act on it right away."""
        LOGGER.info("%s: mode %s -> %s", self._thermostat, self.runner.mode.value, mode.value)
        if self.runner.mode is Mode.ACTIVE and mode is Mode.OBSERVE:
            # Observe mode writes nothing, so the thermostat would stay on its band setpoint.
            await self._async_execute(Command(CommandKind.SET_TEMPERATURE, self.runner.target))
        self.runner.set_mode(mode)
        await self._async_apply_change()

    async def async_set_target(self, target: float) -> None:
        """Change the target temperature, and act on it right away."""
        LOGGER.info("%s: target %s -> %s", self._thermostat, self.runner.target, target)
        self.runner.target = target
        await self._async_apply_change()

    async def async_reset_learning(self) -> None:
        """Forget what the room has learned, and act on it right away."""
        LOGGER.info("%s: learning reset", self._thermostat)
        self.runner.reset_learning()
        await self._async_apply_change()

    async def _async_apply_change(self) -> None:
        await self.async_refresh()
        await self._store.async_save(self.snapshot())

    async def async_release(self) -> None:
        """Stop controlling the thermostat, leaving it with the plain target."""
        if self.runner.mode is Mode.ACTIVE and not self.runner.suspended:
            await self._async_execute(Command(CommandKind.SET_TEMPERATURE, self.runner.target))
        await self._store.async_save(self.snapshot())
        persistent_notification.async_dismiss(self.hass, f"{DOMAIN}_{self.config_entry.entry_id}")

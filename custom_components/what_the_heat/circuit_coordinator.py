"""Connects a circuit runner to Home Assistant: the mixing valve's sensor and setpoint, and its rooms.

The setpoint is a number entity or a thermostat's target temperature, and the switch a switch
or a thermostat's heat and off modes, so that one thermostat entity can stand for the circuit.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components import persistent_notification
from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_TEMPERATURE,
    HVACMode,
)
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_TEMPERATURE, SERVICE_TURN_OFF, SERVICE_TURN_ON, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_LOWER_DUTY,
    CONF_MAX_SETPOINT,
    CONF_MIN_SETPOINT,
    CONF_RAISES_WATER,
    CONF_ROOMS,
    CONF_SETPOINT_ENTITY,
    CONF_SUPPLY_ENTITY,
    CONF_SUPPLY_OFFSET,
    CONF_SWITCH_ENTITY,
    CONF_VALVE_OPENING_ENTITY,
    DEFAULT_LOWER_DUTY,
    DEFAULT_MIN_SETPOINT,
    DEFAULT_RAISES_WATER,
    DOMAIN,
    MAX_LOWER_DUTY,
    DEFAULT_MAX_WATER_TEMPERATURE,
    MAX_WATER_TEMPERATURE,
    SAVE_INTERVAL_S,
    STORAGE_VERSION,
    UPDATE_INTERVAL_S,
    is_circuit_entry,
    is_room_entry,
)
from .coordinator import async_send_command, available_state, is_climate, merged_config, read_number
from .core.circuit import NOT_FOLLOWING, READINGS_MISSING, CircuitConfig, CircuitRunner, CircuitStep, RoomDemand
from .core.runner import Mode
from .core.zone import ZoneStatus
from .settings import GlobalSettings

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

LOGGER = logging.getLogger(__package__)


@dataclass(frozen=True)
class CircuitData:
    """The latest state of a circuit, for the entities and the rooms on it."""

    step: CircuitStep
    supply: float | None  # the latest measurement, unsmoothed and uncorrected, as the sensor reads
    rooms: tuple[str, ...]  # the configuration entries of the rooms on the circuit
    room_devices: tuple[str, ...]  # their devices, for the sidebar page


def circuit_rooms(entry: ConfigEntry) -> list[str]:
    """Return the configuration entries of the rooms on a circuit."""
    return list(merged_config(entry).get(CONF_ROOMS) or [])


def circuit_of_room(hass: HomeAssistant, room_entry_id: str) -> CircuitCoordinator | None:
    """Return the running circuit a room is on, if any."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if is_circuit_entry(entry) and entry.state is ConfigEntryState.LOADED and room_entry_id in circuit_rooms(entry):
            return entry.runtime_data
    return None


def running_circuits(hass: HomeAssistant) -> list[CircuitCoordinator]:
    """Return the circuits that are running."""
    return [
        entry.runtime_data
        for entry in hass.config_entries.async_entries(DOMAIN)
        if is_circuit_entry(entry) and entry.state is ConfigEntryState.LOADED
    ]


class CircuitCoordinator(DataUpdateCoordinator[CircuitData]):
    """Runs one circuit every minute. Failures are logged and retried, never raised."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, settings: GlobalSettings) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_S),
        )
        config = merged_config(entry)
        self._supply_entity: str = config[CONF_SUPPLY_ENTITY]
        self._setpoint_entity: str | None = config.get(CONF_SETPOINT_ENTITY) or None
        self._switch_entity: str | None = config.get(CONF_SWITCH_ENTITY) or None
        self._opening_entity: str | None = config.get(CONF_VALVE_OPENING_ENTITY) or None
        self._rooms = tuple(config.get(CONF_ROOMS) or [])
        self._settings = settings
        highest = min(float(config.get(CONF_MAX_SETPOINT) or DEFAULT_MAX_WATER_TEMPERATURE), MAX_WATER_TEMPERATURE)
        lowest = min(float(config.get(CONF_MIN_SETPOINT) or DEFAULT_MIN_SETPOINT), highest)
        self.circuit_config = CircuitConfig(
            min_setpoint=lowest,
            max_setpoint=highest,
            supply_offset=float(config.get(CONF_SUPPLY_OFFSET) or 0.0),
            lower_duty=min(MAX_LOWER_DUTY, float(config.get(CONF_LOWER_DUTY) or DEFAULT_LOWER_DUTY)),
        )
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self.runner: CircuitRunner
        self._last_save_s = dt_util.utcnow().timestamp()
        self._notified: tuple[frozenset[str], tuple[str, ...]] = (frozenset(), ())

    async def async_load(self) -> None:
        """Restore the state saved before a restart."""
        stored = (await self._store.async_load() or {}).get("runner", {})
        self.runner = CircuitRunner(
            self.circuit_config,
            Mode(stored.get("mode", Mode.ACTIVE.value)),
            setpoint=stored.get("setpoint"),
            writes=stored.get("writes", 0),
            offset=stored.get("offset", 0.0),
            learned=stored.get("learned"),
            start=stored.get("start"),
            learned_s=stored.get("learned_s", 0.0),
            raise_s=stored.get("raise_s", 0.0),
            lower_s=stored.get("lower_s", 0.0),
        )

    def snapshot(self) -> dict[str, Any]:
        """Return everything worth keeping across a restart."""
        return {"runner": self.runner.snapshot()}

    def _demands(self) -> list[RoomDemand]:
        demands = []
        for entry_id in self._rooms:
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if entry is None or not is_room_entry(entry) or entry.state is not ConfigEntryState.LOADED:
                continue
            data = entry.runtime_data.data
            if data is None or data.step.mode is Mode.HANDBACK:
                continue
            decision = data.step.decision
            if decision.status is not ZoneStatus.NORMAL or decision.temperature is None:
                continue
            raises_water = bool(merged_config(entry).get(CONF_RAISES_WATER, DEFAULT_RAISES_WATER))
            target = entry.runtime_data.runner.effective_target
            demands.append(RoomDemand(entry.title, decision.duty, target - decision.temperature, raises_water))
        return demands

    def _heating(self) -> list[bool | None]:
        """Return whether each room heats, or is about to. A room not running counts as unknown.

        A room whose valve the controller has just asked to open counts too, so that the
        circuit does not stop while one room closes and another one's thermostat has yet to
        follow its command.
        """
        heating: list[bool | None] = []
        for entry_id in self._rooms:
            entry = self.hass.config_entries.async_get_entry(entry_id)
            data = entry.runtime_data.data if entry is not None and entry.state is ConfigEntryState.LOADED else None
            if data is None or data.reading.is_heating is None:
                heating.append(None)
                continue
            opening = data.step.mode is Mode.ACTIVE and data.step.decision.valve_open
            heating.append(data.reading.is_heating or opening)
        return heating

    def _switch_on(self) -> bool | None:
        state = available_state(self.hass, self._switch_entity)
        if state is None:
            return None
        if is_climate(self._switch_entity):
            return state.state != HVACMode.OFF
        return state.state == STATE_ON

    def _valve(self) -> tuple[float | None, float | None, float | None]:
        """Return the mixing valve's setpoint and the lowest and highest it takes, each None while unknown."""
        state = available_state(self.hass, self._setpoint_entity)
        if state is None:
            return None, None, None
        attributes = state.attributes
        if is_climate(self._setpoint_entity):
            return (
                _float(attributes.get(ATTR_TEMPERATURE)),
                _float(attributes.get(ATTR_MIN_TEMP)),
                _float(attributes.get(ATTR_MAX_TEMP)),
            )
        return read_number(self.hass, self._setpoint_entity), _float(attributes.get("min")), _float(attributes.get("max"))

    def _without_state(self, *entities: str | None) -> tuple[str, ...]:
        """Return which of the entities give no reading now, each once."""
        return tuple(
            entity_id for entity_id in dict.fromkeys(entities) if entity_id and available_state(self.hass, entity_id) is None
        )

    def _room_devices(self) -> tuple[str, ...]:
        registry = dr.async_get(self.hass)
        return tuple(
            device.id for entry_id in self._rooms for device in dr.async_entries_for_config_entry(registry, entry_id)
        )

    async def _async_update_data(self) -> CircuitData:
        now_s = dt_util.utcnow().timestamp()
        supply = read_number(self.hass, self._supply_entity)
        self.runner.set_suspended(not self._settings.enabled)
        actual, device_min, device_max = self._valve()
        step = self.runner.step(
            now_s,
            self._demands(),
            supply,
            actual,
            device_min=device_min,
            device_max=device_max,
            heating=self._heating(),
            switch_on=self._switch_on(),
            disturbed=self._settings.heat_source_disturbed,
            # The highest water temperature of the shared settings applies at once when it changes.
            max_water=min(self._settings.max_water, MAX_WATER_TEMPERATURE),
            valve_opening=read_number(self.hass, self._opening_entity),
            reference=self._settings.heat_pump_reference,
            # One thermostat entity may stand for both the setpoint and the switch.
            unavailable=self._without_state(self._setpoint_entity, self._switch_entity),
            silent=self._without_state(self._supply_entity, self._opening_entity),
        )
        LOGGER.debug(
            "%s: mode=%s status=%s supply=%s offset=%s water=%s actual=%s setpoint=%s highest=%s (%s) below=%s "
            "command=%s wants_on=%s switch=%s",
            self._supply_entity,
            step.mode.value,
            step.status.value,
            supply,
            step.offset,
            step.water,
            actual,
            step.setpoint,
            step.highest_duty,
            step.neediest,
            step.below,
            step.command,
            step.wants_on,
            step.switch_command,
        )
        if step.command is not None and self._setpoint_entity is not None:
            await self._async_write(step.command)
        if step.switch_command is not None:
            await self._async_switch(step.switch_command)
        self._update_notification(step)
        if now_s - self._last_save_s >= SAVE_INTERVAL_S:
            self._last_save_s = now_s
            self._store.async_delay_save(self.snapshot, 1)
        return CircuitData(step, supply, self._rooms, self._room_devices())

    async def _async_write(self, value: float) -> None:
        entity_id = self._setpoint_entity
        assert entity_id is not None
        # If the command fails, the next steps see that the valve did not change, and send it again.
        if is_climate(entity_id):
            await async_send_command(self.hass, CLIMATE_DOMAIN, SERVICE_SET_TEMPERATURE, entity_id, {ATTR_TEMPERATURE: value})
        else:
            await async_send_command(self.hass, entity_id.split(".", 1)[0], "set_value", entity_id, {"value": value})

    async def _async_switch(self, on: bool) -> None:
        entity_id = self._switch_entity
        assert entity_id is not None
        # If the command fails, the next steps see that the switch did not change, and send it again.
        if is_climate(entity_id):
            mode = HVACMode.HEAT if on else HVACMode.OFF
            await async_send_command(self.hass, CLIMATE_DOMAIN, SERVICE_SET_HVAC_MODE, entity_id, {ATTR_HVAC_MODE: mode})
        else:
            service = SERVICE_TURN_ON if on else SERVICE_TURN_OFF
            await async_send_command(self.hass, entity_id.split(".", 1)[0], service, entity_id)

    def _update_notification(self, step: CircuitStep) -> None:
        notified = (step.problems, step.missing)
        if notified == self._notified:
            return
        self._notified = notified
        notification_id = f"{DOMAIN}_{self.config_entry.entry_id}"
        if not step.problems:
            persistent_notification.async_dismiss(self.hass, notification_id)
            return
        lines = []
        if NOT_FOLLOWING in step.problems:
            LOGGER.warning("%s does not take the setpoint", self._setpoint_entity)
            lines.append("The mixing valve is not taking the setpoint, or the circuit is not switching.")
        if READINGS_MISSING in step.problems:
            LOGGER.warning("%s: unavailable: %s", self.config_entry.title, ", ".join(step.missing))
            lines.append(
                f"No readings from {', '.join(step.missing)}. The mixing valve keeps the setpoint it was last given."
            )
        persistent_notification.async_create(
            self.hass,
            "\n".join(lines),
            title=f"What the Heat: {self.config_entry.title}",
            notification_id=notification_id,
        )

    async def async_set_mode(self, mode: Mode) -> None:
        """Change who is in charge of the mixing valve, and act on it right away."""
        LOGGER.info("%s: mode %s -> %s", self.config_entry.title, self.runner.mode.value, mode.value)
        self.runner.set_mode(mode)
        await self.async_refresh()
        await self._store.async_save(self.snapshot())

    async def async_release(self) -> None:
        """Stop controlling the mixing valve, which keeps its setpoint, and leave the circuit switched on."""
        await self._store.async_save(self.snapshot())
        if self._switch_on() is False and self.runner.mode is not Mode.OBSERVE and not self.runner.suspended:
            await self._async_switch(True)
        persistent_notification.async_dismiss(self.hass, f"{DOMAIN}_{self.config_entry.entry_id}")


def _float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None

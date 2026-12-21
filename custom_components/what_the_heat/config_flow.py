"""Adds the shared settings, the rooms and the circuits, and changes them later."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.climate import ATTR_HVAC_MODES, ClimateEntityFeature, HVACMode
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import ATTR_SUPPORTED_FEATURES, CONF_NAME, PERCENTAGE, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
)

from .const import (
    CONF_BUFFER_ENTITY,
    CONF_BUFFER_OFFSET,
    CONF_CLOSED_PRESET,
    CONF_CLOSED_PRESET_ENTITY,
    CONF_COMPRESSOR_ENTITY,
    CONF_CYCLE_BAND,
    CONF_DEFROST_ENTITY,
    CONF_ELECTRICITY_ENTITY,
    CONF_FIREPLACE_ENTITY,
    CONF_FIREPLACE_OFFSET,
    CONF_FIREPLACE_PUMP_ENTITY,
    CONF_HEAT_ENTITY,
    CONF_HEAT_PUMP_ENTITY,
    CONF_HOT_WATER_ENTITY,
    CONF_KIND,
    CONF_LOWER_DUTY,
    CONF_MAX_SETPOINT,
    CONF_MAX_WATER,
    CONF_MIN_SETPOINT,
    CONF_OPEN_PRESET,
    CONF_OPEN_PRESET_ENTITY,
    CONF_OUTDOOR_ENTITY,
    CONF_PHASE_OFFSET,
    CONF_PV_ENTITY,
    CONF_RAISES_WATER,
    CONF_REPORT_ENTITIES,
    CONF_ROOMS,
    CONF_SETPOINT_ENTITY,
    CONF_SUPPLY_ENTITY,
    CONF_SUPPLY_OFFSET,
    CONF_SWITCH_ENTITY,
    CONF_TARGET,
    CONF_VALVE_OPENING_ENTITY,
    CONF_THERMOSTAT,
    DEFAULT_CLOSED_PRESET,
    DEFAULT_CYCLE_BAND,
    DEFAULT_MIN_SETPOINT,
    DEFAULT_OPEN_PRESET,
    DEFAULT_LOWER_DUTY,
    DEFAULT_PHASE_OFFSET,
    DEFAULT_RAISES_WATER,
    DEFAULT_TARGET,
    DOMAIN,
    KIND_CIRCUIT,
    MAX_CYCLE_BAND,
    MAX_TARGET,
    MAX_LOWER_DUTY,
    MAX_SENSOR_OFFSET,
    DEFAULT_MAX_WATER_TEMPERATURE,
    MAX_WATER_TEMPERATURE,
    MIN_CYCLE_BAND,
    MIN_LOWER_DUTY,
    MIN_TARGET,
    MIN_WATER_TEMPERATURE,
    ROOM_ENTITY_KEYS,
    SETTINGS_ID,
    SETTINGS_TITLE,
    TARGET_STEP,
    is_circuit_entry,
    is_room_entry,
    is_settings_entry,
)
from .coordinator import available_state, is_climate, merged_config


def _water() -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=MIN_WATER_TEMPERATURE,
            max=MAX_WATER_TEMPERATURE,
            step=1,
            mode=NumberSelectorMode.BOX,
            unit_of_measurement=UnitOfTemperature.CELSIUS,
        )
    )


_ENERGY_COUNTER = EntitySelector(EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.ENERGY))
_TEMPERATURE_SENSOR = EntitySelector(EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.TEMPERATURE))


def _offset() -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=-MAX_SENSOR_OFFSET,
            max=MAX_SENSOR_OFFSET,
            step=0.1,
            mode=NumberSelectorMode.BOX,
            unit_of_measurement=UnitOfTemperature.KELVIN,
        )
    )


SHARED_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_OUTDOOR_ENTITY): _TEMPERATURE_SENSOR,
        vol.Optional(CONF_PV_ENTITY): EntitySelector(EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.POWER)),
        vol.Optional(CONF_HEAT_PUMP_ENTITY): EntitySelector(EntitySelectorConfig(domain=CLIMATE_DOMAIN)),
        vol.Optional(CONF_MAX_WATER, default=DEFAULT_MAX_WATER_TEMPERATURE): _water(),
        vol.Optional(CONF_BUFFER_ENTITY): _TEMPERATURE_SENSOR,
        vol.Optional(CONF_BUFFER_OFFSET): _offset(),
        vol.Optional(CONF_HOT_WATER_ENTITY): EntitySelector(EntitySelectorConfig(domain=["sensor", BINARY_SENSOR_DOMAIN])),
        vol.Optional(CONF_DEFROST_ENTITY): EntitySelector(EntitySelectorConfig(domain=BINARY_SENSOR_DOMAIN)),
        vol.Optional(CONF_COMPRESSOR_ENTITY): EntitySelector(EntitySelectorConfig(domain=["sensor", BINARY_SENSOR_DOMAIN])),
        vol.Optional(CONF_CYCLE_BAND, default=DEFAULT_CYCLE_BAND): NumberSelector(
            NumberSelectorConfig(
                min=MIN_CYCLE_BAND,
                max=MAX_CYCLE_BAND,
                step=0.5,
                mode=NumberSelectorMode.BOX,
                unit_of_measurement=UnitOfTemperature.KELVIN,
            )
        ),
        vol.Optional(CONF_ELECTRICITY_ENTITY): _ENERGY_COUNTER,
        vol.Optional(CONF_HEAT_ENTITY): _ENERGY_COUNTER,
        vol.Optional(CONF_FIREPLACE_ENTITY): _TEMPERATURE_SENSOR,
        vol.Optional(CONF_FIREPLACE_OFFSET): _offset(),
        vol.Optional(CONF_FIREPLACE_PUMP_ENTITY): EntitySelector(
            EntitySelectorConfig(domain=[BINARY_SENSOR_DOMAIN, "switch"])
        ),
        vol.Optional(CONF_REPORT_ENTITIES): EntitySelector(EntitySelectorConfig(multiple=True)),
    }
)
ROOM_FIELDS = {
    vol.Required(CONF_PHASE_OFFSET, default=DEFAULT_PHASE_OFFSET): NumberSelector(
        NumberSelectorConfig(
            min=0,
            max=180,
            step=1,
            mode=NumberSelectorMode.BOX,
            unit_of_measurement=UnitOfTime.MINUTES,
        )
    ),
    vol.Required(CONF_RAISES_WATER, default=DEFAULT_RAISES_WATER): BooleanSelector(),
}
USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): TextSelector(),
        vol.Required(CONF_THERMOSTAT): EntitySelector(EntitySelectorConfig(domain=CLIMATE_DOMAIN)),
        vol.Required(CONF_TARGET, default=DEFAULT_TARGET): NumberSelector(
            NumberSelectorConfig(
                min=MIN_TARGET,
                max=MAX_TARGET,
                step=TARGET_STEP,
                mode=NumberSelectorMode.BOX,
                unit_of_measurement=UnitOfTemperature.CELSIUS,
            )
        ),
        **ROOM_FIELDS,
    }
)
_PRESET_TEMPERATURE = EntitySelector(EntitySelectorConfig(domain=["number", "input_number"]))
PRESET_FIELDS = {
    vol.Optional(CONF_OPEN_PRESET_ENTITY): _PRESET_TEMPERATURE,
    vol.Optional(CONF_CLOSED_PRESET_ENTITY): _PRESET_TEMPERATURE,
    vol.Required(CONF_OPEN_PRESET, default=DEFAULT_OPEN_PRESET): TextSelector(),
    vol.Required(CONF_CLOSED_PRESET, default=DEFAULT_CLOSED_PRESET): TextSelector(),
}
PRESETS_SCHEMA = vol.Schema(PRESET_FIELDS)
ROOM_OPTIONS_SCHEMA = vol.Schema({**ROOM_FIELDS, **PRESET_FIELDS})
# The entities a Meross LAN thermostat has for the temperatures of its comfort and sleep presets.
_PRESET_KEYS = {"temperature_comfort": CONF_OPEN_PRESET_ENTITY, "temperature_sleep": CONF_CLOSED_PRESET_ENTITY}


def _found_presets(hass: HomeAssistant, thermostat: str) -> dict[str, str]:
    """Return the preset temperature entities found on the thermostat's device, as suggestions."""
    registry = er.async_get(hass)
    entry = registry.async_get(thermostat)
    if entry is None or entry.device_id is None:
        return {}
    return {
        _PRESET_KEYS[item.translation_key]: item.entity_id
        for item in er.async_entries_for_device(registry, entry.device_id)
        if item.domain == "number" and item.translation_key in _PRESET_KEYS
    }


def _has_presets(hass: HomeAssistant, thermostat: str) -> bool:
    state = hass.states.get(thermostat)
    return state is not None and bool(state.attributes.get("preset_modes"))


def _circuit_fields(hass: HomeAssistant) -> dict[Any, Any]:
    """Return the circuit settings, offering the rooms that exist now."""
    rooms = [
        SelectOptionDict(value=entry.entry_id, label=entry.title)
        for entry in sorted(hass.config_entries.async_entries(DOMAIN), key=lambda item: item.title)
        if is_room_entry(entry)
    ]
    return {
        vol.Required(CONF_SUPPLY_ENTITY): _TEMPERATURE_SENSOR,
        vol.Optional(CONF_SUPPLY_OFFSET): _offset(),
        vol.Optional(CONF_VALVE_OPENING_ENTITY): EntitySelector(EntitySelectorConfig(domain=["sensor", "number"])),
        vol.Optional(CONF_SETPOINT_ENTITY): EntitySelector(
            EntitySelectorConfig(domain=["number", "input_number", CLIMATE_DOMAIN])
        ),
        vol.Optional(CONF_SWITCH_ENTITY): EntitySelector(EntitySelectorConfig(domain=["switch", "input_boolean", CLIMATE_DOMAIN])),
        vol.Required(CONF_MIN_SETPOINT, default=DEFAULT_MIN_SETPOINT): _water(),
        vol.Required(CONF_MAX_SETPOINT, default=DEFAULT_MAX_WATER_TEMPERATURE): _water(),
        vol.Required(CONF_LOWER_DUTY, default=DEFAULT_LOWER_DUTY): NumberSelector(
            NumberSelectorConfig(
                min=MIN_LOWER_DUTY, max=MAX_LOWER_DUTY, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement=PERCENTAGE
            )
        ),
        vol.Optional(CONF_ROOMS, default=[]): SelectSelector(SelectSelectorConfig(options=rooms, multiple=True)),
    }


def _circuit_errors(hass: HomeAssistant, user_input: dict[str, Any]) -> dict[str, str]:
    """Check the limits, and that a thermostat chosen for the valve or the switch can do the job.

    A thermostat that is not available now cannot be checked, and is taken as it is.
    """
    errors: dict[str, str] = {}
    if user_input[CONF_MIN_SETPOINT] > user_input[CONF_MAX_SETPOINT]:
        errors[CONF_MIN_SETPOINT] = "min_above_max"
    setpoint = user_input.get(CONF_SETPOINT_ENTITY)
    state = available_state(hass, setpoint) if is_climate(setpoint) else None
    if state is not None and not state.attributes.get(ATTR_SUPPORTED_FEATURES, 0) & ClimateEntityFeature.TARGET_TEMPERATURE:
        errors[CONF_SETPOINT_ENTITY] = "no_target_temperature"
    switch = user_input.get(CONF_SWITCH_ENTITY)
    state = available_state(hass, switch) if is_climate(switch) else None
    if state is not None and not {HVACMode.HEAT, HVACMode.OFF} <= set(state.attributes.get(ATTR_HVAC_MODES) or []):
        errors[CONF_SWITCH_ENTITY] = "no_heat_and_off"
    return errors


def _move_rooms(hass: HomeAssistant, rooms: list[str], keep: str | None) -> None:
    """Take rooms off every other circuit, since a room is on one circuit only."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if not is_circuit_entry(entry) or entry.entry_id == keep:
            continue
        current = list(merged_config(entry).get(CONF_ROOMS) or [])
        remaining = [room for room in current if room not in rooms]
        if remaining != current:
            hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_ROOMS: remaining})


class WhatTheHeatConfigFlow(ConfigFlow, domain=DOMAIN):
    """Asks for the shared settings the first time, and then adds one room or one circuit each time.

    A thermostat can belong to only one room, and a room to only one circuit.
    """

    VERSION = 1

    def __init__(self) -> None:
        self._room: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the shared settings while there are none, and otherwise what to add."""
        if not any(is_settings_entry(entry) for entry in self._async_current_entries()):
            return await self.async_step_settings()
        return self.async_show_menu(step_id="user", menu_options=["room", "circuit"])

    async def async_step_room(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the room's settings."""
        if user_input is None:
            return self.async_show_form(step_id="room", data_schema=USER_SCHEMA)
        registered = er.async_get(self.hass).async_get(user_input[CONF_THERMOSTAT])
        if registered is not None and registered.platform == DOMAIN:
            # A room's own thermostat entity would make the room control itself.
            return self.async_show_form(
                step_id="room",
                data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
                errors={CONF_THERMOSTAT: "own_entity"},
            )
        await self.async_set_unique_id(user_input[CONF_THERMOSTAT])
        self._abort_if_unique_id_configured()
        self._room = user_input
        if _has_presets(self.hass, user_input[CONF_THERMOSTAT]):
            return await self.async_step_presets()
        return self.async_create_entry(title=user_input[CONF_NAME], data=user_input)

    async def async_step_presets(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask which presets of the thermostat open and close the valve, if any."""
        if user_input is None:
            found = _found_presets(self.hass, self._room[CONF_THERMOSTAT])
            return self.async_show_form(
                step_id="presets", data_schema=self.add_suggested_values_to_schema(PRESETS_SCHEMA, found)
            )
        return self.async_create_entry(title=self._room[CONF_NAME], data={**self._room, **user_input})

    async def async_step_circuit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the circuit's mixing valve and its rooms."""
        schema = vol.Schema({vol.Required(CONF_NAME): TextSelector(), **_circuit_fields(self.hass)})
        errors = {} if user_input is None else _circuit_errors(self.hass, user_input)
        if user_input is None or errors:
            return self.async_show_form(
                step_id="circuit",
                data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
                errors=errors,
            )
        await self.async_set_unique_id(f"{KIND_CIRCUIT}:{user_input[CONF_SUPPLY_ENTITY]}")
        self._abort_if_unique_id_configured(error="circuit_exists")
        _move_rooms(self.hass, user_input.get(CONF_ROOMS) or [], None)
        name = user_input.pop(CONF_NAME)
        return self.async_create_entry(title=name, data={CONF_KIND: KIND_CIRCUIT}, options=user_input)

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the sensors shared by all rooms."""
        if user_input is None:
            return self.async_show_form(step_id="settings", data_schema=SHARED_SCHEMA)
        await self.async_set_unique_id(SETTINGS_ID)
        self._abort_if_unique_id_configured(error="settings_exist")
        return self.async_create_entry(title=SETTINGS_TITLE, data={}, options=user_input)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the settings form of a room, a circuit or the shared settings."""
        if is_settings_entry(config_entry):
            return SharedSettingsOptionsFlow()
        if is_circuit_entry(config_entry):
            return CircuitOptionsFlow()
        return RoomOptionsFlow()


class RoomOptionsFlow(OptionsFlow):
    """Changes the settings of a room. The target has its own entity, and the circuit chooses its rooms."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the settings. Preset entities left empty are removed."""
        if user_input is not None:
            # Set to None, since a value from the first setup would otherwise remain.
            return self.async_create_entry(data={**dict.fromkeys(ROOM_ENTITY_KEYS), **user_input})
        config = merged_config(self.config_entry)
        if not any(config.get(key) for key in ROOM_ENTITY_KEYS):
            config = {**_found_presets(self.hass, config[CONF_THERMOSTAT]), **config}
            config = {key: value for key, value in config.items() if value is not None}
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(ROOM_OPTIONS_SCHEMA, config),
        )


class CircuitOptionsFlow(OptionsFlow):
    """Changes a circuit: its mixing valve, its limits and its rooms."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the circuit settings."""
        return await self.async_step_circuit()

    async def async_step_circuit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the settings. A room chosen here leaves any other circuit."""
        schema = vol.Schema(_circuit_fields(self.hass))
        errors = {} if user_input is None else _circuit_errors(self.hass, user_input)
        if user_input is not None and not errors:
            _move_rooms(self.hass, user_input.get(CONF_ROOMS) or [], self.config_entry.entry_id)
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="circuit",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or merged_config(self.config_entry)),
            errors=errors,
        )


class SharedSettingsOptionsFlow(OptionsFlow):
    """Changes the settings shared by all rooms."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the shared settings."""
        return await self.async_step_settings()

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the shared sensors. A sensor left empty is removed."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(SHARED_SCHEMA, self.config_entry.options),
        )

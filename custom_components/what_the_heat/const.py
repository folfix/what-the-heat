"""Constants for the what-the-heat integration."""

from __future__ import annotations

from typing import Any

DOMAIN = "what_the_heat"
VERSION = "0.24.0"
PLATFORMS = ["binary_sensor", "button", "climate", "number", "select", "sensor", "switch"]
# A circuit has fewer entities than a room, and the shared settings add the control switch.
CIRCUIT_PLATFORMS = ["binary_sensor", "select", "sensor"]
SHARED_PLATFORMS = ["binary_sensor", "select", "sensor", "switch"]
# The device of the shared settings, with the heat source and the control switch.
SHARED_DEVICE_NAME = "What the Heat"

CONF_THERMOSTAT = "thermostat"
CONF_TARGET = "target"
CONF_PHASE_OFFSET = "phase_offset"
# Off: the room's shortfall never makes its circuit's water warmer, nor holds it up.
CONF_RAISES_WATER = "raises_water"
# The thermostat's presets that open and close the valve, and the entities holding their temperatures.
CONF_OPEN_PRESET = "open_preset"
CONF_CLOSED_PRESET = "closed_preset"
CONF_OPEN_PRESET_ENTITY = "open_preset_entity"
CONF_CLOSED_PRESET_ENTITY = "closed_preset_entity"
DEFAULT_OPEN_PRESET = "comfort"
DEFAULT_CLOSED_PRESET = "sleep"
ROOM_ENTITY_KEYS = (CONF_OPEN_PRESET_ENTITY, CONF_CLOSED_PRESET_ENTITY)
# Shared by all rooms: the water temperature on the sidebar page, the sensors in the
# integration's own settings entry.
CONF_WATER_TEMPERATURE = "water_temperature"
CONF_OUTDOOR_ENTITY = "outdoor_entity"
CONF_PV_ENTITY = "pv_entity"
# Any other entities whose history the full report should hold, such as window sensors.
CONF_REPORT_ENTITIES = "report_entities"
# The heat source, in the shared settings: the buffer, the heat pump and a fireplace.
CONF_BUFFER_ENTITY = "buffer_top_entity"
CONF_HEAT_PUMP_ENTITY = "heat_pump_entity"
CONF_HOT_WATER_ENTITY = "hot_water_entity"
CONF_DEFROST_ENTITY = "defrost_entity"
CONF_FIREPLACE_ENTITY = "fireplace_entity"
CONF_FIREPLACE_PUMP_ENTITY = "fireplace_pump_entity"
CONF_MAX_WATER = "max_water_temperature"
# Longer cycles and their measurements: whether the compressor runs, the heat pump's own
# counters of electricity and heat, and how far its water may cool during a rest.
CONF_COMPRESSOR_ENTITY = "compressor_entity"
CONF_ELECTRICITY_ENTITY = "electricity_entity"
CONF_HEAT_ENTITY = "heat_entity"
CONF_CYCLE_BAND = "cycle_band"
DEFAULT_CYCLE_BAND = 5.0
MIN_CYCLE_BAND = 2.0
MAX_CYCLE_BAND = 8.0
# A circuit: a mixing valve with the rooms on it.
CONF_KIND = "kind"
KIND_CIRCUIT = "circuit"
CONF_SUPPLY_ENTITY = "supply_entity"
CONF_SETPOINT_ENTITY = "setpoint_entity"
CONF_MIN_SETPOINT = "min_setpoint"
CONF_MAX_SETPOINT = "max_setpoint"
# The circuit lowers its water while the neediest room wants less opening than this.
CONF_LOWER_DUTY = "lower_duty"
DEFAULT_LOWER_DUTY = 70.0
MIN_LOWER_DUTY = 50.0
MAX_LOWER_DUTY = 90.0
CONF_ROOMS = "rooms"
CONF_SWITCH_ENTITY = "switch_entity"
# The mixing valve's opening in percent, used only to learn the supply sensor's correction.
CONF_VALVE_OPENING_ENTITY = "valve_opening_entity"
# Corrections added to sensors that read too low or too high, in kelvin.
CONF_SUPPLY_OFFSET = "supply_offset"
CONF_BUFFER_OFFSET = "buffer_top_offset"
CONF_FIREPLACE_OFFSET = "fireplace_offset"
MAX_SENSOR_OFFSET = 10.0
# The single-entity settings that follow a renamed entity ID.
SHARED_ENTITY_KEYS = (
    CONF_OUTDOOR_ENTITY,
    CONF_PV_ENTITY,
    CONF_BUFFER_ENTITY,
    CONF_HEAT_PUMP_ENTITY,
    CONF_HOT_WATER_ENTITY,
    CONF_DEFROST_ENTITY,
    CONF_COMPRESSOR_ENTITY,
    CONF_ELECTRICITY_ENTITY,
    CONF_HEAT_ENTITY,
    CONF_FIREPLACE_ENTITY,
    CONF_FIREPLACE_PUMP_ENTITY,
)
CIRCUIT_ENTITY_KEYS = (CONF_SUPPLY_ENTITY, CONF_SETPOINT_ENTITY, CONF_SWITCH_ENTITY, CONF_VALVE_OPENING_ENTITY)
SETTINGS_ID = "shared_settings"
# Home Assistant lists entries by title, and the gear sorts before letters and digits.
SETTINGS_TITLE = "⚙ Shared settings"
LEGACY_SETTINGS = ("buffer_entity", "buffer_fallback", CONF_OUTDOOR_ENTITY)

DEFAULT_TARGET = 21.0
DEFAULT_PHASE_OFFSET = 0
DEFAULT_RAISES_WATER = True

MIN_TARGET = 5.0
MAX_TARGET = 30.0
TARGET_STEP = 0.5

DEFAULT_WATER_TEMPERATURE = 30.0
MIN_WATER_TEMPERATURE = 20.0
# Underfloor heating never gets warmer water than this, whatever is configured.
# The highest water temperature the integration ever asks for, and the default of the setting
# that may lower it. Raised from 38 °C on 2026-12-09 at the owner's request.
MAX_WATER_TEMPERATURE = 40.0
DEFAULT_MAX_WATER_TEMPERATURE = 38.0
DEFAULT_MIN_SETPOINT = 25.0
# States of the hot water entity that mean the heat pump is heating domestic hot water,
# such as a three-way valve sensor that reads tank.
HOT_WATER_STATES = ("on", "tank")
SERVICE_SET_WATER_TEMPERATURE = "set_water_temperature"

UPDATE_INTERVAL_S = 60
MAX_LOG_STEP_S = 300.0
STORAGE_VERSION = 1
SAVE_INTERVAL_S = 300
# The heat pump's measurements hold a day of samples, so they are saved less often.
LOG_SAVE_INTERVAL_S = 900


def is_settings_entry(entry: Any) -> bool:
    """Return whether a configuration entry holds the shared settings rather than a room."""
    return entry.unique_id == SETTINGS_ID


def is_circuit_entry(entry: Any) -> bool:
    """Return whether a configuration entry is a circuit."""
    return entry.data.get(CONF_KIND) == KIND_CIRCUIT


def is_room_entry(entry: Any) -> bool:
    """Return whether a configuration entry is a room."""
    return not is_settings_entry(entry) and not is_circuit_entry(entry)

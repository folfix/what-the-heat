"""Sensors showing what the controllers of a room, a circuit and the heat source are doing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .circuit_coordinator import CircuitCoordinator, CircuitData
from .const import DOMAIN, is_circuit_entry, is_settings_entry
from .coordinator import ZoneCoordinator, ZoneData
from .core.circuit import CircuitStatus
from .core.heat_source import HeatSourceStatus
from .core.zone import ZoneStatus
from .entity import CircuitEntity, HouseEntity, ZoneEntity
from .house import HouseCoordinator, HouseData


def _today(key: str) -> Callable[[ZoneData], Any]:
    return lambda data: data.today.get(key) if data.today else None


@dataclass(frozen=True, kw_only=True)
class ZoneSensorDescription(SensorEntityDescription):
    """A sensor and how to get its value."""

    value: Callable[[ZoneData], Any]
    attributes: Callable[[ZoneData], dict[str, Any]] | None = None


def _learned_attributes(data: ZoneData) -> dict[str, Any]:
    learned = data.learned
    recent = learned.recent_heating
    return {
        "source": learned.source,
        "learned_from_hours": round(learned.hours, 1),
        "recent_heating_pct": None if recent is None else round(recent, 1),
    }


def _sun_attributes(data: ZoneData) -> dict[str, Any]:
    learned = data.learned
    return {
        "sun_pct": None if data.sun is None else round(data.sun * 100.0, 1),
        "sunny_days": learned.sunny_days,
        "active": learned.sun_active,
        # For each solar hour, how much less heat full sun leaves the room needing, in the
        # integral's percent, for the sidebar page.
        "profile": [round(value, 1) for value in learned.sun_profile],
    }


def _fire_attributes(data: ZoneData) -> dict[str, Any]:
    return {"burning": data.fire, "weight": round(data.learned.fire_weight, 1)}


def _outdoor_attributes(data: ZoneData) -> dict[str, Any]:
    colder = data.colder_than_usual
    return {
        "colder_than_usual": None if colder is None else round(colder, 1),
        "weight": round(data.learned.outdoor_weight, 3),
    }


SENSORS = (
    ZoneSensorDescription(
        key="status",
        device_class=SensorDeviceClass.ENUM,
        options=[status.value for status in ZoneStatus],
        value=lambda data: data.step.decision.status.value,
    ),
    ZoneSensorDescription(
        key="duty",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda data: data.step.decision.duty,
        attributes=lambda data: {"credit": round(data.step.decision.credit, 2)},
    ),
    ZoneSensorDescription(
        key="requested_setpoint",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda data: data.step.decision.setpoint,
    ),
    ZoneSensorDescription(
        key="filtered_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value=lambda data: data.step.decision.temperature,
    ),
    ZoneSensorDescription(
        key="time_in_band_today",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value=_today("time_in_band_pct"),
    ),
    ZoneSensorDescription(
        key="rms_deviation_today",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value=_today("rms_deviation"),
    ),
    ZoneSensorDescription(
        key="heating_today",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value=_today("heating_pct"),
    ),
    ZoneSensorDescription(
        key="longest_closed_today",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.MEASUREMENT,
        value=_today("longest_closed_h"),
    ),
    ZoneSensorDescription(
        key="learned_demand",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda data: data.learned.demand,
        attributes=_learned_attributes,
    ),
    ZoneSensorDescription(
        key="sun_correction",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda data: None if data.sun is None else data.step.decision.sun,
        attributes=_sun_attributes,
    ),
    ZoneSensorDescription(
        key="outdoor_correction",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda data: None if data.outdoor is None else data.step.decision.outdoor,
        attributes=_outdoor_attributes,
    ),
    ZoneSensorDescription(
        key="fire_correction",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda data: None if data.fire is None else data.step.decision.fire,
        attributes=_fire_attributes,
    ),
    ZoneSensorDescription(
        key="integral",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value=lambda data: data.step.decision.integral,
    ),
    ZoneSensorDescription(
        key="water_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda data: data.water,
        attributes=lambda data: {"circuit": data.circuit},
    ),
    ZoneSensorDescription(
        key="setpoint_writes",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda data: data.step.writes,
    ),
    ZoneSensorDescription(
        key="resends",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda data: data.step.resends,
    ),
)


@dataclass(frozen=True, kw_only=True)
class CircuitSensorDescription(SensorEntityDescription):
    """A circuit's sensor and how to get its value."""

    value: Callable[[CircuitData], Any]
    attributes: Callable[[CircuitData], dict[str, Any]] | None = None


def _circuit_attributes(data: CircuitData) -> dict[str, Any]:
    step = data.step
    return {
        "valve_setpoint": step.actual,
        # The setpoint is by the valve's own reading; the water it aims at is corrected.
        "water_aimed_at": None if step.setpoint is None else round(step.setpoint + step.offset, 2),
        "sensor_correction": round(step.offset, 2),
        "learned_correction": round(step.learned, 2),
        "learning_correction": step.learning,
        "correction_learned_h": round(step.learned_s / 3600.0, 1),
        "highest_duty": None if step.highest_duty is None else round(step.highest_duty, 1),
        "neediest_room": step.neediest,
        "room_devices": list(data.room_devices),
    }


CIRCUIT_SENSORS = (
    CircuitSensorDescription(
        key="circuit_setpoint",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda data: data.step.setpoint,
        attributes=_circuit_attributes,
    ),
    CircuitSensorDescription(
        key="circuit_water",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value=lambda data: data.step.water,
        attributes=lambda data: {"measured": data.supply},
    ),
    CircuitSensorDescription(
        key="circuit_status",
        device_class=SensorDeviceClass.ENUM,
        options=[status.value for status in CircuitStatus],
        value=lambda data: data.step.status.value,
        attributes=lambda data: {"wants_on": data.step.wants_on},
    ),
    CircuitSensorDescription(
        key="circuit_writes",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda data: data.step.writes,
    ),
)


@dataclass(frozen=True, kw_only=True)
class HouseSensorDescription(SensorEntityDescription):
    """A sensor of the heat source and how to get its value."""

    value: Callable[[HouseData], Any]
    attributes: Callable[[HouseData], dict[str, Any]] | None = None


def _heat_pump_attributes(data: HouseData) -> dict[str, Any]:
    step, reading = data.step, data.reading
    return {
        "need": None if step is None else step.need,
        "margin": None if step is None else step.margin,
        "buffer_top": data.buffer_top,
        "hot_water": data.hot_water,
        "defrost": data.defrost,
        "disturbed": None if step is None else step.disturbed,
        "heat_pump_water": None if reading is None else reading.current,
        "reference_water": None if step is None else step.reference,
        "buffer_correction": None if step is None else round(step.buffer_correction, 2),
        "heat_pump_mode": None if reading is None else reading.hvac_mode,
        "heat_pump_setpoint": None if reading is None else reading.target,
        "full_target": None if step is None else step.full_target,
        "resting": None if step is None else step.resting,
        "lifting": None if step is None else step.lifting,
        "learned_swing": None if step is None else step.swing,
        "compressor": data.compressor,
    }


def _house_today(key: str) -> Callable[[HouseData], Any]:
    return lambda data: data.today.get(key) if data.today else None


def _cop_attributes(data: HouseData) -> dict[str, Any]:
    today = data.today or {}
    keys = ("electricity_kwh", "heat_kwh", "outdoor_mean", "hot_water_electricity_kwh", "hot_water_heat_kwh", "hot_water_cop")
    return {key: today.get(key) for key in keys}


def _last_run_attributes(data: HouseData) -> dict[str, Any]:
    last = data.last_run or {}
    return {key: last.get(key) for key in ("run_min", "pause_min", "outdoor", "longer")}


def _starts_attributes(data: HouseData) -> dict[str, Any]:
    today = data.today or {}
    return {key: today.get(key) for key in ("run_h", "longer_pct", "rests", "given_up")}


HOUSE_SENSORS = (
    HouseSensorDescription(
        key="heat_pump_target",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value=lambda data: None if data.step is None else data.step.target,
        attributes=_heat_pump_attributes,
    ),
    HouseSensorDescription(
        key="heat_source_status",
        device_class=SensorDeviceClass.ENUM,
        options=[status.value for status in HeatSourceStatus],
        value=lambda data: None if data.step is None else data.step.status.value,
    ),
    HouseSensorDescription(
        key="heat_source_writes",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda data: None if data.step is None else data.step.writes,
    ),
)

# Only while the compressor is known.
CYCLE_SENSORS = (
    HouseSensorDescription(
        key="compressor_starts_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=_house_today("starts"),
        attributes=_starts_attributes,
    ),
    HouseSensorDescription(
        key="compressor_run_today",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=_house_today("run_mean_min"),
    ),
)
# Only with both of the heat pump's counters.
COP_SENSORS = (
    HouseSensorDescription(
        key="heating_cop_today",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value=_house_today("cop"),
        attributes=_cop_attributes,
    ),
    HouseSensorDescription(
        key="last_run_cop",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value=lambda data: data.last_run["cop"] if data.last_run else None,
        attributes=_last_run_attributes,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the sensors of a room, a circuit or the heat source, and remove one that older versions had."""
    if is_settings_entry(entry):
        house: HouseCoordinator = entry.runtime_data
        descriptions = list(HOUSE_SENSORS) if house.has_heat_pump else []
        if house.has_compressor:
            descriptions.extend(CYCLE_SENSORS)
        if house.has_energy:
            descriptions.extend(COP_SENSORS)
        async_add_entities(HouseSensor(house, description) for description in descriptions)
        return
    if is_circuit_entry(entry):
        async_add_entities(CircuitSensor(entry.runtime_data, description) for description in CIRCUIT_SENSORS)
        return
    registry = er.async_get(hass)
    old = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_assumed_buffer_temperature")
    if old is not None:
        registry.async_remove(old)
    async_add_entities(ZoneSensor(entry.runtime_data, description) for description in SENSORS)


class ZoneSensor(ZoneEntity, SensorEntity):
    """A value read from the room's latest state."""

    entity_description: ZoneSensorDescription

    def __init__(self, coordinator: ZoneCoordinator, description: ZoneSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the current value."""
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the details behind the value, if there are any."""
        attributes = self.entity_description.attributes
        return None if attributes is None else attributes(self.coordinator.data)


class CircuitSensor(CircuitEntity, SensorEntity):
    """A value read from the circuit's latest state."""

    entity_description: CircuitSensorDescription

    def __init__(self, coordinator: CircuitCoordinator, description: CircuitSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the current value."""
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the details behind the value, if there are any."""
        attributes = self.entity_description.attributes
        return None if attributes is None else attributes(self.coordinator.data)


class HouseSensor(HouseEntity, SensorEntity):
    """A value read from the heat source's latest state."""

    entity_description: HouseSensorDescription

    def __init__(self, coordinator: HouseCoordinator, description: HouseSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the current value."""
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the details behind the value, if there are any."""
        attributes = self.entity_description.attributes
        return None if attributes is None else attributes(self.coordinator.data)

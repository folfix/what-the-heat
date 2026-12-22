"""Binary sensors: what a room asks of its valve, whether the fire burns, and whether anything is wrong."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .circuit_coordinator import CircuitCoordinator
from .const import is_circuit_entry, is_settings_entry
from .coordinator import ZoneCoordinator
from .entity import CircuitEntity, HouseEntity, ZoneEntity
from .house import HouseCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the binary sensors of a room, a circuit or the heat source."""
    if is_settings_entry(entry):
        house: HouseCoordinator = entry.runtime_data
        entities: list[BinarySensorEntity] = []
        if house.settings.has_fireplace:
            entities.append(FireSensor(house))
        if house.has_heat_pump:
            entities.append(HeatSourceProblemSensor(house))
        async_add_entities(entities)
        return
    if is_circuit_entry(entry):
        async_add_entities([CircuitProblemSensor(entry.runtime_data)])
        return
    coordinator: ZoneCoordinator = entry.runtime_data
    async_add_entities([ValveRequestedSensor(coordinator), ProblemSensor(coordinator)])


class ValveRequestedSensor(ZoneEntity, BinarySensorEntity):
    """On when the controller wants the valve open. In observe mode nothing acts on it.

    It has no device class: with the opening class, Home Assistant lists it among doors and
    windows under Security. Its states are still shown as open and closed.
    """

    def __init__(self, coordinator: ZoneCoordinator) -> None:
        super().__init__(coordinator, "valve_requested")

    @property
    def is_on(self) -> bool:
        """Return whether the valve should be open."""
        return self.coordinator.data.step.decision.valve_open


class ProblemSensor(ZoneEntity, BinarySensorEntity):
    """On when something needs attention. The attribute lists what."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: ZoneCoordinator) -> None:
        super().__init__(coordinator, "problem")

    @property
    def is_on(self) -> bool:
        """Return whether there is a problem."""
        return bool(self.coordinator.data.step.problems)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the current problems."""
        return {"reasons": sorted(problem.value for problem in self.coordinator.data.step.problems)}


class CircuitProblemSensor(CircuitEntity, BinarySensorEntity):
    """On when the mixing valve does not take the setpoint, or a device of the circuit stays unavailable."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: CircuitCoordinator) -> None:
        super().__init__(coordinator, "circuit_problem")

    @property
    def is_on(self) -> bool:
        """Return whether there is a problem."""
        return bool(self.coordinator.data.step.problems)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the current problems, and the devices that give no reading."""
        step = self.coordinator.data.step
        return {"reasons": sorted(step.problems), "unavailable": list(step.missing)}


class FireSensor(HouseEntity, BinarySensorEntity):
    """On while the fireplace burns."""

    def __init__(self, coordinator: HouseCoordinator) -> None:
        super().__init__(coordinator, "fire")

    @property
    def is_on(self) -> bool | None:
        """Return whether the fire burns, or None while unknown."""
        return self.coordinator.data.fire

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the readings behind it."""
        data = self.coordinator.data
        return {"jacket_temperature": data.jacket, "pump": data.fire_pump}


class HeatSourceProblemSensor(HouseEntity, BinarySensorEntity):
    """On when the heat pump does not follow commands."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: HouseCoordinator) -> None:
        super().__init__(coordinator, "heat_source_problem")

    @property
    def is_on(self) -> bool:
        """Return whether there is a problem."""
        step = self.coordinator.data.step
        return step is not None and bool(step.problems)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the current problems."""
        step = self.coordinator.data.step
        return {"reasons": [] if step is None else sorted(step.problems)}

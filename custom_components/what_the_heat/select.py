"""Selects who is in charge of a room's thermostat, a circuit's mixing valve or the heat pump."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .circuit_coordinator import CircuitCoordinator
from .const import is_circuit_entry, is_settings_entry
from .coordinator import ZoneCoordinator
from .core.runner import Mode
from .entity import CircuitEntity, HouseEntity, ZoneEntity
from .house import HouseCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the mode selector of a room, a circuit or the heat source."""
    if is_settings_entry(entry):
        if entry.runtime_data.has_heat_pump:
            async_add_entities([HeatSourceModeSelect(entry.runtime_data)])
        return
    if is_circuit_entry(entry):
        async_add_entities([CircuitModeSelect(entry.runtime_data)])
        return
    async_add_entities([ModeSelect(entry.runtime_data)])


class ModeSelect(ZoneEntity, SelectEntity):
    """Observe, active or handback."""

    _attr_options = [mode.value for mode in Mode]

    def __init__(self, coordinator: ZoneCoordinator) -> None:
        super().__init__(coordinator, "mode")

    @property
    def current_option(self) -> str:
        """Return the current mode."""
        return self.coordinator.runner.mode.value

    async def async_select_option(self, option: str) -> None:
        """Change the mode."""
        await self.coordinator.async_set_mode(Mode(option))


class CircuitModeSelect(CircuitEntity, SelectEntity):
    """Observe, active or handback, for the mixing valve."""

    _attr_options = [mode.value for mode in Mode]

    def __init__(self, coordinator: CircuitCoordinator) -> None:
        super().__init__(coordinator, "circuit_mode")

    @property
    def current_option(self) -> str:
        """Return the current mode."""
        return self.coordinator.runner.mode.value

    async def async_select_option(self, option: str) -> None:
        """Change the mode."""
        await self.coordinator.async_set_mode(Mode(option))


class HeatSourceModeSelect(HouseEntity, SelectEntity):
    """Observe, active or handback, for the heat pump."""

    _attr_options = [mode.value for mode in Mode]

    def __init__(self, coordinator: HouseCoordinator) -> None:
        super().__init__(coordinator, "heat_source_mode")

    @property
    def current_option(self) -> str:
        """Return the current mode."""
        return self.coordinator.runner.mode.value

    async def async_select_option(self, option: str) -> None:
        """Change the mode."""
        await self.coordinator.async_set_mode(Mode(option))

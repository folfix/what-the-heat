"""The control switch: What the Heat on or off as a whole, for when anything goes wrong."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import is_settings_entry
from .entity import HouseEntity
from .house import HouseCoordinator
from .settings import async_set_control


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the control switch, which belongs to the shared settings."""
    if is_settings_entry(entry):
        async_add_entities([ControlSwitch(entry.runtime_data)])


class ControlSwitch(HouseEntity, SwitchEntity):
    """On while What the Heat controls anything.

    Switching it off hands everything back once: the thermostats get their targets, the
    circuits are switched on and the heat pump goes back to its own mode. After that nothing
    is written or watched until it is switched on again, so anything may be changed by hand.
    Every room, circuit and the heat source keep their own mode and what they learned.
    """

    def __init__(self, coordinator: HouseCoordinator) -> None:
        super().__init__(coordinator, "control")

    @property
    def is_on(self) -> bool:
        """Return whether What the Heat is in control."""
        return self.coordinator.settings.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Take control again."""
        await async_set_control(self.hass, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Hand everything back and stop controlling."""
        await async_set_control(self.hass, False)

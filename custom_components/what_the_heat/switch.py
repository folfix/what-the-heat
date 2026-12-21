"""The switches of the whole house: control, for when anything goes wrong, away, and longer heat pump cycles."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import is_settings_entry
from .entity import HouseEntity
from .house import HouseCoordinator
from .settings import async_set_away, async_set_control


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the switches, which belong to the shared settings."""
    if is_settings_entry(entry):
        house: HouseCoordinator = entry.runtime_data
        switches: list[SwitchEntity] = [ControlSwitch(house), AwaySwitch(house)]
        if house.has_compressor:
            switches.append(LongerCyclesSwitch(house))
        async_add_entities(switches)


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


class AwaySwitch(HouseEntity, SwitchEntity):
    """On while nobody is at home.

    Every room is then kept at the away target, or at its own if that is lower, and learns
    nothing. Switching it off brings each room back to its own target, which it kept.
    """

    _attr_icon = "mdi:bag-suitcase"

    def __init__(self, coordinator: HouseCoordinator) -> None:
        super().__init__(coordinator, "away")

    @property
    def is_on(self) -> bool:
        """Return whether the house is away."""
        return self.coordinator.settings.away

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Let the rooms cool down to the away target."""
        await async_set_away(self.hass, True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Bring the rooms back to their own targets."""
        await async_set_away(self.hass, False)
        self.async_write_ha_state()


class LongerCyclesSwitch(HouseEntity, SwitchEntity):
    """On while the heat pump rests after each run, so that it runs less often and for longer.

    It changes nothing but the heat pump's target: the rooms and the circuits work the same
    either way, and switching it off gives the full target back at once.
    """

    _attr_icon = "mdi:timer-sand"

    def __init__(self, coordinator: HouseCoordinator) -> None:
        super().__init__(coordinator, "longer_cycles")

    @property
    def is_on(self) -> bool:
        """Return whether the heat pump rests after each run."""
        return self.coordinator.settings.longer_cycles

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Let the heat pump rest after each run."""
        await self.coordinator.async_set_longer_cycles(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Leave the heat pump's cycles to the heat pump."""
        await self.coordinator.async_set_longer_cycles(False)

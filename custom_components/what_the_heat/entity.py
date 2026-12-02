"""Base classes for the entities of a room, a circuit and the heat source."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .const import DOMAIN, SHARED_DEVICE_NAME
from .coordinator import ZoneCoordinator


class _Entity(CoordinatorEntity[DataUpdateCoordinator[Any]]):
    """An entity attached to the device of its configuration entry."""

    _attr_has_entity_name = True
    _model = "Zone controller"

    def __init__(self, coordinator: DataUpdateCoordinator[Any], key: str, device_name: str | None = None) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=device_name or entry.title,
            manufacturer="what-the-heat",
            model=self._model,
            entry_type=DeviceEntryType.SERVICE,
        )


class ZoneEntity(_Entity):
    """An entity attached to the room's device."""

    coordinator: ZoneCoordinator

    def __init__(self, coordinator: ZoneCoordinator, key: str) -> None:
        super().__init__(coordinator, key)


class CircuitEntity(_Entity):
    """An entity attached to a circuit's device."""

    _model = "Circuit controller"


class HouseEntity(_Entity):
    """An entity of the shared settings' device: the control switch, the heat source and the fire."""

    _model = "Heat source controller"

    def __init__(self, coordinator: DataUpdateCoordinator[Any], key: str) -> None:
        super().__init__(coordinator, key, SHARED_DEVICE_NAME)

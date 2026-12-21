"""Diagnostics download: settings, controller state and the daily measurements."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import is_circuit_entry, is_settings_entry
from .coordinator import merged_config
from .settings import async_get_settings


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Return everything needed to evaluate a room's run, a circuit, or the shared settings and the heat source."""
    shared = (await async_get_settings(hass)).snapshot()
    if is_settings_entry(entry):
        house = getattr(entry, "runtime_data", None)
        if house is None:
            return {"shared": shared, "heat_source": None}
        cycles = house.details() if house.has_compressor else None
        return {"shared": shared, "heat_source": {**house.snapshot(), "cycles": cycles}}
    coordinator = entry.runtime_data
    if is_circuit_entry(entry):
        return {"config": merged_config(entry), "shared": shared, **coordinator.snapshot()}
    return {
        "config": merged_config(entry),
        "shared": shared,
        "runner": coordinator.runner.snapshot(),
        "learned": asdict(coordinator.runner.learned()),
        "today": coordinator.log.today,
        "days": coordinator.log.rows,
    }

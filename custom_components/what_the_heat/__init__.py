"""what-the-heat: underfloor heating control for Home Assistant.

Each configuration entry is one room or one circuit, apart from one entry with the settings
shared by all rooms, which also runs the heat source. This module must stay free of
top-level Home Assistant imports, because importing the control core runs it, and the core
and the simulator work without Home Assistant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .const import (
    CIRCUIT_PLATFORMS,
    CONF_HEAT_PUMP_ENTITY,
    DOMAIN,
    PLATFORMS,
    SHARED_PLATFORMS,
    is_circuit_entry,
    is_room_entry,
    is_settings_entry,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one room, one circuit, or the shared settings with the heat source."""
    from .follow import async_follow_renames  # noqa: PLC0415
    from .panel import async_add_panel  # noqa: PLC0415
    from .report import register_report  # noqa: PLC0415
    from .settings import async_apply_settings, async_get_settings, register_services  # noqa: PLC0415

    entry.async_on_unload(entry.add_update_listener(_async_options_changed))
    entry.async_on_unload(async_follow_renames(hass, entry))
    if is_settings_entry(entry):
        from .house import HouseCoordinator  # noqa: PLC0415

        await async_apply_settings(hass, entry.options)
        settings = await async_get_settings(hass)
        house = HouseCoordinator(hass, entry, settings)
        await house.async_load()
        await house.async_config_entry_first_refresh()
        entry.runtime_data = house
        house.async_start()
        await hass.config_entries.async_forward_entry_setups(entry, SHARED_PLATFORMS)
        return True

    settings = await async_get_settings(hass)
    register_services(hass, settings)
    register_report(hass)
    if is_circuit_entry(entry):
        from .circuit_coordinator import CircuitCoordinator  # noqa: PLC0415

        circuit = CircuitCoordinator(hass, entry, settings)
        await circuit.async_load()
        await circuit.async_config_entry_first_refresh()
        entry.runtime_data = circuit
        await hass.config_entries.async_forward_entry_setups(entry, CIRCUIT_PLATFORMS)
        await async_add_panel(hass)
        return True

    from .coordinator import ZoneCoordinator  # noqa: PLC0415

    coordinator = ZoneCoordinator(hass, entry, settings)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_add_panel(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload an entry. A room gets its plain target back.

    The heat pump gets its own mode back only when the shared settings are disabled. A reload,
    after their options change, takes control back within a minute, so the heat pump keeps its
    mode meanwhile instead of switching to its weather curve and back (owner's request,
    2026-12-09). Deleting them hands it back in `async_remove_entry`.
    """
    from .panel import remove_panel_if_unused  # noqa: PLC0415

    if is_room_entry(entry):
        platforms = PLATFORMS
    else:
        platforms = SHARED_PLATFORMS if is_settings_entry(entry) else CIRCUIT_PLATFORMS
    unloaded = await hass.config_entries.async_unload_platforms(entry, platforms)
    if unloaded:
        if is_settings_entry(entry):
            await entry.runtime_data.async_release(hand_back=entry.disabled_by is not None)
        else:
            await entry.runtime_data.async_release()
        remove_panel_if_unused(hass, entry)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete what was stored for an entry. Without the shared settings, rooms use no sensors."""
    from homeassistant.helpers.storage import Store  # noqa: PLC0415

    from .const import STORAGE_VERSION  # noqa: PLC0415

    if is_settings_entry(entry):
        from .house import async_hand_back_heat_pump  # noqa: PLC0415
        from .settings import async_apply_settings, async_get_settings  # noqa: PLC0415

        store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.heat_source")
        # Deleted, the heat pump gets its own mode back, unless it was not under control.
        heat_pump = entry.options.get(CONF_HEAT_PUMP_ENTITY)
        stored = ((await store.async_load()) or {}).get("runner", {})
        if heat_pump and stored.get("mode", "active") == "active" and (await async_get_settings(hass)).enabled:
            await async_hand_back_heat_pump(hass, heat_pump)
        await async_apply_settings(hass, {})
        await store.async_remove()
        await Store(hass, STORAGE_VERSION, f"{DOMAIN}.heat_pump_log").async_remove()
        return
    await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()


async def _async_options_changed(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)

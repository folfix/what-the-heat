"""Keeps the chosen entities when their entity IDs are renamed.

A room keeps its thermostat, a circuit its mixing valve's sensor and setpoint, and the shared
settings keep their sensors and the heat pump, as entity IDs. Home Assistant does not change these when an entity ID is renamed, so the entry
follows the rename here. The entry then reloads, and the room keeps what it has learned.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_entity_registry_updated_event

from .const import (
    CIRCUIT_ENTITY_KEYS,
    CONF_REPORT_ENTITIES,
    CONF_THERMOSTAT,
    ROOM_ENTITY_KEYS,
    SHARED_ENTITY_KEYS,
    is_circuit_entry,
    is_settings_entry,
)
from .settings import settings_entity_renamed

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.helpers.entity_registry import EventEntityRegistryUpdatedData


def _chosen(entry: ConfigEntry) -> list[str]:
    if is_settings_entry(entry):
        options = entry.options
        chosen = [*(options.get(key) for key in SHARED_ENTITY_KEYS), *(options.get(CONF_REPORT_ENTITIES) or [])]
    elif is_circuit_entry(entry):
        chosen = [entry.options.get(key) for key in CIRCUIT_ENTITY_KEYS]
    else:
        config = {**entry.data, **entry.options}
        chosen = [entry.data.get(CONF_THERMOSTAT), *(config.get(key) for key in ROOM_ENTITY_KEYS)]
    return [entity_id for entity_id in chosen if entity_id]


def renamed_options(
    options: Mapping[str, Any], old: str, new: str, keys: tuple[str, ...] = SHARED_ENTITY_KEYS
) -> dict[str, Any] | None:
    """Return the settings with the renamed entity, or None when they do not use it."""
    changed = dict(options)
    for key in keys:
        if changed.get(key) == old:
            changed[key] = new
    if old in (changed.get(CONF_REPORT_ENTITIES) or []):
        changed[CONF_REPORT_ENTITIES] = [new if entity_id == old else entity_id for entity_id in changed[CONF_REPORT_ENTITIES]]
    return changed if changed != dict(options) else None


@callback
def async_follow_renames(hass: HomeAssistant, entry: ConfigEntry) -> Callable[[], None]:
    """Update the entry when one of its entities gets a new entity ID. Returns the unsubscribe."""
    chosen = _chosen(entry)
    if not chosen:
        return lambda: None

    @callback
    def _renamed(event: Event[EventEntityRegistryUpdatedData]) -> None:
        data = event.data
        if data["action"] != "update" or "old_entity_id" not in data:
            return
        old, new = data["old_entity_id"], data["entity_id"]
        # Both updates reach the entry's update listener, which reloads it.
        if is_settings_entry(entry):
            options = renamed_options(entry.options, old, new)
            if options is not None:
                settings_entity_renamed(hass, old, new)
                hass.config_entries.async_update_entry(entry, options=options)
        elif is_circuit_entry(entry):
            options = renamed_options(entry.options, old, new, CIRCUIT_ENTITY_KEYS)
            if options is not None:
                hass.config_entries.async_update_entry(entry, options=options)
        elif entry.data.get(CONF_THERMOSTAT) == old:
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_THERMOSTAT: new}, unique_id=new)
        else:
            options = renamed_options({**entry.data, **entry.options}, old, new, ROOM_ENTITY_KEYS)
            if options is not None:
                hass.config_entries.async_update_entry(
                    entry, options={key: value for key, value in options.items() if key in (*ROOM_ENTITY_KEYS, *entry.options)}
                )

    return async_track_entity_registry_updated_event(hass, chosen, _renamed)

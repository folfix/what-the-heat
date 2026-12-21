"""Settings shared by all rooms.

The outdoor and PV sensors and the heat source rarely change, so they are kept in the
integration's own settings entry and changed with Configure. The water temperature for rooms
without a circuit may change over time, so it is set on the sidebar page or with a service,
and saved here. Whether the fireplace burns is worked out here once for the whole house.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_TEMPERATURE
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import (
    CONF_BUFFER_ENTITY,
    CONF_BUFFER_OFFSET,
    CONF_COMPRESSOR_ENTITY,
    CONF_CYCLE_BAND,
    CONF_DEFROST_ENTITY,
    CONF_ELECTRICITY_ENTITY,
    CONF_FIREPLACE_ENTITY,
    CONF_FIREPLACE_OFFSET,
    CONF_FIREPLACE_PUMP_ENTITY,
    CONF_HEAT_ENTITY,
    CONF_HEAT_PUMP_ENTITY,
    CONF_HOT_WATER_ENTITY,
    CONF_MAX_WATER,
    CONF_OUTDOOR_ENTITY,
    CONF_PV_ENTITY,
    CONF_REPORT_ENTITIES,
    CONF_WATER_TEMPERATURE,
    DEFAULT_CYCLE_BAND,
    DEFAULT_WATER_TEMPERATURE,
    DOMAIN,
    DEFAULT_MAX_WATER_TEMPERATURE,
    MAX_CYCLE_BAND,
    MAX_WATER_TEMPERATURE,
    MIN_CYCLE_BAND,
    MIN_WATER_TEMPERATURE,
    SAVE_INTERVAL_S,
    SERVICE_SET_WATER_TEMPERATURE,
    STORAGE_VERSION,
    is_room_entry,
    is_settings_entry,
)
from .core.fire import FireDetector
from .core.sun import SunSignal

_LOGGER = logging.getLogger(__package__)
_SETTINGS = f"{DOMAIN}_settings"
_LOCK = f"{DOMAIN}_settings_lock"
_WATER_SCHEMA = vol.Schema(
    {vol.Required(ATTR_TEMPERATURE): vol.All(vol.Coerce(float), vol.Range(MIN_WATER_TEMPERATURE, MAX_WATER_TEMPERATURE))}
)


class GlobalSettings:
    """The shared settings, the share of full sun from PV and the fire, worked out once for the house."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.settings")
        self.water_temperature = DEFAULT_WATER_TEMPERATURE
        self.outdoor_entity: str | None = None
        self.pv_entity: str | None = None
        self.report_entities: list[str] = []
        self.buffer_entity: str | None = None
        self.heat_pump_entity: str | None = None
        self.hot_water_entity: str | None = None
        self.defrost_entity: str | None = None
        self.compressor_entity: str | None = None
        self.electricity_entity: str | None = None
        self.heat_entity: str | None = None
        self.cycle_band = DEFAULT_CYCLE_BAND
        self.fireplace_entity: str | None = None
        self.fireplace_pump_entity: str | None = None
        # Corrections added to the buffer top and fireplace sensors, in kelvin.
        self.buffer_offset = 0.0
        self.fireplace_offset = 0.0
        self.max_water = DEFAULT_MAX_WATER_TEMPERATURE
        # Updated every minute by the shared settings entry while it runs.
        self.fire = FireDetector()
        # The control switch. Off, nothing is written or watched.
        self.enabled = True
        # The away switch. On, every room is kept at the away target and learns nothing.
        self.away = False
        # The longer cycles switch. On, the heat pump rests after each run.
        self.longer_cycles = False
        # Updated every minute by the heat source: the heat pump is away heating hot water or
        # defrosting, or the buffer recovers from it, so the circuits hold their timers.
        self.heat_source_disturbed = False
        # Also by the heat source: its own water while it runs steadily at its target, the
        # reference the circuits learn their sensors' corrections from. None otherwise.
        self.heat_pump_reference: float | None = None
        self._sun = SunSignal()
        self._sun_entity: str | None = None  # the PV sensor whose full sun the signal holds
        self._last_save_s: float | None = None

    async def async_load(self) -> None:
        """Restore the water temperature and what was learned about full sun."""
        stored = await self._store.async_load() or {}
        self.water_temperature = stored.get(CONF_WATER_TEMPERATURE, DEFAULT_WATER_TEMPERATURE)
        self.enabled = stored.get("enabled", True)
        self.away = stored.get("away", False)
        self.longer_cycles = stored.get("longer_cycles", False)
        self._sun = SunSignal(**stored.get("sun", {}))
        self._sun_entity = stored.get(CONF_PV_ENTITY)
        self.fire = FireDetector(**stored.get("fire", {}))

    def apply(self, options: Mapping[str, Any]) -> None:
        """Use the sensors of the settings entry. A missing one is not used."""
        self.outdoor_entity = options.get(CONF_OUTDOOR_ENTITY) or None
        self.pv_entity = options.get(CONF_PV_ENTITY) or None
        self.report_entities = list(options.get(CONF_REPORT_ENTITIES) or [])
        self.buffer_entity = options.get(CONF_BUFFER_ENTITY) or None
        self.heat_pump_entity = options.get(CONF_HEAT_PUMP_ENTITY) or None
        self.hot_water_entity = options.get(CONF_HOT_WATER_ENTITY) or None
        self.defrost_entity = options.get(CONF_DEFROST_ENTITY) or None
        self.compressor_entity = options.get(CONF_COMPRESSOR_ENTITY) or None
        self.electricity_entity = options.get(CONF_ELECTRICITY_ENTITY) or None
        self.heat_entity = options.get(CONF_HEAT_ENTITY) or None
        self.cycle_band = max(MIN_CYCLE_BAND, min(MAX_CYCLE_BAND, float(options.get(CONF_CYCLE_BAND) or DEFAULT_CYCLE_BAND)))
        self.fireplace_entity = options.get(CONF_FIREPLACE_ENTITY) or None
        self.fireplace_pump_entity = options.get(CONF_FIREPLACE_PUMP_ENTITY) or None
        self.buffer_offset = float(options.get(CONF_BUFFER_OFFSET) or 0.0)
        self.fireplace_offset = float(options.get(CONF_FIREPLACE_OFFSET) or 0.0)
        # The setting can lower the highest water temperature, never raise it.
        self.max_water = min(MAX_WATER_TEMPERATURE, float(options.get(CONF_MAX_WATER) or DEFAULT_MAX_WATER_TEMPERATURE))
        if self.pv_entity != self._sun_entity:
            # Another installation has its own full sun. A saved sensor that no longer exists was
            # renamed while this version was not running, so it keeps its full sun too.
            if self.pv_entity is None or not self._gone(self._sun_entity):
                self._sun = SunSignal()
            self._sun_entity = self.pv_entity

    def entity_renamed(self, old: str, new: str) -> None:
        """Keep the full sun of a PV sensor whose entity ID is being renamed."""
        if self._sun_entity == old:
            self._sun_entity = new

    def _gone(self, entity_id: str | None) -> bool:
        return (
            entity_id is not None
            and er.async_get(self._hass).async_get(entity_id) is None
            and self._hass.states.get(entity_id) is None
        )

    async def async_set_enabled(self, value: bool) -> None:
        """Switch control on or off, and save it."""
        self.enabled = value
        await self._store.async_save(self._stored())

    async def async_set_away(self, value: bool) -> None:
        """Start or end being away, and save it."""
        self.away = value
        await self._store.async_save(self._stored())

    async def async_set_longer_cycles(self, value: bool) -> None:
        """Switch longer heat pump cycles on or off, and save it."""
        self.longer_cycles = value
        await self._store.async_save(self._stored())

    async def async_set_water_temperature(self, value: float) -> None:
        """Change and save the water temperature."""
        self.water_temperature = value
        await self._store.async_save(self._stored())

    @property
    def has_fireplace(self) -> bool:
        """Return whether a fireplace is configured."""
        return self.fireplace_entity is not None or self.fireplace_pump_entity is not None

    def fire_state(self, now_s: float) -> tuple[bool | None, bool]:
        """Return whether the fire burns, None while unknown, and whether it burnt recently."""
        if not self.has_fireplace:
            return None, False
        return self.fire.burning, self.fire.recent(now_s)

    def save_soon(self) -> None:
        """Save what was learned, a little later."""
        self._store.async_delay_save(self._stored, 1)

    @property
    def sun_reference_w(self) -> float:
        """Return the PV power that counts as full sun."""
        return self._sun.reference_w

    def snapshot(self) -> dict[str, Any]:
        """Return the settings and what is known about full sun, for diagnostics."""
        return {
            CONF_WATER_TEMPERATURE: self.water_temperature,
            "enabled": self.enabled,
            "away": self.away,
            "longer_cycles": self.longer_cycles,
            CONF_OUTDOOR_ENTITY: self.outdoor_entity,
            CONF_PV_ENTITY: self.pv_entity,
            CONF_REPORT_ENTITIES: self.report_entities,
            CONF_BUFFER_ENTITY: self.buffer_entity,
            CONF_HEAT_PUMP_ENTITY: self.heat_pump_entity,
            CONF_HOT_WATER_ENTITY: self.hot_water_entity,
            CONF_DEFROST_ENTITY: self.defrost_entity,
            CONF_COMPRESSOR_ENTITY: self.compressor_entity,
            CONF_ELECTRICITY_ENTITY: self.electricity_entity,
            CONF_HEAT_ENTITY: self.heat_entity,
            CONF_CYCLE_BAND: self.cycle_band,
            CONF_FIREPLACE_ENTITY: self.fireplace_entity,
            CONF_FIREPLACE_PUMP_ENTITY: self.fireplace_pump_entity,
            CONF_BUFFER_OFFSET: self.buffer_offset,
            CONF_FIREPLACE_OFFSET: self.fireplace_offset,
            CONF_MAX_WATER: self.max_water,
            "sun": self._sun.snapshot(),
            "fire": self.fire.snapshot(),
        }

    def sun_share(self, power_w: float | None, now_s: float) -> float | None:
        """Return the share of full sun for this PV power, or None while it is unknown."""
        share = self._sun.update(power_w, now_s)
        # A delayed save restarts its timer on each call, so it is only called when due.
        if power_w is not None and (self._last_save_s is None or now_s - self._last_save_s >= SAVE_INTERVAL_S):
            self._last_save_s = now_s
            self._store.async_delay_save(self._stored, 1)
        return share

    def _stored(self) -> dict[str, Any]:
        return {
            CONF_WATER_TEMPERATURE: self.water_temperature,
            "enabled": self.enabled,
            "away": self.away,
            "longer_cycles": self.longer_cycles,
            CONF_PV_ENTITY: self._sun_entity,
            "sun": self._sun.snapshot(),
            "fire": self.fire.snapshot(),
        }


def settings_entity_renamed(hass: HomeAssistant, old: str, new: str) -> None:
    """Tell the loaded settings that one of their sensors gets a new entity ID."""
    if (settings := hass.data.get(_SETTINGS)) is not None:
        settings.entity_renamed(old, new)


def _settings_entry(hass: HomeAssistant) -> ConfigEntry | None:
    return next((entry for entry in hass.config_entries.async_entries(DOMAIN) if is_settings_entry(entry)), None)


async def async_get_settings(hass: HomeAssistant) -> GlobalSettings:
    """Return the settings, loading them once for all rooms, whichever entry starts first."""
    async with hass.data.setdefault(_LOCK, asyncio.Lock()):
        if _SETTINGS not in hass.data:
            settings = GlobalSettings(hass)
            await settings.async_load()
            entry = _settings_entry(hass)
            settings.apply(entry.options if entry else {})
            hass.data[_SETTINGS] = settings
    return hass.data[_SETTINGS]


async def _async_refresh_rooms(hass: HomeAssistant) -> None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if is_room_entry(entry) and entry.state is ConfigEntryState.LOADED:
            await entry.runtime_data.async_refresh()


async def async_set_control(hass: HomeAssistant, enabled: bool) -> None:
    """Switch What the Heat on or off as a whole.

    Off, everything is handed back once: the thermostats get their targets, the circuits are
    switched on and the heat pump goes back to its own mode. Then every entry stops writing.
    """
    settings = await async_get_settings(hass)
    if settings.enabled == enabled:
        return
    _LOGGER.warning("What the Heat control switched %s", "on" if enabled else "off: handing everything back")
    await settings.async_set_enabled(enabled)
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        coordinator = entry.runtime_data
        if not enabled:
            await coordinator.async_release()
        coordinator.runner.set_suspended(not enabled)
        await coordinator.async_refresh()


async def async_set_away(hass: HomeAssistant, away: bool) -> None:
    """Start or end being away, and let the running rooms act on it right away."""
    settings = await async_get_settings(hass)
    if settings.away == away:
        return
    _LOGGER.info("Away switched %s", "on" if away else "off")
    await settings.async_set_away(away)
    await _async_refresh_rooms(hass)


async def async_apply_settings(hass: HomeAssistant, options: Mapping[str, Any]) -> None:
    """Use changed settings, and let the running rooms act on them right away."""
    settings = await async_get_settings(hass)
    settings.apply(options)
    await _async_refresh_rooms(hass)


def register_services(hass: HomeAssistant, settings: GlobalSettings) -> None:
    """Add the service that changes the water temperature, once for all rooms."""
    if hass.services.has_service(DOMAIN, SERVICE_SET_WATER_TEMPERATURE):
        return

    async def set_water_temperature(call: ServiceCall) -> None:
        await settings.async_set_water_temperature(call.data[ATTR_TEMPERATURE])
        await _async_refresh_rooms(hass)

    hass.services.async_register(DOMAIN, SERVICE_SET_WATER_TEMPERATURE, set_water_temperature, _WATER_SCHEMA)

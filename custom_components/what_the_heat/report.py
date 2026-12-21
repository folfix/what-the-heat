"""A full report of the last days in one file, for evaluating the rooms elsewhere.

It holds the raw history of the thermostats, the outdoor and PV sensors, the circuits, the
heat source and the rooms' own entities from the recorder, and everything each room has
learned. Entity names and room
titles stay in it, so it belongs to the owner, not to the public repository.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Any

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.http import KEY_HASS
from homeassistant.helpers.json import json_bytes
from homeassistant.util import dt as dt_util

from .const import (
    CIRCUIT_ENTITY_KEYS,
    CONF_THERMOSTAT,
    ROOM_ENTITY_KEYS,
    DOMAIN,
    VERSION,
    is_circuit_entry,
    is_room_entry,
    is_settings_entry,
)
from .coordinator import is_climate, merged_config
from .settings import async_get_settings

REPORT_URL = f"/api/{DOMAIN}/report"
HEAT_PUMP_URL = f"/api/{DOMAIN}/heat_pump"
DEFAULT_DAYS = 7
MAX_DAYS = 30
# The rooms' own entities worth having over time. The others follow from these.
ROOM_KEYS = (
    "mode",
    "status",
    "problem",
    "target",
    "valve_requested",
    "duty",
    "requested_setpoint",
    "integral",
    "sun_correction",
    "outdoor_correction",
    "fire_correction",
    "water_temperature",
)
CIRCUIT_KEYS = ("circuit_mode", "circuit_setpoint", "circuit_water", "circuit_status", "circuit_problem")
HOUSE_KEYS = (
    "control",
    "longer_cycles",
    "heat_source_mode",
    "heat_pump_target",
    "heat_source_status",
    "heat_source_problem",
    "fire",
)
# What the controller reads from a thermostat, besides its state. The preset shows whether
# the valve was driven by presets and when someone set the thermostat by hand.
THERMOSTAT_ATTRIBUTES = ("current_temperature", "temperature", "hvac_action", "preset_mode")
# What the controller saw behind its corrections: the share of full sun, and how much
# colder than usual it was outside.
ROOM_ATTRIBUTES = {
    # How much of the planned heat an open minute delivered with the water arriving then.
    "duty": ("credit",),
    "sun_correction": ("sun_pct",),
    "outdoor_correction": ("colder_than_usual",),
    "fire_correction": ("burning",),
}
# What the heat source and the circuits saw behind their decisions.
OWN_ATTRIBUTES = {
    "circuit_setpoint": (
        "valve_setpoint",
        "water_aimed_at",
        "sensor_correction",
        "learned_correction",
        "learning_correction",
        "highest_duty",
        "neediest_room",
    ),
    "circuit_water": ("measured",),
    "circuit_status": ("wants_on",),
    "heat_pump_target": (
        "need",
        "full_target",
        "margin",
        "buffer_top",
        "hot_water",
        "defrost",
        "disturbed",
        "heat_pump_water",
        "reference_water",
        "buffer_correction",
    ),
    "fire": ("jacket_temperature", "pump"),
}
HEAT_PUMP_ATTRIBUTES = ("temperature", "current_temperature")
# A thermostat entity standing for a circuit: its target is the valve's setpoint, its state the switch.
CIRCUIT_THERMOSTAT_ATTRIBUTES = ("temperature", "current_temperature", "hvac_action")
_REGISTERED = f"{DOMAIN}_report_registered"


def _value(value: Any) -> Any:
    """Numbers as numbers, rounded to keep the file small, and anything else as it is."""
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return value


def _rows(states: list[State], attributes: tuple[str, ...]) -> list[list[Any]]:
    return [
        [round(state.last_updated.timestamp()), _value(state.state), *(state.attributes.get(name) for name in attributes)]
        for state in states
    ]


async def _async_history(
    hass: HomeAssistant, start: datetime, end: datetime, attributes: dict[str, tuple[str, ...]]
) -> dict[str, list[list[Any]]] | None:
    """Return the recorded rows of each entity, with the given attributes, or None without a recorder."""
    if "recorder" not in hass.config.components:
        return None
    from homeassistant.components.recorder import get_instance, history  # noqa: PLC0415

    if not attributes:
        return {}
    # Every recorded change, attributes included, and the state at the start.
    states = await get_instance(hass).async_add_executor_job(
        history.get_significant_states, hass, start, end, sorted(attributes), None, True, False, False, False
    )
    return {entity_id: _rows(rows, attributes[entity_id]) for entity_id, rows in states.items()}


async def async_build_report(hass: HomeAssistant, days: int = DEFAULT_DAYS) -> dict[str, Any]:
    """Collect the last days of all rooms into one record."""
    end = dt_util.utcnow()
    start = end - timedelta(days=days)
    settings = await async_get_settings(hass)
    registry = er.async_get(hass)
    rooms: list[dict[str, Any]] = []
    circuits: list[dict[str, Any]] = []
    heat_source: dict[str, Any] | None = None
    # The entities whose history goes in, each with the attributes worth keeping.
    shared_entities = (
        settings.outdoor_entity,
        settings.pv_entity,
        settings.buffer_entity,
        settings.hot_water_entity,
        settings.defrost_entity,
        settings.electricity_entity,
        settings.heat_entity,
        settings.fireplace_entity,
        settings.fireplace_pump_entity,
        *settings.report_entities,
    )
    attributes: dict[str, tuple[str, ...]] = {entity: () for entity in shared_entities if entity}
    if settings.heat_pump_entity:
        attributes[settings.heat_pump_entity] = HEAT_PUMP_ATTRIBUTES

    def own_entities(entry_id: str, keys: tuple[str, ...]) -> dict[str, str]:
        entities = {
            item.translation_key: item.entity_id
            for item in er.async_entries_for_config_entry(registry, entry_id)
            if item.translation_key in keys
        }
        for key, entity in entities.items():
            attributes[entity] = OWN_ATTRIBUTES.get(key, ())
        return entities

    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        if is_settings_entry(entry):
            house = entry.runtime_data
            heat_source = {
                "entities": own_entities(entry.entry_id, HOUSE_KEYS),
                **house.snapshot(),
                "cycles": house.details() if house.has_compressor else None,
            }
            continue
        if is_circuit_entry(entry):
            config = merged_config(entry)
            for key in CIRCUIT_ENTITY_KEYS:
                if config.get(key):
                    attributes[config[key]] = CIRCUIT_THERMOSTAT_ATTRIBUTES if is_climate(config[key]) else ()
            circuits.append(
                {
                    "title": entry.title,
                    "entry_id": entry.entry_id,
                    "config": config,
                    "entities": own_entities(entry.entry_id, CIRCUIT_KEYS),
                    **entry.runtime_data.snapshot(),
                }
            )
            continue
        if not is_room_entry(entry):
            continue
        coordinator = entry.runtime_data
        config = merged_config(entry)
        entities = {
            item.translation_key: item.entity_id
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
            if item.translation_key in ROOM_KEYS
        }
        attributes[config[CONF_THERMOSTAT]] = THERMOSTAT_ATTRIBUTES
        # The temperatures of the presets that open and close the valve.
        for key in ROOM_ENTITY_KEYS:
            if config.get(key):
                attributes[config[key]] = ()
        for key, entity in entities.items():
            attributes[entity] = ROOM_ATTRIBUTES.get(key, ())
        rooms.append(
            {
                "title": entry.title,
                "entry_id": entry.entry_id,
                "thermostat": config[CONF_THERMOSTAT],
                "entities": entities,
                "config": config,
                "runner": coordinator.runner.snapshot(),
                "learned": asdict(coordinator.runner.learned()),
                "today": coordinator.log.today,
                "days": coordinator.log.rows,
            }
        )
    return {
        "report": {
            "integration_version": VERSION,
            "home_assistant_version": HA_VERSION,
            "created": end.isoformat(),
            "start": start.isoformat(),
            "days": days,
            "time_zone": hass.config.time_zone,
            # Solar time is UTC plus this many hours. Rounded, so that it does not give the place away.
            "solar_offset_h": round(hass.config.longitude / 15.0, 1),
            # The columns of each entity's rows in history. Times are seconds since 1970 in UTC.
            "history_columns": {entity: ["time", "state", *names] for entity, names in sorted(attributes.items())},
        },
        "shared": settings.snapshot(),
        "heat_source": heat_source,
        "circuits": circuits,
        "rooms": rooms,
        "history": await _async_history(hass, start, end, attributes),
    }


class ReportView(HomeAssistantView):
    """Hands out the report as a file, to the page or any signed-in client."""

    url = REPORT_URL
    name = f"api:{DOMAIN}:report"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        """Return the report of the last days, by default 7."""
        try:
            days = min(MAX_DAYS, max(1, int(request.query.get("days", DEFAULT_DAYS))))
        except ValueError:
            return self.json_message("days must be a whole number", HTTPStatus.BAD_REQUEST)
        report = await async_build_report(request.app[KEY_HASS], days)
        name = f"what-the-heat-report-{dt_util.now().date().isoformat()}.json"
        return web.Response(
            body=json_bytes(report),
            content_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )


class HeatPumpView(HomeAssistantView):
    """Hands out the heat pump's cycles and what they cost, to the page's Heat pump tab."""

    url = HEAT_PUMP_URL
    name = f"api:{DOMAIN}:heat_pump"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        """Return the measurements, or that there are none without a compressor entity."""
        for entry in request.app[KEY_HASS].config_entries.async_entries(DOMAIN):
            if is_settings_entry(entry) and entry.state is ConfigEntryState.LOADED:
                return web.Response(body=json_bytes(entry.runtime_data.details()), content_type="application/json")
        return self.json({"available": False})


def register_report(hass: HomeAssistant) -> None:
    """Make the report and the heat pump's measurements available, once. A route cannot be removed, so it stays across reloads."""
    if hass.http is None or hass.data.get(_REGISTERED):
        return
    hass.http.register_view(ReportView())
    hass.http.register_view(HeatPumpView())
    hass.data[_REGISTERED] = True

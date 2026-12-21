"""Measures the heat pump's past from the recorder.

Without it, a comparison of longer cycles with the heat pump's own control would have to wait
for weeks of the latter. The recorder keeps the last days of the heat pump's own entities, so
they go through the same measurements as the live readings.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DOMAIN, HOT_WATER_STATES
from .coordinator import _is_available, _number
from .core.heat_pump_log import HeatPumpLog, Series, replay

if TYPE_CHECKING:
    from .house import HouseCoordinator

# As far back as a recorder with the usual settings goes, and a little further.
HISTORY_DAYS = 14
# The measurements begin once each of these has been recorded.
NEEDED = ("compressor", "electricity", "heat")


async def async_measure_history(hass: HomeAssistant, house: HouseCoordinator) -> HeatPumpLog:
    """Return the measurements of the days the recorder still has, until now."""
    from homeassistant.components.recorder import get_instance, history  # noqa: PLC0415

    from .house import COMPARED, LOGGER, compressor_runs, energy_factor, local_date  # noqa: PLC0415

    settings = house.settings
    registry = er.async_get(hass)
    entry_id = house.config_entry.entry_id

    def own(key: str) -> str | None:
        return registry.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_{key}")

    def scaled(factor: float) -> Callable[[State], float | None]:
        def value(state: State) -> float | None:
            number = _number(state.state)
            return None if number is None else number * factor

        return value

    counted = {status.value for status in COMPARED}
    target = own("heat_pump_target")
    sources: dict[str, tuple[str | None, Callable[[State], Any]]] = {
        "compressor": (settings.compressor_entity, compressor_runs),
        "hot_water": (settings.hot_water_entity, lambda state: state.state in HOT_WATER_STATES),
        "defrost": (settings.defrost_entity, lambda state: state.state == "on"),
        "electricity": (settings.electricity_entity, scaled(energy_factor(hass.states.get(settings.electricity_entity)))),
        "heat": (settings.heat_entity, scaled(energy_factor(hass.states.get(settings.heat_entity)))),
        "outdoor": (settings.outdoor_entity, scaled(1.0)),
        "target": (target, scaled(1.0)),
        "asked": (target, scaled(1.0)),
        "counted": (own("heat_source_status"), lambda state: state.state in counted),
    }
    end = dt_util.utcnow()
    start = end - timedelta(days=HISTORY_DAYS)
    entities = sorted({entity for entity, _value in sources.values() if entity})

    def measure() -> tuple[HeatPumpLog, int]:
        # Every recorded change, without attributes, and the state at the start.
        states = history.get_significant_states(hass, start, end, entities, None, True, False, False, True)
        series: dict[str, Series] = {}
        for name, (entity, value) in sources.items():
            if entity:
                series[name] = [
                    (state.last_updated.timestamp(), value(state) if _is_available(state) else None)
                    for state in states.get(entity, [])
                ]
        log = HeatPumpLog()
        if not all(series.get(name) for name in NEEDED):
            return log, 0
        first = max(start.timestamp(), *(series[name][0][0] for name in NEEDED))
        return log, replay(log, series, first, end.timestamp(), local_date)

    began = time.monotonic()
    log, minutes = await get_instance(hass).async_add_executor_job(measure)
    LOGGER.info("Measured %.1f days of the heat pump's past in %.1f s", minutes / 1440.0, time.monotonic() - began)
    return log

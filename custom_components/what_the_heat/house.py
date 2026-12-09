"""The heat source of the whole house: the fireplace, the buffer and the heat pump.

It runs with the shared settings entry. Every minute it works out whether the fireplace
burns, for the rooms, and asks the heat pump for the water the circuits need.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components import persistent_notification
from homeassistant.components.climate import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_HVAC_MODE,
    ATTR_HVAC_MODES,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    ATTR_TARGET_TEMP_STEP,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_TEMPERATURE,
)
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.const import ATTR_TEMPERATURE, STATE_ON
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import DOMAIN, HOT_WATER_STATES, SAVE_INTERVAL_S, STORAGE_VERSION, UPDATE_INTERVAL_S
from .coordinator import _number, async_send_command, available_state, read_number
from .core.heat_source import (
    NOT_FOLLOWING,
    CircuitNeed,
    HeatPumpReading,
    HeatSourceCommand,
    HeatSourceCommandKind,
    HeatSourceConfig,
    HeatSourceRunner,
    HeatSourceStep,
)
from .core.runner import Mode
from .settings import GlobalSettings

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

LOGGER = logging.getLogger(__package__)
# The water temperature can be set only once the heat pump reports heat mode, which keeps
# its own last temperature until then, so it is read again this soon after switching.
MODE_FOLLOW_UP_S = 10.0


@dataclass(frozen=True)
class HouseData:
    """The latest state of the heat source, for the entities."""

    step: HeatSourceStep | None  # None without a heat pump
    reading: HeatPumpReading | None
    fire: bool | None
    jacket: float | None
    fire_pump: bool | None
    buffer_top: float | None  # corrected
    hot_water: bool | None
    defrost: bool | None = None


async def async_hand_back_heat_pump(hass: HomeAssistant, entity_id: str, config: HeatSourceConfig | None = None) -> None:
    """Give the heat pump its own mode back, if it is still in the mode it was controlled in."""
    config = config or HeatSourceConfig()
    reading = read_heat_pump(hass, entity_id)
    fallback = config.fallback_mode(reading.hvac_modes)
    if reading.hvac_mode == config.control_mode and fallback is not None:
        await async_send_command(hass, CLIMATE_DOMAIN, SERVICE_SET_HVAC_MODE, entity_id, {ATTR_HVAC_MODE: fallback})


def read_heat_pump(hass: HomeAssistant, entity_id: str) -> HeatPumpReading:
    """Translate the heat pump's climate entity. Everything is empty while it is unavailable."""
    state = available_state(hass, entity_id)
    if state is None:
        return HeatPumpReading()
    attributes = state.attributes
    return HeatPumpReading(
        hvac_mode=state.state,
        target=_number(attributes.get(ATTR_TEMPERATURE)),
        hvac_modes=tuple(str(mode) for mode in attributes.get(ATTR_HVAC_MODES) or ()),
        min_temp=_number(attributes.get(ATTR_MIN_TEMP)),
        max_temp=_number(attributes.get(ATTR_MAX_TEMP)),
        current=_number(attributes.get(ATTR_CURRENT_TEMPERATURE)),
        target_step=_number(attributes.get(ATTR_TARGET_TEMP_STEP)),
    )


def _corrected(value: float | None, offset: float) -> float | None:
    """Add a sensor's correction to its reading."""
    return None if value is None else value + offset


class HouseCoordinator(DataUpdateCoordinator[HouseData]):
    """Runs the heat source every minute. Failures are logged and retried, never raised."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, settings: GlobalSettings) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="Heat source",
            update_interval=timedelta(seconds=UPDATE_INTERVAL_S),
        )
        self.settings = settings
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.heat_source")
        self.runner: HeatSourceRunner
        self._last_save_s = dt_util.utcnow().timestamp()
        self._notified = False
        self._follow_up: CALLBACK_TYPE | None = None

    @property
    def has_heat_pump(self) -> bool:
        """Return whether a heat pump is configured."""
        return self.settings.heat_pump_entity is not None

    async def async_load(self) -> None:
        """Restore the state saved before a restart."""
        stored = (await self._store.async_load() or {}).get("runner", {})
        self.runner = HeatSourceRunner(
            HeatSourceConfig(max_water=self.settings.max_water, buffer_offset=self.settings.buffer_offset),
            Mode(stored.get("mode", Mode.ACTIVE.value)),
            margin=stored.get("margin"),
            writes=stored.get("writes", 0),
            buffer_learned=stored.get("buffer_learned"),
            buffer_start=stored.get("buffer_start"),
            margin_raise_s=stored.get("margin_raise_s", 0.0),
            margin_lower_s=stored.get("margin_lower_s", 0.0),
            margin_rules=stored.get("margin_rules"),
        )

    def snapshot(self) -> dict[str, Any]:
        """Return everything worth keeping across a restart."""
        return {"runner": self.runner.snapshot()}

    def _needs(self) -> list[CircuitNeed]:
        from .circuit_coordinator import running_circuits  # noqa: PLC0415
        from .core.circuit import CircuitStatus  # noqa: PLC0415

        needs = []
        for circuit in running_circuits(self.hass):
            data = circuit.data
            if data is not None and data.step.need is not None:
                running = data.step.status is not CircuitStatus.SWITCHED_OFF
                needs.append(CircuitNeed(data.step.need, data.step.below, running))
        return needs

    def _read_on(self, entity_id: str | None) -> bool | None:
        state = available_state(self.hass, entity_id)
        return None if state is None else state.state == STATE_ON

    async def _async_update_data(self) -> HouseData:
        settings = self.settings
        now_s = dt_util.utcnow().timestamp()
        jacket = _corrected(read_number(self.hass, settings.fireplace_entity), settings.fireplace_offset)
        fire_pump = self._read_on(settings.fireplace_pump_entity)
        fire = settings.fire.update(now_s, jacket, fire_pump) if settings.has_fireplace else None
        if fire:
            settings.save_soon()
        # The heat source corrects the buffer top, learning its correction.
        raw_buffer = read_number(self.hass, settings.buffer_entity)
        buffer_top = _corrected(raw_buffer, settings.buffer_offset)
        hot_water_state = available_state(self.hass, settings.hot_water_entity)
        hot_water = None if hot_water_state is None else hot_water_state.state in HOT_WATER_STATES
        defrost = self._read_on(settings.defrost_entity)
        step = reading = None
        self.runner.set_suspended(not settings.enabled)
        if settings.heat_pump_entity is not None:
            reading = read_heat_pump(self.hass, settings.heat_pump_entity)
            step = self.runner.step(now_s, self._needs(), reading, raw_buffer, hot_water, fire, defrost)
            buffer_top = step.buffer_top
            LOGGER.debug(
                "heat source: mode=%s status=%s need=%s margin=%s target=%s pump=%s/%s water=%s buffer=%s "
                "hot_water=%s defrost=%s disturbed=%s fire=%s commands=%d",
                step.mode.value,
                step.status.value,
                step.need,
                step.margin,
                step.target,
                reading.hvac_mode,
                reading.target,
                reading.current,
                buffer_top,
                hot_water,
                defrost,
                step.disturbed,
                fire,
                len(step.commands),
            )
            for command in step.commands:
                await self._async_execute(command)
            control = self.runner.config.control_mode
            if any(command.kind is HeatSourceCommandKind.SET_MODE and command.mode == control for command in step.commands):
                self._schedule_follow_up()
            self._update_notification(NOT_FOLLOWING in step.problems)
            if now_s - self._last_save_s >= SAVE_INTERVAL_S:
                self._last_save_s = now_s
                self._store.async_delay_save(self.snapshot, 1)
        # The circuits hold their timers while the heat pump is away or the buffer recovers.
        settings.heat_source_disturbed = step is not None and step.disturbed
        settings.heat_pump_reference = None if step is None else step.reference
        return HouseData(step, reading, fire, jacket, fire_pump, buffer_top, hot_water, defrost)

    def _schedule_follow_up(self) -> None:
        if self._follow_up is not None:
            self._follow_up()

        @callback
        def _follow_up(_now: Any) -> None:
            self._follow_up = None
            self.hass.async_create_task(self.async_refresh())

        self._follow_up = async_call_later(self.hass, MODE_FOLLOW_UP_S, _follow_up)

    async def _async_execute(self, command: HeatSourceCommand) -> None:
        entity_id = self.settings.heat_pump_entity
        if command.kind is HeatSourceCommandKind.SET_MODE:
            service, data = SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: command.mode}
        else:
            service, data = SERVICE_SET_TEMPERATURE, {ATTR_TEMPERATURE: command.temperature}
        await async_send_command(self.hass, CLIMATE_DOMAIN, service, entity_id, data)

    def _update_notification(self, not_following: bool) -> None:
        if not_following == self._notified:
            return
        self._notified = not_following
        notification_id = f"{DOMAIN}_heat_source"
        if not not_following:
            persistent_notification.async_dismiss(self.hass, notification_id)
            return
        LOGGER.warning("%s does not follow commands", self.settings.heat_pump_entity)
        persistent_notification.async_create(
            self.hass,
            "The heat pump is not following commands.",
            title="What the Heat: heat source",
            notification_id=notification_id,
        )

    async def async_set_mode(self, mode: Mode) -> None:
        """Change who is in charge of the heat pump, and act on it right away."""
        LOGGER.info("heat source: mode %s -> %s", self.runner.mode.value, mode.value)
        self.runner.set_mode(mode)
        await self.async_refresh()
        await self._store.async_save(self.snapshot())

    async def async_release(self, hand_back: bool = True) -> None:
        """Stop controlling the heat pump, and with `hand_back` give it back its own mode, usually its weather curve."""
        if self._follow_up is not None:
            self._follow_up()
            self._follow_up = None
        await self._store.async_save(self.snapshot())
        self.settings.fire.update(dt_util.utcnow().timestamp(), None, None)
        persistent_notification.async_dismiss(self.hass, f"{DOMAIN}_heat_source")
        entity_id = self.settings.heat_pump_entity
        if not hand_back or entity_id is None or self.runner.mode is not Mode.ACTIVE or self.runner.suspended:
            return
        await async_hand_back_heat_pump(self.hass, entity_id, self.runner.config)

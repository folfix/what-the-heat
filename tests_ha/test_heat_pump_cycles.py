"""Longer heat pump cycles and their measurements inside Home Assistant, with stand-in entities."""

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.what_the_heat.const import (
    CONF_COMPRESSOR_ENTITY,
    CONF_CYCLE_BAND,
    CONF_ELECTRICITY_ENTITY,
    CONF_HEAT_ENTITY,
    CONF_HEAT_PUMP_ENTITY,
    CONF_OUTDOOR_ENTITY,
)
from custom_components.what_the_heat.house import compressor_runs, energy_factor

from test_heat_source import HEAT_PUMP, MODES, STATUS, TARGET, add_circuit, climate_calls, set_valve  # noqa: F401
from test_integration import add_room, add_settings, set_thermostat, tick

COMPRESSOR = "sensor.compressor_speed"
ELECTRICITY = "sensor.heat_pump_electricity"
HEAT = "sensor.heat_pump_heat"
OUTDOOR = "sensor.outdoor"
SWITCH = "switch.what_the_heat_longer_heat_pump_cycles"
STARTS = "sensor.what_the_heat_compressor_starts_today"
RUN = "sensor.what_the_heat_average_compressor_run_today"
COP = "sensor.what_the_heat_heating_cop_today"
ENTITIES = {
    CONF_HEAT_PUMP_ENTITY: HEAT_PUMP,
    CONF_COMPRESSOR_ENTITY: COMPRESSOR,
    CONF_ELECTRICITY_ENTITY: ELECTRICITY,
    CONF_HEAT_ENTITY: HEAT,
    CONF_OUTDOOR_ENTITY: OUTDOOR,
}


class Pump:
    """A stand-in heat pump that takes the targets it is given."""

    def __init__(self, hass: HomeAssistant, calls, freezer) -> None:
        self.hass, self.calls, self.freezer = hass, calls, freezer
        self.electricity, self.heat = 1000.0, 3_000_000.0
        self.speed, self.water, self.target = 0, 33.0, 35.0

    def show(self) -> None:
        if self.calls["temperature"]:
            self.target = self.calls["temperature"][-1].data["temperature"]
        states = self.hass.states
        attributes = {"hvac_modes": MODES, "min_temp": 25, "max_temp": 55}
        states.async_set(HEAT_PUMP, "heat", {**attributes, "current_temperature": self.water, "temperature": self.target})
        states.async_set(ELECTRICITY, str(self.electricity), {"unit_of_measurement": "kWh", "device_class": "energy"})
        states.async_set(HEAT, str(self.heat), {"unit_of_measurement": "Wh", "device_class": "energy"})
        states.async_set(OUTDOOR, "7.0", {"unit_of_measurement": "°C", "device_class": "temperature"})
        states.async_set(COMPRESSOR, str(self.speed), {"unit_of_measurement": "Hz"})

    async def minutes(self, settings, count: int, speed: int, water: float) -> None:
        self.speed, self.water = speed, water
        for _ in range(count):
            self.freezer.tick(60)
            if speed:
                self.electricity += 0.02
                self.heat += 60.0
            self.show()
            await self.hass.async_block_till_done()
            await tick(self.hass, settings)


@pytest.fixture
def pump(hass: HomeAssistant, climate_calls, freezer) -> Pump:  # noqa: F811
    pump = Pump(hass, climate_calls, freezer)
    set_valve(hass)
    pump.show()
    return pump


async def switch(hass: HomeAssistant, on: bool) -> None:
    await hass.services.async_call("switch", "turn_on" if on else "turn_off", {"entity_id": SWITCH}, blocking=True)
    await hass.async_block_till_done()


async def test_no_switch_without_a_compressor(hass: HomeAssistant, pump: Pump) -> None:
    await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    assert hass.states.get(SWITCH) is None
    assert hass.states.get(STARTS) is None


async def test_the_heat_pump_rests_only_while_the_switch_is_on(hass: HomeAssistant, pump: Pump) -> None:
    settings = await add_settings(hass, **ENTITIES)
    await add_circuit(hass, [])
    assert hass.states.get(SWITCH).state == "off"
    await pump.minutes(settings, 6, 30, 35.8)
    await pump.minutes(settings, 2, 0, 34.0)
    assert float(hass.states.get(TARGET).state) == 35.0

    await switch(hass, True)
    assert hass.states.get(SWITCH).state == "on"
    await pump.minutes(settings, 6, 30, 35.8)
    # The compressor stops, and the target drops at once, without waiting for the next minute.
    pump.speed, pump.water = 0, 34.0
    pump.show()
    await hass.async_block_till_done()
    assert pump.calls["temperature"][-1].data == {"entity_id": HEAT_PUMP, "temperature": 30.0}
    await pump.minutes(settings, 1, 0, 34.0)
    target = hass.states.get(TARGET)
    assert (target.state, target.attributes["full_target"], target.attributes["resting"]) == ("30.0", 35.0, True)
    assert hass.states.get(STATUS).state == "resting"
    # It starts by itself, and gets its full target back.
    await pump.minutes(settings, 1, 20, 29.8)
    assert pump.calls["temperature"][-1].data["temperature"] == 35.0
    assert hass.states.get(STATUS).state == "normal"

    await pump.minutes(settings, 6, 30, 35.8)
    await pump.minutes(settings, 2, 0, 34.0)
    assert pump.calls["temperature"][-1].data["temperature"] == 30.0
    await switch(hass, False)
    assert pump.calls["temperature"][-1].data["temperature"] == 35.0


async def test_the_band_and_the_switch_are_kept(hass: HomeAssistant, pump: Pump) -> None:
    settings = await add_settings(hass, **{**ENTITIES, CONF_CYCLE_BAND: 3})
    await add_circuit(hass, [])
    await switch(hass, True)
    await pump.minutes(settings, 6, 30, 35.8)
    await pump.minutes(settings, 1, 0, 34.0)
    assert pump.calls["temperature"][-1].data["temperature"] == 32.0
    assert await hass.config_entries.async_reload(settings.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"
    # A rest goes on after a reload.
    await pump.minutes(settings, 2, 0, 33.0)
    assert hass.states.get(STATUS).state == "resting"


async def test_a_run_warms_the_buffer_and_teaches_the_next_one(hass: HomeAssistant, pump: Pump) -> None:
    settings = await add_settings(hass, **ENTITIES)
    await add_circuit(hass, [])
    await switch(hass, True)
    # The buffer is still warm when the heat pump starts, so on its own it would stop at once.
    await pump.minutes(settings, 3, 0, 33.9)
    await pump.minutes(settings, 4, 30, 35.8)
    target = hass.states.get(TARGET)
    assert pump.calls["temperature"][-1].data["temperature"] == pytest.approx(37.9)
    assert (target.attributes["full_target"], target.attributes["lifting"]) == (35.0, True)
    assert target.attributes["learned_swing"] == 4.0
    # That run was short, so the next one is to warm the water by more.
    await pump.minutes(settings, 2, 0, 34.0)
    assert hass.states.get(TARGET).attributes["learned_swing"] == 5.0
    assert await hass.config_entries.async_reload(settings.entry_id)
    await hass.async_block_till_done()
    await pump.minutes(settings, 1, 0, 34.0)
    assert hass.states.get(TARGET).attributes["learned_swing"] == 5.0


async def test_the_sensors_show_the_cycles(hass: HomeAssistant, pump: Pump) -> None:
    settings = await add_settings(hass, **ENTITIES)
    await add_circuit(hass, [])
    for _ in range(4):
        await pump.minutes(settings, 5, 30, 35.8)
        await pump.minutes(settings, 4, 0, 34.0)
    assert hass.states.get(STARTS).state == "4"
    assert float(hass.states.get(RUN).state) == pytest.approx(5.0, abs=0.3)
    # 60 Wh of heat from every 20 Wh of electricity, although the counters have other units.
    assert float(hass.states.get(COP).state) == pytest.approx(3.0, abs=0.01)
    last = hass.states.get("sensor.what_the_heat_cop_of_the_last_run")
    assert float(last.state) == pytest.approx(3.0, abs=0.01)
    assert last.attributes["run_min"] == pytest.approx(5.0, abs=1.0)
    details = settings.runtime_data.details()
    assert details["available"] and details["energy"] and not details["longer_cycles"]
    assert details["band"] == 5.0
    assert details["today"]["starts"] == 4
    assert len(details["cycles"]) == 3
    assert details["comparison"]["rows"][0]["from"] == 6
    assert details["samples"][-1][3] == "off"


async def test_a_stop_of_home_assistant_keeps_the_rest_and_the_measurements(
    hass: HomeAssistant, hass_storage, pump: Pump
) -> None:
    settings = await add_settings(hass, **ENTITIES)
    await add_circuit(hass, [])
    await switch(hass, True)
    await pump.minutes(settings, 6, 30, 35.8)
    await pump.minutes(settings, 2, 0, 34.0)
    assert hass.states.get(STATUS).state == "resting"
    await hass.async_stop(force=True)
    assert hass_storage["what_the_heat.heat_source"]["data"]["runner"]["resting"] is True
    day = hass_storage["what_the_heat.heat_pump_log"]["data"]["day"]
    assert (day["starts"], day["rests"]) == (1, 1)
    assert hass_storage["what_the_heat.settings"]["data"]["longer_cycles"] is True


async def test_the_page_gets_the_measurements(hass: HomeAssistant, hass_client, hass_client_no_auth, pump: Pump) -> None:
    assert await async_setup_component(hass, "http", {})
    settings = await add_settings(hass, **ENTITIES)
    await add_circuit(hass, [])
    await pump.minutes(settings, 5, 30, 35.8)
    response = await (await hass_client()).get("/api/what_the_heat/heat_pump")
    assert response.status == 200
    details = await response.json()
    assert details["available"] and details["energy"]
    assert details["today"]["hours"] > 0
    assert (await (await hass_client_no_auth()).get("/api/what_the_heat/heat_pump")).status == 401


async def test_the_page_says_so_without_a_compressor(hass: HomeAssistant, hass_client, pump: Pump) -> None:
    assert await async_setup_component(hass, "http", {})
    set_thermostat(hass)
    await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await add_room(hass)
    details = await (await (await hass_client()).get("/api/what_the_heat/heat_pump")).json()
    assert details["available"] is False


async def test_the_days_before_are_measured_from_the_recorder(
    recorder_mock, hass: HomeAssistant, climate_calls, freezer  # noqa: F811
) -> None:
    now = dt_util.utcnow()
    freezer.move_to(now - timedelta(hours=10))
    pump = Pump(hass, climate_calls, freezer)
    set_valve(hass)
    pump.show()
    for _ in range(12):
        for speed, minutes in ((30, 5), (0, 5)):
            for _minute in range(minutes):
                freezer.tick(60)
                if speed:
                    pump.electricity += 0.02
                    pump.heat += 60.0
                pump.speed = speed
                pump.show()
        await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    settings = await add_settings(hass, **ENTITIES)
    await hass.async_block_till_done(wait_background_tasks=True)
    house = settings.runtime_data
    assert not house.reading_history
    own = house.log.comparison()["rows"][0]["own"]
    assert own["starts"] == pytest.approx(12, abs=1)
    assert own["cop"] == pytest.approx(3.0, abs=0.05)
    # The live readings go on from there.
    assert not house.log.is_empty
    await tick(hass, settings)
    assert house.details()["days"] or house.details()["today"]


async def test_reads_the_compressor_and_the_counters(hass: HomeAssistant) -> None:
    expected = {"on": True, "off": False, "0.0": False, "34": True, "unavailable?": None}
    for value, runs in expected.items():
        hass.states.async_set("sensor.any", value, {"unit_of_measurement": "MWh"})
        assert compressor_runs(hass.states.get("sensor.any")) is runs
    assert compressor_runs(None) is None
    assert energy_factor(hass.states.get("sensor.any")) == pytest.approx(1000.0)
    assert energy_factor(None) == 1.0

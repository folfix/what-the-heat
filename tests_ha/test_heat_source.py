"""Circuits, the heat pump and the fireplace inside Home Assistant, with stand-in entities."""

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.what_the_heat.const import (
    CONF_BUFFER_ENTITY,
    CONF_BUFFER_OFFSET,
    CONF_DEFROST_ENTITY,
    CONF_FIREPLACE_ENTITY,
    CONF_FIREPLACE_PUMP_ENTITY,
    CONF_HEAT_PUMP_ENTITY,
    CONF_HOT_WATER_ENTITY,
    CONF_KIND,
    CONF_MAX_SETPOINT,
    CONF_MAX_WATER,
    CONF_MIN_SETPOINT,
    CONF_RAISES_WATER,
    CONF_ROOMS,
    CONF_SETPOINT_ENTITY,
    CONF_SUPPLY_ENTITY,
    CONF_SUPPLY_OFFSET,
    CONF_SWITCH_ENTITY,
    CONF_VALVE_OPENING_ENTITY,
    DOMAIN,
    KIND_CIRCUIT,
)
from custom_components.what_the_heat.coordinator import merged_config
from custom_components.what_the_heat.report import async_build_report

from test_integration import (
    THERMOSTAT,
    CloudError,
    add_room,
    add_settings,
    failing_service,
    set_thermostat,
    start_flow,
    tick,
)

SUPPLY = "sensor.basement_supply"
VALVE = "number.basement_setpoint"
HEAT_PUMP = "climate.heat_pump"
BUFFER = "sensor.buffer_top"
HOT_WATER = "sensor.three_way_valve"
JACKET = "sensor.fireplace_jacket"
FIRE_PUMP = "binary_sensor.fireplace_pump"
DEFROST = "binary_sensor.heat_pump_defrost"
CIRCUIT_SETPOINT = "sensor.basement_requested_setpoint"
CIRCUIT_WATER = "sensor.basement_water_temperature"
CIRCUIT_MODE = "select.basement_mode"
ROOM_WATER = "sensor.pilot_water_temperature"
TARGET = "sensor.what_the_heat_heat_pump_water_temperature"
STATUS = "sensor.what_the_heat_status"
SOURCE_MODE = "select.what_the_heat_mode"
FIRE = "binary_sensor.what_the_heat_fire"
FIRE_CORRECTION = "sensor.pilot_fire_correction"
MODES = ["off", "auto", "cool", "heat"]


def set_valve(hass: HomeAssistant, setpoint: float = 32.0, supply: float = 31.5, entity_id: str = VALVE) -> None:
    hass.states.async_set(entity_id, str(setpoint), {"min": 10, "max": 50, "step": 1})
    hass.states.async_set(SUPPLY, str(supply), {"unit_of_measurement": "°C", "device_class": "temperature"})


def set_heat_pump(hass: HomeAssistant, mode: str = "auto", target: float | None = None) -> None:
    attributes = {"hvac_modes": MODES, "min_temp": 25, "max_temp": 55, "current_temperature": 33.0}
    if mode == "heat":
        attributes["temperature"] = target
    hass.states.async_set(HEAT_PUMP, mode, attributes)


@pytest.fixture
async def set_value_calls(hass: HomeAssistant):
    assert await async_setup_component(hass, "number", {})
    return async_mock_service(hass, "number", "set_value")


@pytest.fixture
async def climate_calls(hass: HomeAssistant):
    assert await async_setup_component(hass, "climate", {})
    return {
        "mode": async_mock_service(hass, "climate", "set_hvac_mode"),
        "temperature": async_mock_service(hass, "climate", "set_temperature"),
    }


async def add_circuit(hass: HomeAssistant, rooms: list[str], title: str = "Basement", **overrides) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=title,
        unique_id=f"circuit:{overrides.get(CONF_SUPPLY_ENTITY, SUPPLY)}",
        data={CONF_KIND: KIND_CIRCUIT},
        options={
            CONF_SUPPLY_ENTITY: SUPPLY,
            CONF_SETPOINT_ENTITY: VALVE,
            CONF_MIN_SETPOINT: 25,
            CONF_MAX_SETPOINT: 38,
            CONF_ROOMS: rooms,
            **overrides,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_add_a_circuit_with_its_rooms_through_the_form(hass: HomeAssistant, set_value_calls) -> None:
    set_thermostat(hass)
    set_valve(hass)
    await add_settings(hass)
    room = await add_room(hass)
    result = await start_flow(hass, "circuit")
    assert result["step_id"] == "circuit"
    form = {
        "name": "Basement",
        CONF_SUPPLY_ENTITY: SUPPLY,
        CONF_SETPOINT_ENTITY: VALVE,
        CONF_MIN_SETPOINT: 25,
        CONF_MAX_SETPOINT: 36,
        CONF_ROOMS: [room.entry_id],
    }
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**form, CONF_MIN_SETPOINT: 37})
    assert result["errors"] == {CONF_MIN_SETPOINT: "min_above_max"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Basement"
    await hass.async_block_till_done()
    assert hass.states.get(CIRCUIT_MODE).state == "active"
    assert hass.states.get(CIRCUIT_SETPOINT).state == "32.0"
    assert hass.states.get(CIRCUIT_WATER).state == "31.5"
    await tick(hass, room)
    water = hass.states.get(ROOM_WATER)
    assert water.state == "31.5"
    assert water.attributes["circuit"] == "Basement"
    assert set_value_calls == []


async def test_a_room_on_no_circuit_uses_the_page_setting(hass: HomeAssistant) -> None:
    set_thermostat(hass)
    set_valve(hass)
    await add_settings(hass)
    room = await add_room(hass)
    await add_circuit(hass, [])
    await tick(hass, room)
    assert hass.states.get(ROOM_WATER).state == "30.0"


async def test_a_valve_set_above_the_limit_is_brought_down(hass: HomeAssistant, set_value_calls) -> None:
    set_valve(hass, setpoint=40.0)
    await add_settings(hass, **{CONF_MAX_WATER: 36})
    await add_circuit(hass, [])
    assert set_value_calls[-1].data == {"entity_id": VALVE, "value": 36.0}


async def test_a_room_chosen_for_another_circuit_leaves_the_first(hass: HomeAssistant) -> None:
    set_thermostat(hass)
    set_valve(hass)
    await add_settings(hass)
    room = await add_room(hass)
    first = await add_circuit(hass, [room.entry_id])
    set_valve(hass, entity_id="number.ground_setpoint")
    hass.states.async_set("sensor.ground_supply", "33.0")
    result = await start_flow(hass, "circuit")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "name": "Ground floor",
            CONF_SUPPLY_ENTITY: "sensor.ground_supply",
            CONF_MIN_SETPOINT: 25,
            CONF_MAX_SETPOINT: 38,
            CONF_ROOMS: [room.entry_id],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert merged_config(first)[CONF_ROOMS] == []


async def test_the_heat_pump_is_switched_to_heat_and_asked_for_the_need(hass: HomeAssistant, climate_calls) -> None:
    set_valve(hass)
    set_heat_pump(hass, "auto")
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await add_circuit(hass, [])
    await tick(hass, settings)
    assert climate_calls["mode"][-1].data == {"entity_id": HEAT_PUMP, "hvac_mode": "heat"}
    set_heat_pump(hass, "heat", 30)
    await tick(hass, settings)
    assert climate_calls["temperature"][-1].data == {"entity_id": HEAT_PUMP, "temperature": 35.0}
    target = hass.states.get(TARGET)
    assert target.state == "35.0"
    assert target.attributes["need"] == 32.0
    assert target.attributes["margin"] == 3.0
    assert hass.states.get(STATUS).state == "normal"
    assert hass.states.get(SOURCE_MODE).state == "active"


async def test_the_heat_pump_never_gets_more_than_the_highest_water(hass: HomeAssistant, climate_calls) -> None:
    set_valve(hass, setpoint=34.0)
    set_heat_pump(hass, "heat", 30)
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP, CONF_MAX_WATER: 36})
    await add_circuit(hass, [])
    await tick(hass, settings)
    assert climate_calls["temperature"][-1].data["temperature"] == 36.0


async def test_without_circuits_the_heat_pump_is_left_alone(hass: HomeAssistant, climate_calls) -> None:
    set_heat_pump(hass, "auto")
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await tick(hass, settings)
    assert climate_calls["mode"] == []
    assert hass.states.get(STATUS).state == "handed_back"


async def test_disabling_gives_the_heat_pump_its_curve_back(hass: HomeAssistant, climate_calls) -> None:
    set_valve(hass)
    set_heat_pump(hass, "heat", 35)
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await add_circuit(hass, [])
    await tick(hass, settings)
    assert await hass.config_entries.async_set_disabled_by(settings.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()
    assert climate_calls["mode"][-1].data == {"entity_id": HEAT_PUMP, "hvac_mode": "auto"}


async def test_deleting_gives_the_heat_pump_its_curve_back(hass: HomeAssistant, climate_calls) -> None:
    set_valve(hass)
    set_heat_pump(hass, "heat", 35)
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await add_circuit(hass, [])
    await tick(hass, settings)
    await hass.config_entries.async_remove(settings.entry_id)
    await hass.async_block_till_done()
    assert climate_calls["mode"][-1].data == {"entity_id": HEAT_PUMP, "hvac_mode": "auto"}


async def test_a_reload_keeps_the_heat_pump_in_heat_mode(hass: HomeAssistant, climate_calls) -> None:
    set_valve(hass)
    set_heat_pump(hass, "heat", 35)
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await add_circuit(hass, [])
    await tick(hass, settings)
    assert await hass.config_entries.async_reload(settings.entry_id)
    await hass.async_block_till_done()
    assert all(call.data["hvac_mode"] == "heat" for call in climate_calls["mode"])


async def test_disabling_gives_an_esphome_samsung_heat_pump_heat_cool_back(hass: HomeAssistant, climate_calls) -> None:
    set_valve(hass)
    hass.states.async_set(
        HEAT_PUMP,
        "heat",
        {"hvac_modes": ["off", "heat_cool", "heat"], "min_temp": 25, "max_temp": 38, "current_temperature": 33.0, "temperature": 35},
    )
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await add_circuit(hass, [])
    await tick(hass, settings)
    assert await hass.config_entries.async_set_disabled_by(settings.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()
    assert climate_calls["mode"][-1].data == {"entity_id": HEAT_PUMP, "hvac_mode": "heat_cool"}


async def test_hand_back_mode_gives_the_heat_pump_its_curve_back(hass: HomeAssistant, climate_calls) -> None:
    set_valve(hass)
    set_heat_pump(hass, "heat", 35)
    await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await add_circuit(hass, [])
    await hass.services.async_call("select", "select_option", {"entity_id": SOURCE_MODE, "option": "handback"}, blocking=True)
    await hass.async_block_till_done()
    assert climate_calls["mode"][-1].data["hvac_mode"] == "auto"


async def test_the_fire_lets_the_heat_pump_wait_and_reaches_the_rooms(hass: HomeAssistant, climate_calls) -> None:
    set_thermostat(hass)
    set_valve(hass)
    set_heat_pump(hass, "heat", 35)
    hass.states.async_set(BUFFER, "34.0")
    hass.states.async_set(JACKET, "52.0")
    hass.states.async_set(FIRE_PUMP, "on")
    hass.states.async_set(HOT_WATER, "room")
    settings = await add_settings(
        hass,
        **{
            CONF_HEAT_PUMP_ENTITY: HEAT_PUMP,
            CONF_BUFFER_ENTITY: BUFFER,
            CONF_HOT_WATER_ENTITY: HOT_WATER,
            CONF_FIREPLACE_ENTITY: JACKET,
            CONF_FIREPLACE_PUMP_ENTITY: FIRE_PUMP,
        },
    )
    room = await add_room(hass)
    await add_circuit(hass, [room.entry_id])
    await tick(hass, settings)
    assert hass.states.get(FIRE).state == "on"
    assert hass.states.get(FIRE).attributes["jacket_temperature"] == 52.0
    assert hass.states.get(STATUS).state == "fire"
    assert climate_calls["temperature"][-1].data["temperature"] == 25.0
    assert hass.states.get(TARGET).attributes["hot_water"] is False
    await tick(hass, room)
    correction = hass.states.get(FIRE_CORRECTION)
    assert correction.state == "0.0"
    assert correction.attributes["burning"] is True


async def test_without_a_fireplace_the_rooms_know_nothing_about_fire(hass: HomeAssistant) -> None:
    set_thermostat(hass)
    await add_settings(hass)
    room = await add_room(hass)
    await tick(hass, room)
    assert hass.states.get(FIRE_CORRECTION).state == "unknown"
    assert hass.states.get(FIRE) is None


async def test_the_report_holds_the_circuits_and_the_heat_source(hass: HomeAssistant) -> None:
    set_thermostat(hass)
    set_valve(hass)
    set_heat_pump(hass, "heat", 35)
    await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP, CONF_BUFFER_ENTITY: BUFFER})
    room = await add_room(hass)
    await add_circuit(hass, [room.entry_id])
    report = await async_build_report(hass)
    circuit = report["circuits"][0]
    assert circuit["title"] == "Basement"
    assert circuit["config"][CONF_ROOMS] == [room.entry_id]
    assert circuit["entities"]["circuit_setpoint"] == CIRCUIT_SETPOINT
    assert report["heat_source"]["runner"]["mode"] == "active"
    assert report["rooms"][0]["thermostat"] == THERMOSTAT
    columns = report["report"]["history_columns"]
    assert columns[HEAT_PUMP] == ["time", "state", "temperature", "current_temperature"]
    assert SUPPLY in columns and VALVE in columns and BUFFER in columns
    assert columns[CIRCUIT_SETPOINT] == [
        "time",
        "state",
        "valve_setpoint",
        "water_aimed_at",
        "sensor_correction",
        "learned_correction",
        "learning_correction",
        "highest_duty",
        "neediest_room",
    ]
    assert columns[THERMOSTAT] == ["time", "state", "current_temperature", "temperature", "hvac_action", "preset_mode"]
    assert columns["sensor.pilot_duty"] == ["time", "state", "credit"]
    assert columns["sensor.basement_status"] == ["time", "state", "wants_on"]
    assert "number.pilot_target" in columns and "binary_sensor.pilot_valve_requested" in columns
    assert report["heat_source"]["entities"]["control"] == "switch.what_the_heat_control"


SWITCH = "switch.basement_circuit"
PRESET_THERMOSTAT = "climate.preset_thermostat"
COMFORT = "number.preset_thermostat_comfort"
SLEEP = "number.preset_thermostat_sleep"


@pytest.fixture
async def switch_calls(hass: HomeAssistant):
    assert await async_setup_component(hass, "switch", {})
    return {"on": async_mock_service(hass, "switch", "turn_on"), "off": async_mock_service(hass, "switch", "turn_off")}


async def test_the_circuit_is_switched_off_while_no_room_heats(hass: HomeAssistant, switch_calls) -> None:
    set_thermostat(hass, temperature=22.0, setpoint=18.0, action="idle")
    set_valve(hass)
    hass.states.async_set(SWITCH, "on")
    await add_settings(hass)
    room = await add_room(hass, **{"target": 21.0})
    circuit = await add_circuit(hass, [room.entry_id], **{"switch_entity": SWITCH})
    await tick(hass, room)
    await tick(hass, circuit)
    assert switch_calls["off"][-1].data == {"entity_id": SWITCH}
    hass.states.async_set(SWITCH, "off")
    await tick(hass, circuit)
    assert hass.states.get("sensor.basement_status").state == "switched_off"
    set_thermostat(hass, temperature=19.0, setpoint=24.0, action="heating")
    await tick(hass, room)
    await tick(hass, circuit)
    assert switch_calls["on"][-1].data == {"entity_id": SWITCH}


async def test_unloading_a_circuit_leaves_it_switched_on(hass: HomeAssistant, switch_calls) -> None:
    set_valve(hass)
    hass.states.async_set(SWITCH, "off")
    await add_settings(hass)
    circuit = await add_circuit(hass, [], **{"switch_entity": SWITCH})
    count = len(switch_calls["on"])
    assert await hass.config_entries.async_unload(circuit.entry_id)
    await hass.async_block_till_done()
    assert len(switch_calls["on"]) == count + 1


async def test_a_switch_whose_integration_fails_does_not_stop_the_circuit(hass: HomeAssistant, caplog) -> None:
    assert await async_setup_component(hass, "switch", {})
    failing_service(hass, "switch", "turn_off", CloudError("no connection to the controller"))
    set_thermostat(hass, temperature=22.0, setpoint=18.0, action="idle")
    set_valve(hass)
    hass.states.async_set(SWITCH, "on")
    await add_settings(hass)
    room = await add_room(hass, **{"target": 21.0})
    circuit = await add_circuit(hass, [room.entry_id], **{"switch_entity": SWITCH})
    await tick(hass, room)
    await tick(hass, circuit)
    assert circuit.runtime_data.last_update_success
    assert hass.states.get("sensor.basement_status").state != "unavailable"
    assert "Command to switch.basement_circuit failed: CloudError: no connection to the controller" in caplog.text


async def test_a_valve_whose_integration_fails_does_not_stop_the_circuit(hass: HomeAssistant, caplog) -> None:
    assert await async_setup_component(hass, "number", {})
    failing_service(hass, "number", "set_value", CloudError("cloud timeout"))
    set_valve(hass, setpoint=40.0)
    await add_settings(hass, **{CONF_MAX_WATER: 36})
    circuit = await add_circuit(hass, [])
    await tick(hass, circuit)
    assert circuit.runtime_data.last_update_success
    assert hass.states.get(CIRCUIT_MODE).state == "active"
    assert f"Command to {VALVE} failed: CloudError: cloud timeout" in caplog.text


async def test_a_switched_off_circuit_may_give_no_supply_temperature(hass: HomeAssistant, freezer, switch_calls) -> None:
    from datetime import timedelta  # noqa: PLC0415

    set_valve(hass)
    await add_settings(hass)
    # The controller shows no supply temperature while the circuit is off.
    hass.states.async_set(SWITCH, "off")
    hass.states.async_set(SUPPLY, "unknown")
    circuit = await add_circuit(hass, [], **{"switch_entity": SWITCH})
    for _ in range(4):
        await tick(hass, circuit)
        freezer.tick(timedelta(minutes=4))
    await tick(hass, circuit)
    assert "readings_missing" not in hass.states.get("binary_sensor.basement_problem").attributes["reasons"]
    assert hass.states.get("sensor.basement_status").state == "switched_off"
    # A gateway that drops off takes the switch with it, and that is reported.
    for entity_id in (SUPPLY, VALVE, SWITCH):
        hass.states.async_set(entity_id, "unavailable")
    for _ in range(4):
        await tick(hass, circuit)
        freezer.tick(timedelta(minutes=4))
    await tick(hass, circuit)
    problem = hass.states.get("binary_sensor.basement_problem")
    assert "readings_missing" in problem.attributes["reasons"]
    assert problem.attributes["unavailable"] == [SUPPLY, VALVE, SWITCH]


async def test_a_circuit_whose_devices_drop_off_reports_a_problem(hass: HomeAssistant, freezer, caplog) -> None:
    from datetime import timedelta  # noqa: PLC0415

    set_valve(hass)
    await add_settings(hass)
    circuit = await add_circuit(hass, [])
    await tick(hass, circuit)
    # A gateway that drops off the network takes the sensor and the valve with it.
    hass.states.async_set(SUPPLY, "unavailable")
    hass.states.async_set(VALVE, "unavailable")
    await tick(hass, circuit)
    for _ in range(2):
        freezer.tick(timedelta(minutes=4))
        await tick(hass, circuit)
    assert hass.states.get("binary_sensor.basement_problem").state == "off"
    freezer.tick(timedelta(minutes=4))
    await tick(hass, circuit)
    problem = hass.states.get("binary_sensor.basement_problem")
    assert problem.state == "on"
    assert problem.attributes["reasons"] == ["readings_missing"]
    assert problem.attributes["unavailable"] == [SUPPLY, VALVE]
    assert hass.states.get("sensor.basement_status").state == "no_readings"
    assert f"Basement: unavailable: {SUPPLY}, {VALVE}" in caplog.text
    set_valve(hass)
    freezer.tick(timedelta(minutes=1))
    await tick(hass, circuit)
    assert hass.states.get("binary_sensor.basement_problem").state == "off"


CIRCUIT_THERMOSTAT = "climate.basement_circuit"
BOTH = {CONF_SETPOINT_ENTITY: CIRCUIT_THERMOSTAT, CONF_SWITCH_ENTITY: CIRCUIT_THERMOSTAT}


def set_circuit_thermostat(
    hass: HomeAssistant,
    mode: str = "heat",
    setpoint: float = 32.0,
    lowest: float = 20.0,
    modes: tuple[str, ...] = ("off", "heat"),
    features: int = 385,
) -> None:
    """A circuit shown as one thermostat, as the TECH gateway does: target and heat/off."""
    hass.states.async_set(
        CIRCUIT_THERMOSTAT,
        mode,
        {
            "hvac_modes": list(modes),
            "min_temp": lowest,
            "max_temp": 45,
            "target_temp_step": 1,
            "temperature": setpoint,
            "current_temperature": 31.5,
            "supported_features": features,
        },
    )
    hass.states.async_set(SUPPLY, "31.5", {"unit_of_measurement": "°C", "device_class": "temperature"})


async def test_the_form_takes_a_thermostat_that_can_stand_for_the_circuit(hass: HomeAssistant, climate_calls) -> None:
    set_circuit_thermostat(hass, modes=("heat",), features=0)
    await add_settings(hass)
    result = await start_flow(hass, "circuit")
    form = {"name": "Basement", CONF_SUPPLY_ENTITY: SUPPLY, CONF_MIN_SETPOINT: 25, CONF_MAX_SETPOINT: 36, **BOTH}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["errors"] == {CONF_SETPOINT_ENTITY: "no_target_temperature", CONF_SWITCH_ENTITY: "no_heat_and_off"}
    set_circuit_thermostat(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].options[CONF_SWITCH_ENTITY] == CIRCUIT_THERMOSTAT


async def test_a_thermostat_sets_the_valve_and_switches_the_circuit(hass: HomeAssistant, climate_calls) -> None:
    def sent(kind: str) -> list[dict]:
        return [call.data for call in climate_calls[kind] if call.data["entity_id"] == CIRCUIT_THERMOSTAT]

    set_thermostat(hass, temperature=22.0, setpoint=18.0, action="idle")
    set_circuit_thermostat(hass, setpoint=40.0)
    await add_settings(hass, **{CONF_MAX_WATER: 36})
    room = await add_room(hass, **{"target": 21.0})
    circuit = await add_circuit(hass, [room.entry_id], **BOTH)
    await tick(hass, room)
    await tick(hass, circuit)
    assert sent("temperature")[-1] == {"entity_id": CIRCUIT_THERMOSTAT, "temperature": 36.0}
    assert sent("mode")[-1] == {"entity_id": CIRCUIT_THERMOSTAT, "hvac_mode": "off"}
    set_circuit_thermostat(hass, "off", setpoint=36.0)
    await tick(hass, circuit)
    assert hass.states.get("sensor.basement_status").state == "switched_off"
    assert hass.states.get(CIRCUIT_SETPOINT).attributes["valve_setpoint"] == 36.0
    set_thermostat(hass, temperature=19.0, setpoint=24.0, action="heating")
    await tick(hass, room)
    await tick(hass, circuit)
    assert sent("mode")[-1] == {"entity_id": CIRCUIT_THERMOSTAT, "hvac_mode": "heat"}


async def test_a_circuit_thermostat_keeps_to_its_own_lowest(hass: HomeAssistant, climate_calls) -> None:
    set_circuit_thermostat(hass, setpoint=26.0, lowest=28.0)
    await add_settings(hass)
    await add_circuit(hass, [], **{CONF_SETPOINT_ENTITY: CIRCUIT_THERMOSTAT})
    assert climate_calls["temperature"][-1].data == {"entity_id": CIRCUIT_THERMOSTAT, "temperature": 28.0}
    assert climate_calls["mode"] == []
    report = await async_build_report(hass)
    columns = report["report"]["history_columns"]
    assert columns[CIRCUIT_THERMOSTAT] == ["time", "state", "temperature", "current_temperature", "hvac_action"]


async def test_unloading_puts_a_circuit_thermostat_back_to_heat(hass: HomeAssistant, climate_calls) -> None:
    set_circuit_thermostat(hass, "off")
    await add_settings(hass)
    circuit = await add_circuit(hass, [], **BOTH)
    count = len(climate_calls["mode"])
    assert await hass.config_entries.async_unload(circuit.entry_id)
    await hass.async_block_till_done()
    assert len(climate_calls["mode"]) == count + 1
    assert climate_calls["mode"][-1].data == {"entity_id": CIRCUIT_THERMOSTAT, "hvac_mode": "heat"}


async def test_a_heat_pump_whose_integration_fails_does_not_stop_the_heat_source(hass: HomeAssistant, caplog) -> None:
    assert await async_setup_component(hass, "climate", {})
    failing_service(hass, "climate", "set_hvac_mode", CloudError("cloud timeout"))
    set_valve(hass)
    set_heat_pump(hass, "auto")
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await add_circuit(hass, [])
    await tick(hass, settings)
    assert settings.runtime_data.last_update_success
    assert hass.states.get(SOURCE_MODE).state == "active"
    assert f"Command to {HEAT_PUMP} failed: CloudError: cloud timeout" in caplog.text


async def test_the_heat_pump_waits_while_every_circuit_is_off(hass: HomeAssistant, climate_calls, freezer) -> None:
    from datetime import timedelta  # noqa: PLC0415

    set_valve(hass)
    set_heat_pump(hass, "heat", 35)
    hass.states.async_set(SWITCH, "off")
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    circuit = await add_circuit(hass, [], **{"switch_entity": SWITCH})
    for _ in range(4):
        freezer.tick(timedelta(minutes=5))
        await tick(hass, circuit)
        await tick(hass, settings)
    assert hass.states.get(STATUS).state == "idle"
    assert climate_calls["temperature"][-1].data["temperature"] == 25.0
    assert climate_calls["mode"] == []


def set_preset_thermostat(hass: HomeAssistant, preset: str = "custom", setpoint: float = 21.0) -> None:
    hass.states.async_set(
        PRESET_THERMOSTAT,
        "heat",
        {
            "current_temperature": 20.0,
            "temperature": setpoint,
            "hvac_action": "heating",
            "hvac_modes": ["off", "heat"],
            "preset_modes": ["custom", "comfort", "sleep", "away", "auto"],
            "preset_mode": preset,
            "min_temp": 5.0,
            "max_temp": 35.0,
            "target_temp_step": 0.5,
        },
    )
    hass.states.async_set(COMFORT, "26.0", {"min": 5, "max": 35, "step": 0.5})
    hass.states.async_set(SLEEP, "18.0", {"min": 5, "max": 35, "step": 0.5})


async def test_a_thermostat_with_presets_is_asked_which_ones_open_and_close(hass: HomeAssistant) -> None:
    set_preset_thermostat(hass)
    await add_settings(hass)
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Presets", "thermostat": PRESET_THERMOSTAT, "target": 21.0, "phase_offset": 0}
    )
    assert result["step_id"] == "presets"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"open_preset_entity": COMFORT, "closed_preset_entity": SLEEP, "open_preset": "comfort", "closed_preset": "sleep"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].data["open_preset_entity"] == COMFORT


async def test_presets_open_the_valve_and_keep_the_band(hass: HomeAssistant, set_value_calls) -> None:
    set_preset_thermostat(hass)
    assert await async_setup_component(hass, "climate", {})
    preset_calls = async_mock_service(hass, "climate", "set_preset_mode")
    await add_settings(hass)
    await add_room(
        hass,
        "Presets",
        PRESET_THERMOSTAT,
        **{"open_preset_entity": COMFORT, "closed_preset_entity": SLEEP, "open_preset": "comfort", "closed_preset": "sleep"},
    )
    written = {call.data["entity_id"]: call.data["value"] for call in set_value_calls}
    assert written == {COMFORT: 24.0, SLEEP: 18.0} or written == {COMFORT: 24.0}
    assert preset_calls[-1].data == {"entity_id": PRESET_THERMOSTAT, "preset_mode": "comfort"}


CONTROL = "switch.what_the_heat_control"


async def test_the_control_switch_hands_everything_back_once_and_then_leaves_it_alone(
    hass: HomeAssistant, climate_calls
) -> None:
    # The circuit switch is a helper here, so that the switch services stay real for the control switch.
    assert await async_setup_component(hass, "input_boolean", {})
    switch_calls = {
        "on": async_mock_service(hass, "input_boolean", "turn_on"),
        "off": async_mock_service(hass, "input_boolean", "turn_off"),
    }
    circuit_switch = "input_boolean.basement_circuit"
    set_thermostat(hass, temperature=19.0, setpoint=24.0, action="heating")
    set_valve(hass)
    set_heat_pump(hass, "heat", 35)
    hass.states.async_set(circuit_switch, "off")
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    room = await add_room(hass)
    circuit = await add_circuit(hass, [room.entry_id], **{"switch_entity": circuit_switch})
    assert hass.states.get(CONTROL).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": CONTROL}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(CONTROL).state == "off"
    assert climate_calls["temperature"][-1].data == {"entity_id": THERMOSTAT, "temperature": 21.0}
    assert climate_calls["mode"][-1].data == {"entity_id": HEAT_PUMP, "hvac_mode": "auto"}
    assert switch_calls["on"][-1].data == {"entity_id": circuit_switch}
    # Changed by hand afterwards, and left as it is.
    counts = (len(climate_calls["temperature"]), len(climate_calls["mode"]), len(switch_calls["on"]), len(switch_calls["off"]))
    set_thermostat(hass, temperature=19.0, setpoint=26.0, action="heating")
    set_heat_pump(hass, "heat", 40)
    hass.states.async_set(circuit_switch, "off")
    for entry in (room, circuit, settings):
        await tick(hass, entry)
    assert counts == (len(climate_calls["temperature"]), len(climate_calls["mode"]), len(switch_calls["on"]), len(switch_calls["off"]))
    # On again: control resumes.
    await hass.services.async_call("switch", "turn_on", {"entity_id": CONTROL}, blocking=True)
    await hass.async_block_till_done()
    await tick(hass, circuit)
    await tick(hass, settings)
    assert len(climate_calls["temperature"]) > counts[0]
    assert switch_calls["on"][-1].data == {"entity_id": circuit_switch}


AWAY = "switch.what_the_heat_away"
ROOM_TARGET = "number.pilot_target"


async def test_the_away_switch_keeps_the_rooms_at_17_and_their_own_targets(hass: HomeAssistant, climate_calls) -> None:
    set_thermostat(hass, temperature=19.0, setpoint=24.0, action="heating")
    set_valve(hass)
    await add_settings(hass)
    room = await add_room(hass)
    circuit = await add_circuit(hass, [room.entry_id])
    assert hass.states.get(AWAY).state == "off"
    assert [round(demand.error, 1) for demand in circuit.runtime_data._demands()] == [2.0]
    await hass.services.async_call("switch", "turn_on", {"entity_id": AWAY}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(AWAY).state == "on"
    # An open valve may finish its minutes first, at 17 + 3.
    assert climate_calls["temperature"][-1].data["temperature"] in (14.0, 20.0)
    assert float(hass.states.get(ROOM_TARGET).state) == 21.0
    # The circuit must not warm its water up for a target that does not apply.
    assert [round(demand.error, 1) for demand in circuit.runtime_data._demands()] == [-2.0]
    set_thermostat(hass, temperature=19.0, setpoint=20.0, action="heating")
    await hass.services.async_call("switch", "turn_off", {"entity_id": AWAY}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(AWAY).state == "off"
    assert climate_calls["temperature"][-1].data["temperature"] in (18.0, 24.0)
    assert room.runtime_data.runner.learning_paused


async def test_being_away_survives_a_restart(hass: HomeAssistant, hass_storage, climate_calls) -> None:
    key = f"{DOMAIN}.settings"
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": {"away": True}}
    set_thermostat(hass, temperature=19.0, setpoint=24.0, action="idle")
    await add_settings(hass)
    room = await add_room(hass)
    assert hass.states.get(AWAY).state == "on"
    assert room.runtime_data.runner.effective_target == 17.0
    assert room.runtime_data.runner.target == 21.0
    await hass.services.async_call("switch", "turn_off", {"entity_id": AWAY}, blocking=True)
    assert hass_storage[key]["data"]["away"] is False


async def test_the_water_temperature_follows_the_mode_switch_within_seconds(hass: HomeAssistant, climate_calls, freezer) -> None:
    from datetime import timedelta  # noqa: PLC0415

    from pytest_homeassistant_custom_component.common import async_fire_time_changed  # noqa: PLC0415

    set_valve(hass)
    set_heat_pump(hass, "auto")
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP})
    await add_circuit(hass, [])
    await tick(hass, settings)
    assert climate_calls["mode"][-1].data["hvac_mode"] == "heat"
    assert climate_calls["temperature"] == []
    # The heat pump comes up in heat mode with its own old temperature.
    set_heat_pump(hass, "heat", 45)
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert climate_calls["temperature"][-1].data["temperature"] == 35.0


async def test_a_room_counts_its_open_time_by_the_water_arriving_now(hass: HomeAssistant) -> None:
    set_thermostat(hass, temperature=20.0)
    set_valve(hass, supply=32.0)
    await add_settings(hass)
    room = await add_room(hass)
    circuit = await add_circuit(hass, [room.entry_id])
    await tick(hass, room)
    assert room.runtime_data.data.step.decision.credit == 1.0
    # The circuit's water drops, as when it starts or the heat pump heats hot water.
    set_valve(hass, supply=26.0)
    await tick(hass, circuit)
    await tick(hass, room)
    decision = room.runtime_data.data.step.decision
    assert decision.credit < 1.0
    assert room.runtime_data.data.water > 31.0


async def test_a_defrost_holds_the_learning_of_the_heat_source_and_the_circuits(hass: HomeAssistant, climate_calls) -> None:
    set_valve(hass)
    set_heat_pump(hass, "heat", 35)
    hass.states.async_set(DEFROST, "on")
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP, CONF_DEFROST_ENTITY: DEFROST})
    circuit = await add_circuit(hass, [])
    await tick(hass, settings)
    target = hass.states.get(TARGET)
    assert target.attributes["defrost"] is True
    assert target.attributes["disturbed"] is True
    assert target.attributes["heat_pump_water"] == 33.0
    assert circuit.runtime_data._settings.heat_source_disturbed is True
    hass.states.async_set(DEFROST, "off")
    await tick(hass, settings)
    # The buffer gets half an hour to recover.
    assert hass.states.get(TARGET).attributes["disturbed"] is True


async def test_a_room_may_be_left_out_of_the_circuits_water(hass: HomeAssistant) -> None:
    set_thermostat(hass)
    set_valve(hass)
    await add_settings(hass)
    bathroom = await add_room(hass, "Bathroom", **{CONF_RAISES_WATER: False})
    set_thermostat(hass, entity_id="climate.second")
    room = await add_room(hass, "Second", "climate.second")
    circuit = await add_circuit(hass, [bathroom.entry_id, room.entry_id])
    await tick(hass, bathroom)
    await tick(hass, room)
    demands = {demand.name: demand.raises_water for demand in circuit.runtime_data._demands()}
    assert demands == {"Bathroom": False, "Second": True}


async def test_a_corrected_supply_sensor_gives_real_water_and_a_lower_valve_setpoint(
    hass: HomeAssistant, hass_storage, set_value_calls, climate_calls
) -> None:
    set_valve(hass, setpoint=34.0, supply=32.0)
    set_heat_pump(hass, "heat", 35)
    hass.states.async_set(BUFFER, "34.5")
    settings = await add_settings(hass, **{CONF_HEAT_PUMP_ENTITY: HEAT_PUMP, CONF_BUFFER_ENTITY: BUFFER, CONF_BUFFER_OFFSET: 2.5})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Basement",
        unique_id=f"circuit:{SUPPLY}",
        data={CONF_KIND: KIND_CIRCUIT},
        options={CONF_SUPPLY_ENTITY: SUPPLY, CONF_SETPOINT_ENTITY: VALVE, CONF_MIN_SETPOINT: 25, CONF_MAX_SETPOINT: 38, CONF_ROOMS: [], CONF_SUPPLY_OFFSET: 5.0},
    )
    entry.add_to_hass(hass)
    key = f"{DOMAIN}.{entry.entry_id}"
    # A circuit whose correction is already fully in force.
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": {"runner": {"mode": "active", "setpoint": 34.0, "offset": 5.0}}}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # 38 °C of real water is 33 °C by the valve's sensor.
    assert set_value_calls[-1].data == {"entity_id": VALVE, "value": 33.0}
    assert float(hass.states.get(CIRCUIT_WATER).state) == pytest.approx(37.0)
    assert hass.states.get(CIRCUIT_WATER).attributes["measured"] == 32.0
    setpoint = hass.states.get(CIRCUIT_SETPOINT)
    assert setpoint.attributes["water_aimed_at"] == 38.0
    assert setpoint.attributes["sensor_correction"] == 5.0
    await tick(hass, settings)
    target = hass.states.get(TARGET)
    assert target.attributes["need"] == 38.0
    assert target.attributes["buffer_top"] == 37.0


async def test_a_circuit_learns_its_correction_from_the_valve_opening(hass: HomeAssistant, freezer) -> None:
    from datetime import timedelta  # noqa: PLC0415

    opening = "sensor.basement_valve_opening"
    set_valve(hass, setpoint=34.0, supply=32.0)
    hass.states.async_set(opening, "100", {"unit_of_measurement": "%"})
    await add_settings(hass)
    circuit = await add_circuit(hass, [], **{CONF_VALVE_OPENING_ENTITY: opening})
    for _ in range(12):
        freezer.tick(timedelta(minutes=1))
        # The heat pump's water while it runs steadily, as the heat source would report it.
        circuit.runtime_data._settings.heat_pump_reference = 37.0
        await tick(hass, circuit)
    setpoint = hass.states.get(CIRCUIT_SETPOINT)
    assert setpoint.attributes["learning_correction"] is True
    assert setpoint.attributes["learned_correction"] > 0.0

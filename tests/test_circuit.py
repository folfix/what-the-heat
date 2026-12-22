import unittest

from custom_components.what_the_heat.core.circuit import (
    NOT_FOLLOWING,
    READINGS_MISSING,
    CircuitConfig,
    CircuitRunner,
    CircuitStatus,
    RoomDemand,
)
from custom_components.what_the_heat.core.runner import Mode

MINUTE = 60.0
HOUR = 3600.0

COLD = RoomDemand("cold", 100.0, 0.5)
FINE = RoomDemand("fine", 80.0, 0.0)
LIGHT = RoomDemand("light", 40.0, -0.1)


def run(
    circuit: CircuitRunner,
    rooms,
    hours: float,
    supply=None,
    actual=32.0,
    start_s: float = 0.0,
    follow: bool = True,
    disturbed: bool = False,
    **inputs,
):
    """Run the circuit for a while, the valve taking each command at once when `follow` is set."""
    step = None
    minutes = int(hours * 60)
    for minute in range(minutes + 1):
        now_s = start_s + minute * MINUTE
        step = circuit.step(now_s, rooms, actual if supply is None else supply, actual, disturbed=disturbed, **inputs)
        if step.command is not None and follow:
            actual = step.command
    return step, actual


class CircuitTest(unittest.TestCase):
    def test_starts_from_the_valve_setpoint(self) -> None:
        step = CircuitRunner().step(0.0, [FINE], 31.5, 32.0)
        self.assertEqual(step.setpoint, 32.0)
        self.assertIsNone(step.command)
        self.assertEqual(step.water, 31.5)

    def test_a_room_fully_open_and_cold_for_an_hour_raises_the_water(self) -> None:
        circuit = CircuitRunner()
        step, actual = run(circuit, [COLD, FINE], 0.9)
        self.assertEqual(step.setpoint, 32.0)
        step, actual = run(circuit, [COLD, FINE], 0.2, actual=actual, start_s=0.95 * HOUR)
        self.assertEqual(step.setpoint, 33.0)
        self.assertEqual(actual, 33.0)
        self.assertEqual(step.neediest, "cold")
        self.assertEqual(step.highest_duty, 100.0)

    def test_a_room_that_does_not_raise_the_water_neither_warms_it_nor_holds_it_up(self) -> None:
        bathroom = RoomDemand("bathroom", 100.0, 0.5, raises_water=False)
        step, actual = run(CircuitRunner(), [bathroom, LIGHT], 2.0)
        self.assertEqual(step.setpoint, 32.0)
        self.assertEqual(step.neediest, "light")
        step, actual = run(CircuitRunner(), [bathroom, LIGHT], 3.1)
        self.assertEqual(step.setpoint, 31.0)
        self.assertEqual(actual, 31.0)

    def test_when_no_room_may_raise_the_water_every_room_counts(self) -> None:
        bathroom = RoomDemand("bathroom", 100.0, 0.5, raises_water=False)
        step, _ = run(CircuitRunner(), [bathroom], 1.1)
        self.assertEqual(step.setpoint, 33.0)

    def test_while_the_heat_pump_is_away_nothing_is_learned(self) -> None:
        circuit = CircuitRunner()
        # A room falling behind while the heat pump heats hot water does not raise the water.
        step, actual = run(circuit, [COLD], 1.5, disturbed=True)
        self.assertEqual(step.setpoint, 32.0)
        step, actual = run(circuit, [COLD], 1.1, actual=actual, start_s=1.6 * HOUR)
        self.assertEqual(step.setpoint, 33.0)
        # Cold water from a defrost does not make the circuit short.
        step, _ = run(CircuitRunner(), [FINE], 1.0, supply=28.0, disturbed=True)
        self.assertFalse(step.below)
        self.assertEqual(step.status, CircuitStatus.NORMAL)

    def test_a_sensor_correction_comes_in_gradually(self) -> None:
        circuit = CircuitRunner(CircuitConfig(supply_offset=5.0))
        step, actual = run(circuit, [FINE], 1.0, supply=31.0)
        self.assertAlmostEqual(step.offset, 0.25)
        self.assertAlmostEqual(step.water, 31.25, places=1)
        step, actual = run(circuit, [FINE], 20.0, supply=31.0, actual=actual, start_s=HOUR)
        self.assertEqual(step.offset, 5.0)
        # The rooms and the heat source get the corrected water, the valve its own setpoint.
        self.assertAlmostEqual(step.water, 36.0, places=1)
        self.assertEqual(step.arriving, 36.0)
        self.assertEqual(step.setpoint, 32.0)
        self.assertEqual(step.need, 37.0)

    def test_the_limits_hold_for_the_real_water(self) -> None:
        circuit = CircuitRunner(CircuitConfig(supply_offset=5.0, max_setpoint=38.0), setpoint=35.0, offset=5.0)
        step = circuit.step(0.0, [FINE], 30.0, 35.0)
        self.assertEqual(step.setpoint, 33.0)
        self.assertEqual(step.command, 33.0)
        self.assertEqual(step.need, 38.0)
        step = circuit.step(60.0, [FINE], 30.0, 33.0, max_water=36.0)
        self.assertEqual(step.setpoint, 31.0)
        low = CircuitRunner(CircuitConfig(supply_offset=5.0, min_setpoint=25.0), setpoint=18.0, offset=5.0).step(0.0, [], 20.0, 18.0)
        self.assertEqual(low.setpoint, 20.0)

    def test_the_correction_in_force_survives_a_restart(self) -> None:
        circuit = CircuitRunner(CircuitConfig(supply_offset=5.0), offset=2.0)
        self.assertEqual(CircuitRunner(CircuitConfig(supply_offset=5.0), **{k: v for k, v in circuit.snapshot().items() if k != "mode"}).step(0.0, [FINE], 30.0, 32.0).offset, 2.0)

    def test_the_correction_is_learned_while_the_valve_stands_fully_open(self) -> None:
        circuit = CircuitRunner()
        step, actual = run(circuit, [FINE], 0.2, supply=32.0, valve_opening=100.0, reference=37.0)
        self.assertTrue(step.learning)
        step, actual = run(circuit, [FINE], 48.0, supply=32.0, actual=actual, start_s=0.25 * HOUR, valve_opening=100.0, reference=37.0)
        self.assertAlmostEqual(step.learned, 5.0, delta=0.05)
        self.assertAlmostEqual(step.offset, 5.0, delta=0.05)
        self.assertGreater(step.learned_s, 40 * HOUR)

    def test_nothing_is_learned_without_a_fully_open_valve_or_a_steady_heat_pump(self) -> None:
        step, _ = run(CircuitRunner(), [FINE], 3.0, supply=32.0, valve_opening=80.0, reference=37.0)
        self.assertEqual(step.learned, 0.0)
        self.assertFalse(step.learning)
        step, _ = run(CircuitRunner(), [FINE], 3.0, supply=32.0, valve_opening=100.0, reference=None)
        self.assertEqual(step.learned, 0.0)
        # The valve must stand open for 10 minutes first.
        step, _ = run(CircuitRunner(), [FINE], 0.1, supply=32.0, valve_opening=100.0, reference=37.0)
        self.assertFalse(step.learning)

    def test_a_new_start_value_starts_the_learning_over(self) -> None:
        kept = CircuitRunner(CircuitConfig(supply_offset=3.0), learned=4.6, start=3.0, learned_s=HOUR)
        self.assertEqual(kept.step(0.0, [FINE], 30.0, 32.0).learned, 4.6)
        renewed = CircuitRunner(CircuitConfig(supply_offset=5.0), learned=4.6, start=3.0, learned_s=HOUR)
        step = renewed.step(0.0, [FINE], 30.0, 32.0)
        self.assertEqual(step.learned, 5.0)
        self.assertEqual(step.learned_s, 0.0)

    def test_a_full_room_at_its_target_is_left_alone(self) -> None:
        step, _ = run(CircuitRunner(), [RoomDemand("full", 100.0, 0.1)], 4.0)
        self.assertEqual(step.setpoint, 32.0)

    def test_light_demand_for_three_hours_lowers_the_water(self) -> None:
        step, actual = run(CircuitRunner(), [LIGHT], 3.1)
        self.assertEqual(step.setpoint, 31.0)
        self.assertEqual(actual, 31.0)

    def test_the_timer_towards_cooler_water_carries_on_after_a_restart(self) -> None:
        circuit = CircuitRunner()
        step, actual = run(circuit, [LIGHT], 2.0)
        self.assertEqual(step.setpoint, 32.0)
        restored = CircuitRunner(**{key: value for key, value in circuit.snapshot().items() if key != "mode"})
        step, _ = run(restored, [LIGHT], 1.1, actual=actual, start_s=5 * HOUR)
        self.assertEqual(step.setpoint, 31.0)

    def test_the_lowering_threshold_is_the_circuits_setting(self) -> None:
        step, _ = run(CircuitRunner(), [FINE], 3.1)
        self.assertEqual(step.setpoint, 32.0)
        step, _ = run(CircuitRunner(CircuitConfig(lower_duty=85.0)), [FINE], 3.1)
        self.assertEqual(step.setpoint, 31.0)

    def test_demand_in_between_keeps_the_water(self) -> None:
        step, _ = run(CircuitRunner(), [FINE, LIGHT], 8.0)
        self.assertEqual(step.setpoint, 32.0)

    def test_limits_hold(self) -> None:
        config = CircuitConfig(min_setpoint=30.0, max_setpoint=33.0)
        step, _ = run(CircuitRunner(config), [COLD], 10.0)
        self.assertEqual(step.setpoint, 33.0)
        step, _ = run(CircuitRunner(config), [LIGHT], 20.0)
        self.assertEqual(step.setpoint, 30.0)

    def test_a_valve_set_outside_the_limits_is_brought_back(self) -> None:
        step = CircuitRunner(CircuitConfig(max_setpoint=35.0)).step(0.0, [], 40.0, 40.0)
        self.assertEqual(step.setpoint, 35.0)
        self.assertEqual(step.command, 35.0)

    def test_the_device_limits_hold_too(self) -> None:
        step = CircuitRunner().step(0.0, [], 30.0, 30.0, device_min=10.0, device_max=28.0)
        self.assertEqual(step.setpoint, 28.0)

    def test_water_far_below_the_setpoint_stops_raising(self) -> None:
        circuit = CircuitRunner()
        step, actual = run(circuit, [COLD], 2.0, supply=29.0)
        self.assertTrue(step.below)
        self.assertEqual(step.status, CircuitStatus.BELOW_SETPOINT)
        self.assertEqual(step.setpoint, 32.0)

    def test_a_short_dip_is_not_below(self) -> None:
        circuit = CircuitRunner()
        run(circuit, [FINE], 1.0, supply=31.8)
        step, _ = run(circuit, [FINE], 0.2, supply=28.0, start_s=1.05 * HOUR)
        self.assertFalse(step.below)

    def test_without_measurements_the_rooms_get_the_valve_setpoint(self) -> None:
        circuit = CircuitRunner()
        circuit.step(0.0, [FINE], 31.0, 32.0)
        step = circuit.step(HOUR, [FINE], None, 32.0)
        self.assertEqual(step.status, CircuitStatus.NO_READINGS)
        self.assertEqual(step.water, 32.0)

    def test_the_rooms_get_smoothed_water(self) -> None:
        circuit = CircuitRunner()
        circuit.step(0.0, [FINE], 32.0, 32.0)
        step = circuit.step(MINUTE, [FINE], 28.0, 32.0)
        self.assertGreater(step.water, 31.0)

    def test_observe_mode_calculates_but_never_writes(self) -> None:
        circuit = CircuitRunner(mode=Mode.OBSERVE)
        step, actual = run(circuit, [LIGHT], 3.1, follow=True)
        self.assertEqual(step.setpoint, 31.0)
        self.assertEqual(actual, 32.0)
        self.assertEqual(step.writes, 0)

    def test_hand_back_mode_leaves_the_valve_alone_and_needs_its_setpoint(self) -> None:
        circuit = CircuitRunner(mode=Mode.HANDBACK)
        step, actual = run(circuit, [COLD], 3.0, actual=34.0)
        self.assertEqual(step.setpoint, 34.0)
        self.assertEqual(step.need, 34.0)
        self.assertEqual(step.writes, 0)

    def test_switching_to_active_starts_from_the_valve(self) -> None:
        circuit = CircuitRunner(mode=Mode.OBSERVE)
        run(circuit, [LIGHT], 3.1)
        circuit.set_mode(Mode.ACTIVE)
        step = circuit.step(4 * HOUR, [LIGHT], 32.0, 32.0)
        self.assertEqual(step.setpoint, 32.0)
        self.assertIsNone(step.command)

    def test_a_valve_that_does_not_follow_is_retried_and_reported(self) -> None:
        circuit = CircuitRunner(CircuitConfig(max_setpoint=35.0))
        step, actual = run(circuit, [], 0.6, actual=37.0, follow=False)
        self.assertEqual(step.writes, 4)
        self.assertIn(NOT_FOLLOWING, step.problems)
        step = circuit.step(HOUR, [], 35.0, 35.0)
        self.assertFalse(step.problems)

    def test_a_device_unavailable_for_ten_minutes_is_reported(self) -> None:
        gateway = ("sensor.supply", "climate.valve")
        circuit = CircuitRunner()
        circuit.step(0.0, [FINE], 31.0, 32.0)
        step = circuit.step(MINUTE, [FINE], None, None, unavailable=gateway)
        self.assertFalse(step.problems)
        self.assertEqual(step.status, CircuitStatus.NORMAL)
        step = circuit.step(10 * MINUTE, [FINE], None, None, unavailable=gateway)
        self.assertFalse(step.problems)
        step = circuit.step(11 * MINUTE, [FINE], None, None, unavailable=gateway)
        self.assertEqual(step.problems, frozenset({READINGS_MISSING}))
        self.assertEqual(step.missing, gateway)
        self.assertEqual(step.status, CircuitStatus.NO_READINGS)
        # The valve keeps its setpoint, and nothing is written while it cannot be reached.
        self.assertIsNone(step.command)
        step = circuit.step(12 * MINUTE, [FINE], 31.0, 32.0)
        self.assertFalse(step.problems)
        self.assertEqual(step.missing, ())
        self.assertEqual(step.status, CircuitStatus.NORMAL)

    def test_a_silent_sensor_of_a_switched_off_circuit_is_not_reported(self) -> None:
        # A controller may measure no water for a circuit that is off.
        circuit = CircuitRunner()
        sensor = ("sensor.supply",)
        circuit.step(0.0, [FINE], 31.0, 32.0, switch_on=True)
        # The reading may go a minute before the circuit shows as off.
        circuit.step(MINUTE, [FINE], None, 32.0, switch_on=True, silent=sensor)
        for minute in range(2, 60):
            step = circuit.step(minute * MINUTE, [], None, 32.0, heating=[False], switch_on=False, silent=sensor)
            self.assertFalse(step.problems)
            self.assertEqual(step.missing, ())
            self.assertEqual(step.status, CircuitStatus.SWITCHED_OFF)
        step = circuit.step(60 * MINUTE, [FINE], 31.0, 32.0, switch_on=True)
        self.assertFalse(step.problems)
        self.assertEqual(step.status, CircuitStatus.NORMAL)

    def test_a_sensor_gone_for_good_is_reported_although_the_circuit_runs_briefly(self) -> None:
        circuit = CircuitRunner()
        sensor = ("sensor.supply",)
        circuit.step(0.0, [FINE], 31.0, 32.0, switch_on=True)
        reported = []
        for minute in range(1, 61):
            # Six minutes on, then nine off, never long enough at once.
            step = circuit.step(minute * MINUTE, [FINE], None, 32.0, switch_on=minute % 15 < 6, silent=sensor)
            if READINGS_MISSING in step.problems:
                reported.append(minute)
                self.assertEqual(step.missing, sensor)
        self.assertGreater(reported[0], 15)
        self.assertLess(reported[0], 45)
        # Once reported, it stays so while the circuit is off, until the reading is back.
        self.assertEqual(reported, list(range(reported[0], 61)))
        step = circuit.step(61 * MINUTE, [FINE], 31.0, 32.0, switch_on=True)
        self.assertNotIn(READINGS_MISSING, step.problems)

    def test_a_gateway_dropping_off_is_reported_for_a_switched_off_circuit(self) -> None:
        circuit = CircuitRunner()
        circuit.step(0.0, [], None, 32.0, switch_on=False, silent=("sensor.supply",))
        for minute in range(1, 11):
            step = circuit.step(minute * MINUTE, [], None, None, unavailable=("climate.valve",), silent=("sensor.supply",))
            self.assertFalse(step.problems)
        step = circuit.step(11 * MINUTE, [], None, None, unavailable=("climate.valve",), silent=("sensor.supply",))
        self.assertEqual(step.problems, frozenset({READINGS_MISSING}))
        self.assertEqual(step.missing, ("sensor.supply", "climate.valve"))

    def test_a_short_drop_is_not_reported(self) -> None:
        circuit = CircuitRunner()
        for minute in range(60):
            # A restart every quarter of an hour, unavailable for five minutes each time.
            unavailable = ("sensor.supply",) if minute % 15 < 5 else ()
            step = circuit.step(minute * MINUTE, [FINE], None if unavailable else 31.0, 32.0, unavailable=unavailable)
            self.assertFalse(step.problems)

    def test_an_unavailable_device_is_reported_in_observe_mode_too(self) -> None:
        circuit = CircuitRunner(mode=Mode.OBSERVE)
        circuit.step(0.0, [FINE], None, 32.0, unavailable=("sensor.opening",))
        step = circuit.step(10 * MINUTE, [FINE], 31.0, 32.0, unavailable=("sensor.opening",))
        self.assertIn(READINGS_MISSING, step.problems)
        self.assertEqual(step.missing, ("sensor.opening",))

    def test_the_setpoint_survives_a_restart(self) -> None:
        circuit = CircuitRunner()
        run(circuit, [LIGHT], 3.1)
        restored = CircuitRunner(mode=Mode(circuit.snapshot()["mode"]), setpoint=circuit.snapshot()["setpoint"])
        self.assertEqual(restored.step(0.0, [LIGHT], 31.0, 31.0).setpoint, 31.0)


class CircuitSwitchTest(unittest.TestCase):
    def run_switch(self, circuit, heating, minutes, switch, start_minute=0, supply=31.5):
        step = None
        for minute in range(start_minute, start_minute + minutes):
            step = circuit.step(minute * MINUTE, [FINE], supply, 32.0, heating=heating, switch_on=switch["on"])
            if step.switch_command is not None:
                switch["on"] = step.switch_command
        return step

    def test_no_room_heating_switches_the_circuit_off_at_once(self) -> None:
        circuit, switch = CircuitRunner(), {"on": True}
        self.run_switch(circuit, [False, True], 5, switch)
        self.assertTrue(switch["on"])
        step = self.run_switch(circuit, [False, False], 1, switch, 5)
        self.assertIs(step.switch_command, False)
        step = self.run_switch(circuit, [False, False], 1, switch, 6)
        self.assertFalse(switch["on"])
        self.assertEqual(step.status, CircuitStatus.SWITCHED_OFF)

    def test_a_delay_can_be_set(self) -> None:
        circuit, switch = CircuitRunner(CircuitConfig(off_after_s=600.0)), {"on": True}
        self.run_switch(circuit, [False], 9, switch)
        self.assertTrue(switch["on"])
        self.run_switch(circuit, [False], 3, switch, 9)
        self.assertFalse(switch["on"])

    def test_one_room_heating_switches_it_on_at_once(self) -> None:
        circuit, switch = CircuitRunner(), {"on": False}
        step = self.run_switch(circuit, [False, True], 1, switch)
        self.assertTrue(step.switch_command)
        self.assertTrue(switch["on"])

    def test_a_room_with_an_unknown_state_keeps_it_on(self) -> None:
        circuit, switch = CircuitRunner(), {"on": True}
        self.run_switch(circuit, [False, None], 30, switch)
        self.assertTrue(switch["on"])

    def test_the_rooms_keep_the_water_from_before_while_it_is_off(self) -> None:
        circuit, switch = CircuitRunner(), {"on": True}
        self.run_switch(circuit, [True], 5, switch)
        self.run_switch(circuit, [False], 1, switch, 5)
        step = self.run_switch(circuit, [False], 60, switch, 6, supply=22.0)
        self.assertFalse(switch["on"])
        self.assertGreater(step.water, 30.0)
        self.assertFalse(step.below)
        # Back on, the cold water in the pipes does not count either, until the warm water arrives.
        step = self.run_switch(circuit, [True], 5, switch, 66, supply=24.0)
        self.assertTrue(switch["on"])
        self.assertGreater(step.water, 30.0)

    def test_a_room_with_an_unknown_state_never_starts_a_stopped_circuit(self) -> None:
        circuit, switch = CircuitRunner(), {"on": False}
        step = self.run_switch(circuit, [False, None], 3, switch)
        self.assertFalse(switch["on"])
        self.assertIsNone(step.switch_command)

    def test_observe_mode_never_switches(self) -> None:
        circuit, switch = CircuitRunner(mode=Mode.OBSERVE), {"on": True}
        step = self.run_switch(circuit, [False], 30, switch)
        self.assertTrue(switch["on"])
        self.assertFalse(step.wants_on)

    def test_hand_back_mode_switches_it_back_on(self) -> None:
        circuit, switch = CircuitRunner(mode=Mode.HANDBACK), {"on": False}
        self.run_switch(circuit, [False], 2, switch)
        self.assertTrue(switch["on"])

    def test_a_switch_that_does_not_follow_is_reported(self) -> None:
        circuit = CircuitRunner()
        step = None
        for minute in range(0, 35):
            step = circuit.step(minute * MINUTE, [FINE], 31.5, 32.0, heating=[True], switch_on=False)
        self.assertIn(NOT_FOLLOWING, step.problems)


if __name__ == "__main__":
    unittest.main()

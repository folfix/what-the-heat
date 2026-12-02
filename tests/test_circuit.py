import unittest

from custom_components.what_the_heat.core.circuit import (
    NOT_FOLLOWING,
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


def run(circuit: CircuitRunner, rooms, hours: float, supply=None, actual=32.0, start_s: float = 0.0, follow: bool = True):
    """Run the circuit for a while, the valve taking each command at once when `follow` is set."""
    step = None
    minutes = int(hours * 60)
    for minute in range(minutes + 1):
        now_s = start_s + minute * MINUTE
        step = circuit.step(now_s, rooms, actual if supply is None else supply, actual)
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

    def test_a_full_room_at_its_target_is_left_alone(self) -> None:
        step, _ = run(CircuitRunner(), [RoomDemand("full", 100.0, 0.1)], 4.0)
        self.assertEqual(step.setpoint, 32.0)

    def test_light_demand_for_three_hours_lowers_the_water(self) -> None:
        step, actual = run(CircuitRunner(), [LIGHT], 3.1)
        self.assertEqual(step.setpoint, 31.0)
        self.assertEqual(actual, 31.0)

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

    def test_the_setpoint_survives_a_restart(self) -> None:
        circuit = CircuitRunner()
        run(circuit, [LIGHT], 3.1)
        restored = CircuitRunner(mode=Mode(circuit.snapshot()["mode"]), setpoint=circuit.snapshot()["setpoint"])
        self.assertEqual(restored.step(0.0, [LIGHT], 31.0, 31.0).setpoint, 31.0)


if __name__ == "__main__":
    unittest.main()

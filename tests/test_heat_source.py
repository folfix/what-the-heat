import unittest

from custom_components.what_the_heat.core.heat_source import (
    NOT_FOLLOWING,
    CircuitNeed,
    HeatPumpReading,
    HeatSourceCommandKind,
    HeatSourceConfig,
    HeatSourceRunner,
    HeatSourceStatus,
)
from custom_components.what_the_heat.core.runner import Mode

MINUTE = 60.0
HOUR = 3600.0
MODES = ("off", "auto", "cool", "heat")


def pump(mode: str = "heat", target: float | None = 35.0) -> HeatPumpReading:
    return HeatPumpReading(hvac_mode=mode, target=target if mode == "heat" else None, hvac_modes=MODES, min_temp=25.0, max_temp=55.0)


class HeatPump:
    """A heat pump entity that takes every command."""

    def __init__(self, mode: str = "auto", target: float | None = None) -> None:
        self.mode = mode
        self.target = target

    def reading(self) -> HeatPumpReading:
        return pump(self.mode, self.target)

    def apply(self, commands) -> None:
        for command in commands:
            if command.kind is HeatSourceCommandKind.SET_MODE:
                self.mode = command.mode
            else:
                self.target = command.temperature


def run(runner: HeatSourceRunner, device: HeatPump, needs, hours: float, start_s: float = 0.0, **inputs):
    step = None
    for minute in range(int(hours * 60) + 1):
        step = runner.step(start_s + minute * MINUTE, needs, device.reading(), **inputs)
        device.apply(step.commands)
    return step


class HeatSourceTest(unittest.TestCase):
    def test_switches_to_heat_and_asks_for_the_highest_need_plus_the_margin(self) -> None:
        device = HeatPump()
        step = run(HeatSourceRunner(), device, [CircuitNeed(32.0, False), CircuitNeed(30.0, False)], 0.1)
        self.assertEqual(device.mode, "heat")
        self.assertEqual(device.target, 35.0)
        self.assertEqual(step.need, 32.0)
        self.assertEqual(step.status, HeatSourceStatus.NORMAL)

    def test_never_above_the_highest_allowed_water(self) -> None:
        device = HeatPump()
        step = run(HeatSourceRunner(HeatSourceConfig(max_water=38.0)), device, [CircuitNeed(37.0, False)], 0.1)
        self.assertEqual(device.target, 38.0)
        step = run(HeatSourceRunner(HeatSourceConfig(max_water=38.0), margin=8.0), device, [CircuitNeed(45.0, True)], 3.0)
        self.assertEqual(device.target, 38.0)
        self.assertEqual(step.status, HeatSourceStatus.AT_LIMIT)

    def test_a_short_circuit_grows_the_margin(self) -> None:
        device = HeatPump()
        runner = HeatSourceRunner()
        step = run(runner, device, [CircuitNeed(32.0, True)], 0.6)
        self.assertEqual(step.margin, 4.0)
        self.assertEqual(device.target, 36.0)

    def test_no_short_circuit_for_hours_shrinks_the_margin_to_its_minimum(self) -> None:
        device = HeatPump()
        step = run(HeatSourceRunner(), device, [CircuitNeed(32.0, False)], 6.1)
        self.assertEqual(step.margin, 2.0)
        step = run(HeatSourceRunner(margin=1.0), device, [CircuitNeed(32.0, False)], 13.0)
        self.assertEqual(step.margin, 1.0)
        self.assertEqual(device.target, 33.0)

    def test_hot_water_heating_teaches_nothing(self) -> None:
        step = run(HeatSourceRunner(), HeatPump(), [CircuitNeed(32.0, True)], 2.0, hot_water=True)
        self.assertEqual(step.margin, 3.0)

    def test_the_fire_takes_over_while_the_buffer_is_warm_enough(self) -> None:
        device = HeatPump()
        runner = HeatSourceRunner()
        needs = [CircuitNeed(32.0, False)]
        step = run(runner, device, needs, 0.1, buffer_top=34.0, fire=True)
        self.assertEqual(step.status, HeatSourceStatus.FIRE)
        self.assertEqual(device.target, 25.0)
        step = run(runner, device, needs, 0.1, start_s=HOUR, buffer_top=31.5, fire=True)
        self.assertEqual(step.status, HeatSourceStatus.NORMAL)
        self.assertEqual(device.target, 35.0)
        # A warm buffer again does not hand over at once, so the compressor does not cycle.
        step = run(runner, device, needs, 0.5, start_s=1.2 * HOUR, buffer_top=34.0, fire=True)
        self.assertEqual(step.status, HeatSourceStatus.NORMAL)
        step = run(runner, device, needs, 0.2, start_s=2.1 * HOUR, buffer_top=34.0, fire=True)
        self.assertEqual(step.status, HeatSourceStatus.FIRE)

    def test_with_every_circuit_switched_off_the_heat_pump_waits_at_its_lowest(self) -> None:
        device = HeatPump()
        runner = HeatSourceRunner()
        off = [CircuitNeed(32.0, False, running=False), CircuitNeed(31.0, True, running=False)]
        step = run(runner, device, off, 0.2)
        self.assertEqual(device.target, 35.0)
        step = run(runner, device, off, 0.1, start_s=0.2 * HOUR)
        self.assertEqual(step.status, HeatSourceStatus.IDLE)
        self.assertEqual(device.target, 25.0)
        self.assertEqual(device.mode, "heat")
        self.assertEqual(step.margin, 3.0)
        step = run(runner, device, [CircuitNeed(32.0, False), off[1]], 0.0, start_s=0.4 * HOUR)
        self.assertEqual(step.status, HeatSourceStatus.NORMAL)
        self.assertEqual(device.target, 35.0)

    def test_a_fire_with_a_cool_buffer_leaves_the_heat_pump_working(self) -> None:
        step = run(HeatSourceRunner(), HeatPump(), [CircuitNeed(32.0, False)], 0.1, buffer_top=32.5, fire=True)
        self.assertEqual(step.status, HeatSourceStatus.NORMAL)

    def test_without_circuits_the_heat_pump_goes_back_to_its_own_mode_once(self) -> None:
        device = HeatPump("heat", 35.0)
        runner = HeatSourceRunner()
        run(runner, device, [CircuitNeed(32.0, False)], 0.1)
        # Circuits that go quiet for a short while change nothing.
        step = run(runner, device, [], 0.3, start_s=0.2 * HOUR)
        self.assertEqual(device.mode, "heat")
        step = run(runner, device, [], 0.2, start_s=0.7 * HOUR)
        self.assertEqual(step.status, HeatSourceStatus.HANDED_BACK)
        self.assertEqual(device.mode, "auto")
        # The owner may then do anything with it.
        device.mode = "heat"
        step = run(runner, device, [], 1.0, start_s=2 * HOUR)
        self.assertEqual(device.mode, "heat")

    def test_after_a_start_the_circuits_get_time_to_come_up(self) -> None:
        device = HeatPump("heat", 35.0)
        runner = HeatSourceRunner()
        step = run(runner, device, [], 0.4)
        self.assertEqual(step.commands, ())
        self.assertEqual(device.mode, "heat")
        step = run(runner, device, [CircuitNeed(32.0, False)], 0.1, start_s=0.45 * HOUR)
        self.assertEqual(step.writes, 0)
        self.assertEqual(device.target, 35.0)
        step = run(HeatSourceRunner(), device, [], 0.6)
        self.assertEqual(device.mode, "auto")

    def test_hand_back_mode_returns_the_heat_pump_to_its_curve(self) -> None:
        device = HeatPump("heat", 35.0)
        step = run(HeatSourceRunner(mode=Mode.HANDBACK), device, [CircuitNeed(32.0, False)], 0.1)
        self.assertEqual(device.mode, "auto")
        self.assertIsNone(step.target)

    def test_an_esphome_samsung_climate_goes_back_to_heat_cool(self) -> None:
        reading = HeatPumpReading(
            hvac_mode="heat", target=35.0, hvac_modes=("off", "heat_cool", "heat"), min_temp=25.0, max_temp=38.0
        )
        step = HeatSourceRunner(mode=Mode.HANDBACK).step(0.0, [CircuitNeed(32.0, False)], reading)
        self.assertEqual([command.mode for command in step.commands], ["heat_cool"])

    def test_a_heat_pump_without_a_mode_of_its_own_is_left_as_it_is(self) -> None:
        reading = HeatPumpReading(hvac_mode="heat", target=35.0, hvac_modes=("off", "heat"), min_temp=25.0, max_temp=38.0)
        step = HeatSourceRunner(mode=Mode.HANDBACK).step(0.0, [CircuitNeed(32.0, False)], reading)
        self.assertEqual(step.commands, ())

    def test_observe_mode_writes_nothing(self) -> None:
        device = HeatPump()
        step = run(HeatSourceRunner(mode=Mode.OBSERVE), device, [CircuitNeed(32.0, False)], 1.0)
        self.assertEqual(device.mode, "auto")
        self.assertEqual(step.target, 35.0)
        self.assertEqual(step.writes, 0)

    def test_a_heat_pump_that_does_not_follow_is_reported(self) -> None:
        runner = HeatSourceRunner()
        step = None
        for minute in range(0, 21):
            step = runner.step(minute * MINUTE, [CircuitNeed(32.0, False)], pump("auto"))
        self.assertIn(NOT_FOLLOWING, step.problems)
        self.assertEqual(step.writes, 5)

    def test_the_margin_survives_a_restart(self) -> None:
        runner = HeatSourceRunner(margin=5.0)
        self.assertEqual(HeatSourceRunner(margin=runner.snapshot()["margin"]).step(0.0, [CircuitNeed(30.0, False)], pump()).target, 35.0)


if __name__ == "__main__":
    unittest.main()

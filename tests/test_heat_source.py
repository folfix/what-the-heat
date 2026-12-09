import unittest

from custom_components.what_the_heat.core.heat_source import (
    NOT_FOLLOWING,
    CircuitNeed,
    HeatPumpReading,
    HeatSourceCommandKind,
    HeatSourceConfig,
    HeatSourceRunner,
    HeatSourceStatus,
    MARGIN_RULES,
)
from custom_components.what_the_heat.core.runner import Mode

MINUTE = 60.0
HOUR = 3600.0
MODES = ("off", "auto", "cool", "heat")


def pump(
    mode: str = "heat", target: float | None = 35.0, current: float | None = None, target_step: float | None = None
) -> HeatPumpReading:
    return HeatPumpReading(
        hvac_mode=mode,
        target=target if mode == "heat" else None,
        hvac_modes=MODES,
        min_temp=25.0,
        max_temp=55.0,
        current=current,
        target_step=target_step,
    )


class HeatPump:
    """A heat pump entity that takes every command.

    `behind` keeps its own water that much below its target, and `whole_degrees` makes it
    keep only whole degrees, as some climates do.
    """

    def __init__(
        self, mode: str = "auto", target: float | None = None, behind: float | None = None, whole_degrees: bool = False
    ) -> None:
        self.mode = mode
        self.target = target
        self.behind = behind
        self.whole_degrees = whole_degrees

    def reading(self) -> HeatPumpReading:
        current = None if self.behind is None or self.target is None else self.target - self.behind
        return pump(self.mode, self.target, current, 1.0 if self.whole_degrees else None)

    def apply(self, commands) -> None:
        for command in commands:
            if command.kind is HeatSourceCommandKind.SET_MODE:
                self.mode = command.mode
            else:
                self.target = float(round(command.temperature)) if self.whole_degrees else command.temperature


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

    def test_no_short_circuit_shrinks_the_margin_by_half_a_degree_an_hour_to_its_minimum(self) -> None:
        device = HeatPump()
        step = run(HeatSourceRunner(), device, [CircuitNeed(32.0, False)], 1.1)
        self.assertEqual(step.margin, 2.5)
        self.assertEqual(device.target, 34.5)
        step = run(HeatSourceRunner(), device, [CircuitNeed(32.0, False)], 2.1)
        self.assertEqual(step.margin, 2.0)
        step = run(HeatSourceRunner(margin=1.0), device, [CircuitNeed(32.0, False)], 13.0)
        self.assertEqual(step.margin, 1.0)
        self.assertEqual(device.target, 33.0)

    def test_the_water_is_asked_to_a_tenth_of_a_degree(self) -> None:
        device = HeatPump()
        run(HeatSourceRunner(margin=1.5), device, [CircuitNeed(31.3, False)], 0.1)
        self.assertEqual(device.target, 32.8)

    def test_hot_water_heating_teaches_nothing(self) -> None:
        step = run(HeatSourceRunner(), HeatPump(), [CircuitNeed(32.0, True)], 2.0, hot_water=True)
        self.assertEqual(step.margin, 3.0)
        self.assertTrue(step.disturbed)

    def test_a_defrost_teaches_nothing_and_the_buffer_gets_time_to_recover(self) -> None:
        device = HeatPump()
        runner = HeatSourceRunner()
        short = [CircuitNeed(32.0, True)]
        step = run(runner, device, short, 0.5, defrost=True)
        self.assertEqual(step.margin, 3.0)
        # Half an hour after the defrost the circuits may still be short.
        step = run(runner, device, short, 0.45, start_s=0.52 * HOUR, defrost=False)
        self.assertTrue(step.disturbed)
        self.assertEqual(step.margin, 3.0)
        step = run(runner, device, short, 0.6, start_s=HOUR, defrost=False)
        self.assertFalse(step.disturbed)
        self.assertEqual(step.margin, 4.0)

    def test_a_heat_pump_behind_its_own_target_does_not_grow_the_margin(self) -> None:
        short = [CircuitNeed(32.0, True)]
        step = run(HeatSourceRunner(), HeatPump(behind=3.0), short, 1.0)
        self.assertEqual(step.margin, 3.0)
        step = run(HeatSourceRunner(), HeatPump(behind=0.5), short, 0.6)
        self.assertEqual(step.margin, 4.0)

    def test_the_heat_pump_water_is_the_reference_once_it_runs_steadily(self) -> None:
        needs = [CircuitNeed(32.0, False)]
        step = run(HeatSourceRunner(), HeatPump(behind=0.5), needs, 0.1)
        self.assertIsNone(step.reference)
        step = run(HeatSourceRunner(), HeatPump(behind=0.5), needs, 0.3)
        self.assertEqual(step.reference, 34.5)
        self.assertIsNone(run(HeatSourceRunner(), HeatPump(behind=3.0), needs, 0.5).reference)
        self.assertIsNone(run(HeatSourceRunner(), HeatPump(behind=0.5), needs, 0.5, hot_water=True).reference)
        self.assertIsNone(run(HeatSourceRunner(), HeatPump(behind=0.5), needs, 0.5, fire=True, buffer_top=20.0).reference)

    def test_the_buffer_top_correction_starts_from_its_value_and_is_learned(self) -> None:
        needs = [CircuitNeed(32.0, False)]
        # At its smallest margin the heat pump keeps 33 °C, and its water stays at 32.5 °C.
        runner = HeatSourceRunner(HeatSourceConfig(buffer_offset=1.0), margin=1.0)
        step = runner.step(0.0, needs, pump(target=33.0, current=32.5), buffer_top=30.0)
        self.assertEqual(step.buffer_correction, 1.0)
        self.assertEqual(step.buffer_top, 31.0)
        step = run(runner, HeatPump("heat", 33.0, behind=0.5), needs, 72.0, buffer_top=30.0)
        self.assertAlmostEqual(step.buffer_correction, 2.5, delta=0.05)
        self.assertAlmostEqual(step.buffer_top, 32.5, delta=0.05)
        # A new start value starts over.
        snapshot = runner.snapshot()
        renewed = HeatSourceRunner(
            HeatSourceConfig(buffer_offset=2.0), buffer_learned=snapshot["buffer_learned"], buffer_start=snapshot["buffer_start"]
        )
        self.assertEqual(renewed.step(0.0, needs, pump(), buffer_top=30.0).buffer_correction, 2.0)

    def test_a_heat_pump_keeping_whole_degrees_is_not_asked_again_and_again(self) -> None:
        device = HeatPump(whole_degrees=True)
        runner = HeatSourceRunner(margin=2.5)
        step = run(runner, device, [CircuitNeed(32.0, False)], 0.5)
        self.assertEqual(step.target, 34.5)
        self.assertEqual(device.target, 34.0)
        self.assertEqual(step.writes, 2)  # heat mode, then the temperature
        self.assertNotIn(NOT_FOLLOWING, step.problems)
        # A new temperature still goes out at once.
        step = run(runner, device, [CircuitNeed(33.0, False)], 0.1, start_s=0.6 * HOUR)
        self.assertEqual(device.target, 36.0)
        self.assertEqual(step.writes, 3)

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
        runner = HeatSourceRunner(margin=5.0, margin_rules=MARGIN_RULES)
        restored = HeatSourceRunner(**{key: value for key, value in runner.snapshot().items() if key != "mode"})
        self.assertEqual(restored.step(0.0, [CircuitNeed(30.0, False)], pump()).target, 35.0)

    def test_a_margin_kept_by_older_rules_starts_again_from_at_most_the_first(self) -> None:
        self.assertEqual(HeatSourceRunner(margin=5.0).step(0.0, [CircuitNeed(30.0, False)], pump()).margin, 3.0)
        self.assertEqual(HeatSourceRunner(margin=2.0).step(0.0, [CircuitNeed(30.0, False)], pump()).margin, 2.0)

    def test_the_margins_hour_carries_on_after_a_restart(self) -> None:
        device = HeatPump()
        runner = HeatSourceRunner()
        run(runner, device, [CircuitNeed(32.0, False)], 0.7)
        restored = HeatSourceRunner(**{key: value for key, value in runner.snapshot().items() if key != "mode"})
        step = run(restored, device, [CircuitNeed(32.0, False)], 0.4, start_s=2 * HOUR)
        self.assertEqual(step.margin, 2.5)


if __name__ == "__main__":
    unittest.main()

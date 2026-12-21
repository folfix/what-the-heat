"""Longer heat pump cycles: when the heat pump rests, and when it does not."""

import unittest

from custom_components.what_the_heat.core.cycles import CycleConfig, CycleEvent, CycleKeeper
from custom_components.what_the_heat.core.heat_source import (
    CircuitNeed,
    HeatPumpReading,
    HeatSourceCommandKind,
    HeatSourceConfig,
    HeatSourceRunner,
    HeatSourceStatus,
)
from custom_components.what_the_heat.core.runner import Mode

MINUTE = 60.0
TARGET = 38.0


def keeper(**config) -> CycleKeeper:
    return CycleKeeper(CycleConfig(**config))


def advance(cycles: CycleKeeper, minutes: int, compressor, water, allowed=True, needed=False, target=TARGET):
    """Return the events of these minutes."""
    events = []
    for _ in range(minutes):
        events.append(cycles.step(MINUTE, compressor, water, target, allowed, needed))
    return [event for event in events if event is not None]


class CycleKeeperTest(unittest.TestCase):
    def test_rests_after_a_run_that_reached_the_target(self) -> None:
        cycles = keeper()
        self.assertEqual(advance(cycles, 5, True, 38.6), [])
        self.assertEqual(advance(cycles, 1, False, 36.0), [CycleEvent.RESTED])
        self.assertTrue(cycles.resting)
        # The water that comes back is cooler than the target, and still the rest goes on.
        self.assertEqual(advance(cycles, 60, False, 34.0), [])
        self.assertTrue(cycles.resting)

    def test_ends_when_the_heat_pump_starts_by_itself(self) -> None:
        cycles = keeper()
        advance(cycles, 5, True, 38.6)
        advance(cycles, 30, False, 34.0)
        self.assertEqual(advance(cycles, 1, True, 32.9), [CycleEvent.RESTARTED])
        self.assertFalse(cycles.resting)

    def test_no_rest_after_a_stop_with_cold_water(self) -> None:
        # A fault, or the heat pump switched off by hand: its water never got warm enough.
        cycles = keeper()
        advance(cycles, 20, True, 35.0)
        self.assertEqual(advance(cycles, 5, False, 34.0), [])
        self.assertFalse(cycles.resting)

    def test_no_rest_when_the_water_was_warm_long_before_the_stop(self) -> None:
        cycles = keeper()
        advance(cycles, 5, True, 38.0)
        advance(cycles, 10, True, 35.0)
        self.assertEqual(advance(cycles, 2, False, 34.0), [])

    def test_no_rest_after_a_moment_of_running(self) -> None:
        cycles = keeper()
        advance(cycles, 1, True, 45.0)
        self.assertEqual(advance(cycles, 2, False, 40.0), [])

    def test_no_rest_when_the_heat_pump_stands_still_from_the_start(self) -> None:
        cycles = keeper()
        self.assertEqual(advance(cycles, 5, False, 38.0), [])
        self.assertFalse(cycles.resting)

    def test_rooms_that_need_heat_come_first(self) -> None:
        cycles = keeper()
        advance(cycles, 5, True, 38.6, needed=True)
        self.assertEqual(advance(cycles, 1, False, 36.0, needed=True), [CycleEvent.GIVEN_UP])
        self.assertFalse(cycles.resting)
        # The same stop does not turn into a rest later.
        self.assertEqual(advance(cycles, 3, False, 36.0), [])
        # And a room that starts to need heat ends a rest.
        advance(cycles, 5, True, 38.6)
        advance(cycles, 5, False, 36.0)
        self.assertEqual(advance(cycles, 1, False, 35.0, needed=True), [CycleEvent.GIVEN_UP])
        self.assertFalse(cycles.resting)

    def test_hot_water_or_the_switch_ends_a_rest(self) -> None:
        cycles = keeper()
        advance(cycles, 5, True, 38.6)
        advance(cycles, 5, False, 36.0)
        advance(cycles, 1, False, 36.0, allowed=False)
        self.assertFalse(cycles.resting)
        # The run that heated hot water has not warmed the buffer.
        advance(cycles, 30, True, 55.0, allowed=False)
        self.assertEqual(advance(cycles, 5, False, 45.0), [])

    def test_a_compressor_unknown_for_long_ends_a_rest(self) -> None:
        cycles = keeper()
        advance(cycles, 5, True, 38.6)
        advance(cycles, 5, False, 36.0)
        advance(cycles, 4, None, None)
        self.assertTrue(cycles.resting)
        advance(cycles, 1, None, None)
        self.assertFalse(cycles.resting)

    def test_a_heat_pump_that_does_not_start_gets_its_full_target_back(self) -> None:
        cycles = keeper(band=4.0)
        advance(cycles, 5, True, 38.6)
        advance(cycles, 5, False, 33.0)
        self.assertTrue(cycles.resting)
        advance(cycles, 1, False, 32.4)
        self.assertFalse(cycles.resting)


class RestingHeatSourceTest(unittest.TestCase):
    """The heat source with longer cycles: a need of 34 °C, a margin of 1 K and a band of 5 K."""

    def setUp(self) -> None:
        self.runner = HeatSourceRunner(HeatSourceConfig(max_water=40.0), margin=1.0, margin_rules=2)
        self.now = 0.0
        self.target = 35.0
        self.mode = "heat"

    def minutes(self, count: int, compressor, water: float, needs=None, longer: bool = True, **inputs):
        step = None
        for _ in range(count):
            reading = HeatPumpReading(self.mode, self.target, ("heat", "auto"), 25.0, 55.0, water)
            needs_now = needs or [CircuitNeed(34.0, False)]
            step = self.runner.step(self.now, needs_now, reading, compressor=compressor, longer_cycles=longer, **inputs)
            for command in step.commands:
                if command.kind is HeatSourceCommandKind.SET_TEMPERATURE:
                    self.target = command.temperature
            self.now += MINUTE
        return step

    def test_the_target_drops_by_the_band_and_comes_back(self) -> None:
        self.minutes(5, True, 35.8)
        self.assertEqual(self.target, 35.0)
        step = self.minutes(1, False, 34.0)
        self.assertEqual(self.target, 30.0)
        self.assertEqual(step.target, 30.0)
        self.assertEqual(step.full_target, 35.0)
        self.assertTrue(step.resting)
        self.assertEqual(step.status, HeatSourceStatus.RESTING)
        step = self.minutes(1, True, 29.8)
        self.assertEqual(self.target, 35.0)
        self.assertEqual(step.status, HeatSourceStatus.NORMAL)

    def test_nothing_changes_while_longer_cycles_are_off(self) -> None:
        self.minutes(5, True, 35.8, longer=False)
        step = self.minutes(20, False, 34.0, longer=False)
        self.assertEqual(self.target, 35.0)
        self.assertEqual(step.writes, 0)

    def test_switching_longer_cycles_off_ends_a_rest(self) -> None:
        self.minutes(5, True, 35.8)
        self.minutes(5, False, 34.0)
        self.minutes(1, False, 34.0, longer=False)
        self.assertEqual(self.target, 35.0)

    def test_never_below_the_lowest_water(self) -> None:
        needs = [CircuitNeed(27.0, False)]
        self.minutes(5, True, 28.5, needs)
        self.minutes(1, False, 27.0, needs)
        self.assertEqual(self.target, 25.0)

    def test_a_short_circuit_or_a_needy_room_ends_a_rest(self) -> None:
        for need in (CircuitNeed(34.0, True), CircuitNeed(34.0, False, True, True)):
            self.minutes(5, True, 35.8)
            self.minutes(3, False, 34.0)
            self.assertEqual(self.target, 30.0)
            step = self.minutes(1, False, 32.0, [need])
            self.assertEqual(self.target, 35.0)
            self.assertFalse(step.resting)

    def test_a_rest_teaches_neither_the_margin_nor_the_sensors(self) -> None:
        self.runner = HeatSourceRunner(HeatSourceConfig(max_water=40.0), margin=3.0, margin_rules=2)
        self.minutes(5, True, 37.5)
        step = self.minutes(1, False, 36.0)
        self.assertEqual(self.target, 32.0)
        # The water right at the lowered target is what comes back from the buffer.
        step = self.minutes(180, False, 32.3, buffer_top=33.0)
        self.assertIsNone(step.reference)
        self.assertEqual(step.margin, 3.0)
        self.assertEqual(step.buffer_correction, 0.0)

    def test_hot_water_gives_the_full_target_back(self) -> None:
        self.minutes(5, True, 35.8)
        self.minutes(3, False, 34.0)
        self.assertEqual(self.target, 30.0)
        self.minutes(1, True, 45.0, hot_water=True)
        self.assertEqual(self.target, 35.0)

    def test_a_rest_goes_on_when_the_circuits_come_back(self) -> None:
        self.minutes(5, True, 35.8)
        self.minutes(3, False, 34.0)
        off = [CircuitNeed(34.0, False, running=False)]
        step = self.minutes(30, False, 33.5, off)
        self.assertEqual((step.status, self.target), (HeatSourceStatus.IDLE, 25.0))
        self.assertFalse(step.resting)
        # The buffer is still warm, so the heat pump does not start for it.
        step = self.minutes(1, False, 33.0)
        self.assertEqual((step.status, self.target), (HeatSourceStatus.RESTING, 30.0))

    def test_a_buffer_that_cooled_meanwhile_is_heated_at_once(self) -> None:
        self.minutes(5, True, 35.8)
        self.minutes(3, False, 34.0)
        self.minutes(30, False, 28.0, [CircuitNeed(34.0, False, running=False)])
        step = self.minutes(1, False, 28.0)
        self.assertEqual((step.status, self.target), (HeatSourceStatus.NORMAL, 35.0))

    def test_no_rest_in_observe_or_hand_back_mode(self) -> None:
        for mode in (Mode.OBSERVE, Mode.HANDBACK):
            self.runner = HeatSourceRunner(HeatSourceConfig(max_water=40.0), mode, margin=1.0, margin_rules=2)
            self.minutes(5, True, 35.8)
            step = self.minutes(3, False, 34.0)
            self.assertFalse(step.resting)

    def test_a_rest_survives_a_restart(self) -> None:
        self.minutes(5, True, 35.8)
        self.minutes(3, False, 34.0)
        stored = self.runner.snapshot()
        self.assertTrue(stored["resting"])
        self.runner = HeatSourceRunner(HeatSourceConfig(max_water=40.0), margin=1.0, margin_rules=2, resting=True)
        # At first neither the circuits nor the heat pump are there.
        step = self.runner.step(self.now, [], HeatPumpReading(), longer_cycles=True)
        self.assertEqual((step.resting, step.commands), (False, ()))
        self.now += MINUTE
        step = self.minutes(2, False, 33.0)
        self.assertTrue(step.resting)
        self.assertEqual(self.target, 30.0)


if __name__ == "__main__":
    unittest.main()

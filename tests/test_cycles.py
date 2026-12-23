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


def advance(cycles: CycleKeeper, minutes: int, compressor, water, allowed=True, needed=False, target=TARGET, **more):
    """Return the events of these minutes."""
    events = []
    for _ in range(minutes):
        events.append(cycles.step(MINUTE, compressor, water, target, allowed, needed, **more))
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
        self.assertEqual(advance(cycles, 1, False, 38.4, needed=True), [CycleEvent.GIVEN_UP])
        # It rests, but only until the water falls to what the circuits need.
        self.assertEqual((cycles.resting, cycles.shallow, cycles.offset), (True, True, 0.0))
        self.assertEqual(advance(cycles, 1, True, 37.9), [CycleEvent.RESTARTED])

    def test_a_room_that_starts_to_need_heat_keeps_the_rest_short(self) -> None:
        cycles = keeper()
        advance(cycles, 5, True, 38.6)
        advance(cycles, 5, False, 36.0)
        self.assertEqual(cycles.offset, -5.0)
        self.assertEqual(advance(cycles, 1, False, 36.6, needed=True), [CycleEvent.GIVEN_UP])
        self.assertEqual((cycles.resting, cycles.offset), (True, 0.0))
        # It stays short, so that the target does not go up and down with the room.
        self.assertEqual(advance(cycles, 5, False, 36.6), [])
        self.assertEqual(cycles.offset, 0.0)

    def test_the_switch_ends_a_rest(self) -> None:
        cycles = keeper()
        advance(cycles, 5, True, 38.6)
        advance(cycles, 5, False, 36.0)
        advance(cycles, 1, False, 36.0, allowed=False)
        self.assertFalse(cycles.resting)

    def test_a_rest_goes_on_after_hot_water(self) -> None:
        cycles = keeper()
        advance(cycles, 5, True, 38.6)
        advance(cycles, 30, False, 36.0)
        self.assertEqual(advance(cycles, 30, True, 60.0, away=True), [])
        # The compressor stops a moment after the valve has turned back.
        self.assertEqual(advance(cycles, 1, True, 62.0), [])
        self.assertEqual(advance(cycles, 30, False, 36.0), [])
        self.assertTrue(cycles.resting)
        self.assertEqual(advance(cycles, 1, True, 32.9), [CycleEvent.RESTARTED])

    def test_a_heat_pump_that_goes_on_heating_after_hot_water_ends_the_rest(self) -> None:
        cycles = keeper()
        advance(cycles, 5, True, 38.6)
        advance(cycles, 30, False, 36.0)
        advance(cycles, 30, True, 60.0, away=True)
        self.assertEqual(advance(cycles, 3, True, 37.0), [CycleEvent.RESTARTED])

    def test_hot_water_does_not_count_as_a_warm_buffer(self) -> None:
        cycles = keeper()
        advance(cycles, 5, False, 34.0)
        advance(cycles, 30, True, 60.0, away=True)
        advance(cycles, 1, True, 62.0)
        self.assertEqual(advance(cycles, 5, False, 45.0), [])
        self.assertFalse(cycles.resting)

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


class SwingTest(unittest.TestCase):
    """How far a run warms the water, and what the runs teach."""

    def run_from(self, cycles: CycleKeeper, start: float, minutes: int, **more) -> None:
        advance(cycles, 3, False, start, **more)
        advance(cycles, 1, True, start + 1.0, **more)
        advance(cycles, minutes - 1, True, TARGET + 0.5, **more)

    def test_a_run_from_warm_water_goes_past_the_target(self) -> None:
        cycles = keeper(swing=4.0)
        advance(cycles, 3, False, 37.5)
        advance(cycles, 1, True, 36.0)
        # Not before the water has reached what the circuits need.
        self.assertEqual((cycles.lifting, cycles.offset), (False, 0.0))
        advance(cycles, 1, True, 37.6)
        self.assertTrue(cycles.lifting)
        self.assertAlmostEqual(cycles.offset, 3.5)

    def test_a_run_from_cool_water_needs_no_lift(self) -> None:
        cycles = keeper(swing=4.0)
        self.run_from(cycles, 33.0, 10)
        self.assertEqual((cycles.lifting, cycles.offset), (False, 0.0))

    def test_the_lift_has_its_limits(self) -> None:
        cycles = keeper(swing=8.0, max_lift=6.0)
        self.run_from(cycles, 37.9, 5)
        self.assertAlmostEqual(cycles.offset, 6.0)
        cycles = keeper(swing=8.0)
        self.run_from(cycles, 37.9, 5, highest=40.0)
        self.assertAlmostEqual(cycles.offset, 2.0)
        # A run cut short by the highest temperature does not ask for more.
        advance(cycles, 1, False, 38.0)
        self.assertEqual(cycles.swing, 8.0)
        cycles = keeper(swing=4.0)
        self.run_from(cycles, 37.9, 5, highest=40.0)
        advance(cycles, 1, False, 38.0)
        self.assertEqual(cycles.swing, 4.0)

    def test_a_short_run_makes_the_next_one_longer(self) -> None:
        cycles = keeper(swing=4.0)
        for _ in range(3):
            self.run_from(cycles, 37.9, 5)
            advance(cycles, 1, False, 38.0)
        self.assertEqual(cycles.swing, 7.0)
        for _ in range(3):
            self.run_from(cycles, 37.9, 5)
            advance(cycles, 1, False, 38.0)
        self.assertEqual(cycles.swing, 8.0)

    def test_a_long_run_makes_the_next_one_shorter(self) -> None:
        cycles = keeper(swing=4.0)
        self.run_from(cycles, 37.9, 25)
        advance(cycles, 1, False, 38.0)
        self.assertEqual(cycles.swing, 4.0)
        for _ in range(9):
            self.run_from(cycles, 37.9, 40)
            advance(cycles, 1, False, 38.0)
        self.assertEqual(cycles.swing, 2.0)

    def test_an_interrupted_run_teaches_nothing(self) -> None:
        cycles = keeper(swing=4.0)
        self.run_from(cycles, 37.9, 5)
        # A defrost: the run goes on afterwards, still warming the buffer.
        advance(cycles, 5, True, 30.0, away=True)
        advance(cycles, 3, True, 38.6)
        self.assertAlmostEqual(cycles.offset, 3.9)
        self.assertEqual(advance(cycles, 1, False, 38.0), [CycleEvent.RESTED])
        self.assertEqual(cycles.swing, 4.0)

    def test_a_run_seen_only_in_part_is_left_alone(self) -> None:
        # After a restart of Home Assistant nobody knows where the run started.
        cycles = keeper(swing=4.0)
        advance(cycles, 5, True, 38.5)
        self.assertEqual(cycles.offset, 0.0)
        advance(cycles, 1, False, 38.0)
        self.assertEqual(cycles.swing, 4.0)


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

    def test_a_short_circuit_or_a_needy_room_gets_the_full_target_back(self) -> None:
        for need in (CircuitNeed(34.0, True), CircuitNeed(34.0, False, True, True)):
            self.minutes(5, True, 35.8)
            self.minutes(3, False, 34.0)
            self.assertEqual(self.target, 30.0)
            step = self.minutes(1, False, 32.0, [need])
            # The heat pump starts by itself, since its water is below what it is asked for again.
            self.assertEqual((self.target, step.full_target), (35.0, 35.0))
            self.minutes(1, True, 32.0, [need])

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

    def test_a_run_after_a_short_rest_warms_the_buffer(self) -> None:
        behind = [CircuitNeed(34.0, False, True, True)]
        self.minutes(5, True, 35.8, behind)
        self.minutes(5, False, 34.8, behind)
        step = self.minutes(1, True, 34.0, behind)
        self.assertEqual((self.target, step.lifting), (35.0, False))
        step = self.minutes(1, True, 35.0, behind)
        self.assertEqual((self.target, step.full_target, step.lifting), (38.8, 35.0, True))
        self.assertEqual(step.status, HeatSourceStatus.NORMAL)
        self.minutes(1, False, 38.0, behind)
        self.assertEqual(self.target, 35.0)

    def test_the_lift_stays_within_the_highest_water(self) -> None:
        behind = [CircuitNeed(38.0, False, True, True)]
        self.target = 39.0
        self.minutes(5, False, 38.5, behind)
        self.minutes(3, True, 39.2, behind)
        self.assertEqual(self.target, 40.0)

    def test_the_target_stays_low_through_hot_water(self) -> None:
        self.minutes(5, True, 35.8)
        self.minutes(3, False, 34.0)
        self.assertEqual(self.target, 30.0)
        self.minutes(30, True, 55.0, hot_water=True)
        self.assertEqual(self.target, 30.0)
        step = self.minutes(5, False, 34.0)
        self.assertEqual((self.target, step.status), (30.0, HeatSourceStatus.RESTING))

    def test_what_was_learned_survives_a_restart(self) -> None:
        self.minutes(5, False, 34.8)
        self.minutes(5, True, 35.8)
        self.minutes(1, False, 35.0)
        stored = self.runner.snapshot()
        self.assertEqual(stored["swing"], 5.0)
        self.assertEqual(HeatSourceRunner(swing=stored["swing"]).swing, 5.0)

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

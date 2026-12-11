"""Being away: rooms at 17 °C, their own targets kept, and nothing learned."""

import unittest

from custom_components.what_the_heat.core.runner import (
    CommandKind,
    Mode,
    PresetConfig,
    RunnerConfig,
    ThermostatReading,
    ZoneRunner,
)
from custom_components.what_the_heat.core.sun import SolarConfig
from custom_components.what_the_heat.core.zone import ZoneConfig

MINUTE = 60.0
HOUR = 3600.0
PRESETS = PresetConfig(open="comfort", closed="sleep")


class Room:
    """A room with a thermostat whose presets follow the commands."""

    def __init__(self, target: float = 22.0, temperature: float = 22.0, presets: PresetConfig | None = PRESETS, **state) -> None:
        self.temperature = temperature
        self.setpoint = target
        self.preset = "custom"
        self.temperatures = {"comfort": 0.0, "sleep": 0.0}
        self.presets = presets
        self.now_s = 0.0
        self.runner = ZoneRunner(
            RunnerConfig(zone=ZoneConfig(target=target, smoothing_s=0.0), sun=SolarConfig(min_sunny_days=0), presets=presets),
            Mode.ACTIVE,
            **{"integral": 40.0, **state},
        )

    def step(self, minutes: int = 1, **inputs):
        step = None
        for _ in range(minutes):
            reading = ThermostatReading(
                temperature=self.temperature,
                setpoint=self.setpoint,
                hvac_mode="heat",
                hvac_action="idle",
                hvac_modes=("heat",),
                preset_mode=self.preset if self.presets else None,
                open_preset_temperature=self.temperatures["comfort"],
                closed_preset_temperature=self.temperatures["sleep"],
            )
            step = self.runner.step(self.now_s, reading, 30.0, **inputs)
            for command in step.commands:
                if command.kind is CommandKind.SET_PRESET_TEMPERATURE:
                    self.temperatures[command.preset] = command.temperature
                elif command.kind is CommandKind.SET_PRESET:
                    self.preset = command.preset
                elif command.kind is CommandKind.SET_TEMPERATURE:
                    self.preset, self.setpoint = "custom", command.temperature
            if self.preset in self.temperatures:
                self.setpoint = self.temperatures[self.preset]
            self.now_s += MINUTE
        return step


class AwayTest(unittest.TestCase):
    def test_a_room_is_kept_at_17_and_its_own_target_stays(self) -> None:
        room = Room(target=22.0)
        room.step(5)
        room.runner.set_away(True)
        room.step(3)
        self.assertEqual(room.runner.target, 22.0)
        self.assertEqual(room.runner.effective_target, 17.0)
        self.assertEqual(room.temperatures, {"comfort": 20.0, "sleep": 14.0})
        self.assertEqual(room.setpoint, 14.0)

    def test_the_own_target_applies_again_afterwards(self) -> None:
        room = Room(target=22.0)
        room.step(5)
        room.runner.set_away(True)
        room.temperature = 17.5
        room.step(60)
        room.runner.set_away(False)
        step = room.step(3)
        self.assertEqual(room.runner.effective_target, 22.0)
        self.assertTrue(step.decision.valve_open)
        self.assertEqual(room.temperatures, {"comfort": 25.0, "sleep": 19.0})
        self.assertEqual(room.setpoint, 25.0)

    def test_a_room_with_a_lower_target_keeps_it(self) -> None:
        room = Room(target=15.0, temperature=16.0)
        room.runner.set_away(True)
        room.step(3)
        self.assertEqual(room.runner.effective_target, 15.0)

    def test_the_room_still_heats_when_it_gets_colder_than_17(self) -> None:
        room = Room(target=22.0)
        room.runner.set_away(True)
        room.temperature = 16.0
        step = room.step(30)
        self.assertGreater(step.decision.duty, 50.0)
        self.assertTrue(step.decision.valve_open)

    def test_a_target_changed_while_away_applies_afterwards(self) -> None:
        room = Room(target=22.0)
        room.step(5)
        room.runner.set_away(True)
        room.runner.target = 20.0
        room.step(2)
        self.assertEqual(room.runner.effective_target, 17.0)
        room.runner.set_away(False)
        room.step(2)
        self.assertEqual(room.runner.effective_target, 20.0)

    def test_a_setpoint_set_on_the_wall_while_away_becomes_the_own_target(self) -> None:
        room = Room(target=22.0)
        room.step(5)
        room.runner.set_away(True)
        room.step(5)
        room.preset, room.setpoint = "custom", 21.0
        room.step(5)
        self.assertEqual(room.runner.target, 21.0)
        self.assertEqual(room.runner.effective_target, 17.0)
        self.assertEqual(room.setpoint, 14.0)

    def test_observe_mode_ignores_it(self) -> None:
        room = Room(target=22.0)
        room.runner.set_mode(Mode.OBSERVE)
        room.runner.set_away(True)
        step = room.step(5)
        self.assertEqual(room.runner.effective_target, 22.0)
        self.assertEqual(step.commands, ())

    def test_handed_back_for_want_of_readings_the_own_target_survives(self) -> None:
        # Without readings for an hour the thermostat gets the plain 17, which leaves the preset.
        for away_ends_first in (False, True):
            room = Room(target=22.0)
            room.step(5)
            room.runner.set_away(True)
            room.step(5)
            room.temperature = None
            room.step(70)
            self.assertEqual((room.preset, room.setpoint), ("custom", 17.0))
            if away_ends_first:
                room.runner.set_away(False)
            # The thermostat answers again, but ignores commands for a while.
            room.temperature = 18.0
            for _ in range(10):
                room.step()
                room.preset, room.setpoint = "custom", 17.0
            self.assertEqual(room.runner.target, 22.0, away_ends_first)


class AwayLearningTest(unittest.TestCase):
    def sunny_days(self, room: Room, temperature: float, days: int = 3) -> None:
        room.temperature = temperature
        for day in range(days):
            for hour in range(24):
                sun = 1.0 if 9 <= hour < 16 else 0.0
                room.step(60, sun=sun, date=f"2026-12-{day + 1:02d}", hour=float(hour))

    def test_a_cooling_room_does_not_pass_for_one_the_sun_warms(self) -> None:
        room = Room(target=22.0)
        room.runner.set_away(True)
        self.sunny_days(room, 20.0)
        self.assertEqual(max(room.runner.learned().sun_profile), 0.0)
        self.assertEqual(room.runner.learned().sunny_days, 0)
        # The same days at home would have taught it a lot.
        home = Room(target=17.0)
        self.sunny_days(home, 20.0)
        self.assertGreater(max(home.runner.learned().sun_profile), 50.0)

    def test_the_integral_stays(self) -> None:
        room = Room(target=22.0)
        room.step(5)
        before = room.runner.learned().demand, room.step().decision.integral
        room.runner.set_away(True)
        for temperature in (21.0, 18.0, 16.8, 17.2):
            room.temperature = temperature
            step = room.step(6 * 60, outdoor=-5.0)
        self.assertAlmostEqual(step.decision.integral, before[1])
        self.assertEqual(room.runner.learned().outdoor_weight, 0.0)

    def test_learning_waits_until_the_room_is_back_near_its_target(self) -> None:
        room = Room(target=22.0)
        room.runner.set_away(True)
        room.temperature = 17.0
        room.step(10)
        room.runner.set_away(False)
        integral = room.step(10).decision.integral
        room.temperature = 21.4
        self.assertEqual(room.step(60).decision.integral, integral)
        self.assertTrue(room.runner.learning_paused)
        room.temperature = 21.6
        room.step()
        self.assertFalse(room.runner.learning_paused)
        room.temperature = 21.9  # close enough for the valve not to be simply open all the time
        self.assertGreater(room.step(60).decision.integral, integral)

    def test_a_room_that_never_gets_there_learns_again_after_two_days(self) -> None:
        room = Room(target=22.0, temperature=20.0)
        room.runner.set_away(True)
        room.step()
        room.runner.set_away(False)
        room.step(47 * 60)
        self.assertTrue(room.runner.learning_paused)
        room.step(2 * 60)
        self.assertFalse(room.runner.learning_paused)

    def test_a_room_that_hardly_cooled_learns_at_once(self) -> None:
        room = Room(target=22.0, temperature=21.8)
        room.runner.set_away(True)
        room.step(10)
        room.runner.set_away(False)
        room.step()
        self.assertFalse(room.runner.learning_paused)


class AwayRestartTest(unittest.TestCase):
    def test_it_survives_a_restart(self) -> None:
        room = Room(target=22.0)
        room.step(5)
        room.runner.set_away(True)
        room.step(5)
        saved = room.runner.snapshot()
        self.assertEqual(saved["target"], 22.0)
        restarted = Room(target=saved["target"], temperature=17.0, away=saved["away"], recovery_s=saved["recovery_s"])
        restarted.step(3)
        self.assertEqual(restarted.runner.effective_target, 17.0)
        # Ended while Home Assistant was down: the room still waits before it learns.
        ended = Room(target=saved["target"], temperature=17.0, away=saved["away"], recovery_s=saved["recovery_s"])
        ended.runner.set_away(False)
        ended.step()
        self.assertEqual(ended.runner.effective_target, 22.0)
        self.assertTrue(ended.runner.learning_paused)

    def test_the_wait_survives_a_restart_too(self) -> None:
        room = Room(target=22.0, temperature=17.0)
        room.runner.set_away(True)
        room.step()
        room.runner.set_away(False)
        room.step(60)
        saved = room.runner.snapshot()
        restarted = Room(target=22.0, temperature=17.0, away=saved["away"], recovery_s=saved["recovery_s"])
        self.assertTrue(restarted.runner.learning_paused)
        self.assertAlmostEqual(saved["recovery_s"], HOUR, delta=2 * MINUTE)


if __name__ == "__main__":
    unittest.main()

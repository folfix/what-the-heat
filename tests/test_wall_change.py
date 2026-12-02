import unittest

from custom_components.what_the_heat.core.runner import (
    CommandKind,
    Mode,
    PresetConfig,
    RunnerConfig,
    ThermostatReading,
    ZoneRunner,
)
from custom_components.what_the_heat.core.zone import ZoneConfig

MINUTE = 60.0


class Device:
    """A thermostat with presets, which someone can also change on the wall.

    Like the real one, a step on the wall leaves any preset for custom.
    """

    def __init__(self, setpoint: float = 23.0, temperature: float = 22.0) -> None:
        self.setpoint = setpoint
        self.temperature = temperature
        self.preset = "custom"
        self.presets = {"comfort": 26.0, "sleep": 18.0}
        self.follows = True

    def reading(self) -> ThermostatReading:
        heating = self.temperature <= self.setpoint - 0.3
        return ThermostatReading(
            temperature=self.temperature,
            setpoint=self.setpoint,
            hvac_mode="heat",
            hvac_action="heating" if heating else "idle",
            hvac_modes=("heat",),
            preset_mode=self.preset,
            open_preset_temperature=self.presets["comfort"],
            closed_preset_temperature=self.presets["sleep"],
        )

    def press(self, setpoint: float) -> None:
        self.preset = "custom"
        self.setpoint = setpoint

    def apply(self, step) -> None:
        if not self.follows:
            return
        for command in step.commands:
            if command.kind is CommandKind.SET_TEMPERATURE:
                self.press(command.temperature)
            elif command.kind is CommandKind.SET_PRESET:
                self.preset = command.preset
                self.setpoint = self.presets[command.preset]
            elif command.kind is CommandKind.SET_PRESET_TEMPERATURE:
                self.presets[command.preset] = command.temperature
                if self.preset == command.preset:
                    self.setpoint = command.temperature


def run(runner: ZoneRunner, device: Device, minutes: int, start_minute: int = 0):
    step = None
    for minute in range(start_minute, start_minute + minutes):
        step = runner.step(minute * MINUTE, device.reading(), 32.0)
        device.apply(step)
    return step


def runner(mode: Mode = Mode.ACTIVE, integral: float = 100.0, presets: bool = True) -> ZoneRunner:
    # A large integral keeps the valve open, so the open setpoint stays on the wall.
    config = RunnerConfig(zone=ZoneConfig(target=23.0), presets=PresetConfig() if presets else None)
    return ZoneRunner(config, mode, integral=integral)


class PresetValveTest(unittest.TestCase):
    def test_the_presets_get_the_band_and_open_the_valve(self) -> None:
        room, device = runner(), Device()
        step = run(room, device, 1)
        kinds = [command.kind for command in step.commands]
        self.assertIn(CommandKind.SET_PRESET_TEMPERATURE, kinds)
        self.assertEqual(device.presets, {"comfort": 26.0, "sleep": 20.0})
        self.assertEqual(device.preset, "comfort")
        self.assertEqual(device.setpoint, 26.0)

    def test_closing_switches_to_the_closed_preset(self) -> None:
        room, device = runner(integral=0.0), Device(temperature=24.0)
        run(room, device, 5)
        self.assertEqual(device.preset, "sleep")
        self.assertEqual(device.setpoint, 20.0)

    def test_a_new_target_moves_the_preset_temperatures(self) -> None:
        room, device = runner(), Device()
        run(room, device, 5)
        room.target = 22.0
        run(room, device, 5, 5)
        self.assertEqual(device.presets, {"comfort": 25.0, "sleep": 19.0})
        self.assertEqual(device.setpoint, 25.0)
        self.assertEqual(device.preset, "comfort")

    def test_a_preset_changed_elsewhere_is_put_back(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        device.presets["comfort"] = 30.0
        run(room, device, 6, 10)
        self.assertEqual(device.presets["comfort"], 26.0)


class WallChangeTest(unittest.TestCase):
    def test_a_setpoint_set_on_the_wall_becomes_the_target(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        self.assertEqual(device.preset, "comfort")
        for value in (25.5, 24.0, 22.0, 20.0):
            device.press(value)
            run(room, device, 1, 10)
        self.assertEqual(room.target, 23.0)
        step = run(room, device, 2, 11)
        self.assertEqual(room.target, 20.0)
        self.assertEqual(step.target_before_change, 23.0)
        run(room, device, 5, 13)
        # The room at 22 °C is now above its target, so the valve closes.
        self.assertEqual(device.preset, "sleep")
        self.assertEqual(device.setpoint, 17.0)
        self.assertEqual(device.presets, {"comfort": 23.0, "sleep": 17.0})

    def test_a_change_a_minute_after_the_valve_closed_is_taken(self) -> None:
        # As on the wall on 2026-12-02: closed at one step, set by hand before the second step after it.
        room, device = runner(integral=0.0), Device(temperature=24.0)
        run(room, device, 1)
        self.assertEqual(device.preset, "sleep")
        run(room, device, 1, 1)
        device.press(22.5)
        step = run(room, device, 1, 2)
        self.assertEqual(step.commands, ())
        run(room, device, 3, 3)
        self.assertEqual(room.target, 22.5)

    def test_nothing_is_written_while_someone_is_still_setting(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        device.press(22.0)
        step = run(room, device, 1, 10)
        self.assertEqual(step.commands, ())
        self.assertEqual(device.preset, "custom")

    def test_the_target_stays_within_its_limits(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        device.press(34.0)
        run(room, device, 4, 10)
        self.assertEqual(room.target, 30.0)

    def test_after_a_restart_the_plain_target_is_no_change(self) -> None:
        # The thermostat holds the plain target in custom, and the first commands fail.
        room, device = runner(), Device(setpoint=23.0)
        device.follows = False
        run(room, device, 10)
        self.assertEqual(room.target, 23.0)

    def test_a_setpoint_set_while_the_integration_was_off_is_taken(self) -> None:
        room, device = runner(), Device(setpoint=22.0)
        device.follows = False
        run(room, device, 4)
        self.assertEqual(room.target, 22.0)

    def test_custom_is_taken_at_once_without_waiting_for_a_confirmation(self) -> None:
        room, device = runner(integral=0.0), Device(temperature=24.0)
        run(room, device, 1)
        self.assertEqual(device.preset, "sleep")
        device.press(22.0)
        step = run(room, device, 1, 1)
        self.assertEqual(step.commands, ())
        run(room, device, 3, 2)
        self.assertEqual(room.target, 22.0)

    def test_without_presets_a_setpoint_set_on_the_wall_becomes_the_target(self) -> None:
        room, device = runner(presets=False), Device()
        run(room, device, 10)
        self.assertEqual(device.setpoint, 26.0)
        device.press(21.5)
        run(room, device, 4, 10)
        self.assertEqual(room.target, 21.5)
        self.assertEqual(device.setpoint, 24.5)

    def test_without_presets_a_command_that_did_not_arrive_is_sent_again(self) -> None:
        room, device = runner(integral=0.0, presets=False), Device(temperature=24.0)
        run(room, device, 10)
        room.target = 24.0
        device.follows = False
        run(room, device, 10, 10)
        self.assertEqual(room.target, 24.0)
        device.follows = True
        run(room, device, 10, 20)
        self.assertEqual(device.setpoint, 21.0)

    def test_in_hand_back_mode_the_target_takes_the_new_setpoint(self) -> None:
        room, device = runner(mode=Mode.HANDBACK), Device()
        run(room, device, 10)
        self.assertEqual(device.setpoint, 23.0)
        device.press(21.5)
        run(room, device, 10, 10)
        self.assertEqual(room.target, 21.5)
        self.assertEqual(device.setpoint, 21.5)

    def test_in_observe_mode_the_target_follows_the_thermostat(self) -> None:
        room, device = runner(mode=Mode.OBSERVE), Device(setpoint=22.0)
        run(room, device, 5)
        self.assertEqual(room.target, 23.0)
        device.press(21.5)
        run(room, device, 4, 5)
        self.assertEqual(room.target, 21.5)

    def test_a_target_changed_in_home_assistant_is_no_wall_change(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        room.target = 22.0
        step = run(room, device, 10, 10)
        self.assertEqual(room.target, 22.0)
        self.assertEqual(device.setpoint, 25.0)
        self.assertIsNone(step.target_before_change)


class SuspendedTest(unittest.TestCase):
    def test_switched_off_nothing_is_written_and_the_target_follows_the_thermostat(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        room.set_suspended(True)
        # Switching off gives the thermostat its plain target, which is done outside the runner.
        device.press(23.0)
        run(room, device, 1, 10)
        device.press(22.0)
        step = run(room, device, 5, 11)
        self.assertEqual(step.commands, ())
        self.assertEqual(room.target, 22.0)
        self.assertEqual(room.mode, Mode.ACTIVE)
        room.set_suspended(False)
        run(room, device, 5, 16)
        self.assertEqual(device.preset, "comfort")
        self.assertEqual(device.presets["comfort"], 25.0)


if __name__ == "__main__":
    unittest.main()

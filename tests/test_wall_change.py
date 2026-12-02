import unittest

from custom_components.what_the_heat.core.runner import (
    CommandKind,
    Mode,
    RunnerConfig,
    ThermostatReading,
    ZoneRunner,
)
from custom_components.what_the_heat.core.zone import ZoneConfig

MINUTE = 60.0


class Device:
    """A thermostat that takes commands, and whose setpoint someone can change on the wall."""

    def __init__(self, setpoint: float = 23.0, temperature: float = 22.0) -> None:
        self.setpoint = setpoint
        self.temperature = temperature
        self.follows = True

    def reading(self) -> ThermostatReading:
        heating = self.temperature <= self.setpoint - 0.3
        return ThermostatReading(
            temperature=self.temperature,
            setpoint=self.setpoint,
            hvac_mode="heat",
            hvac_action="heating" if heating else "idle",
            hvac_modes=("heat",),
        )

    def apply(self, step) -> None:
        for command in step.commands:
            if command.kind is CommandKind.SET_TEMPERATURE and self.follows:
                self.setpoint = command.temperature


def run(runner: ZoneRunner, device: Device, minutes: int, start_minute: int = 0):
    step = None
    for minute in range(start_minute, start_minute + minutes):
        step = runner.step(minute * MINUTE, device.reading(), 32.0)
        device.apply(step)
    return step


def runner(mode: Mode = Mode.ACTIVE, integral: float = 100.0) -> ZoneRunner:
    # A large integral keeps the valve open, so the open setpoint stays on the wall.
    return ZoneRunner(RunnerConfig(zone=ZoneConfig(target=23.0)), mode, integral=integral)


class WallChangeTest(unittest.TestCase):
    def test_a_step_down_on_the_wall_lowers_the_target_by_as_much(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        self.assertEqual(device.setpoint, 26.0)
        device.setpoint = 25.5
        step = run(room, device, 1, 10)
        self.assertEqual(room.target, 22.5)
        self.assertEqual(step.target_before_change, 23.0)
        self.assertEqual(step.commands, ())
        run(room, device, 10, 11)
        self.assertEqual(device.setpoint, 25.5)
        self.assertEqual(room.target, 22.5)

    def test_a_step_up_while_closed_raises_the_target(self) -> None:
        room, device = runner(integral=0.0), Device(temperature=24.0)
        run(room, device, 10)
        self.assertEqual(device.setpoint, 20.0)
        device.setpoint = 21.0
        run(room, device, 1, 10)
        self.assertEqual(room.target, 24.0)

    def test_a_command_that_did_not_arrive_is_sent_again_not_taken_over(self) -> None:
        room, device = runner(integral=0.0), Device(temperature=24.0)
        run(room, device, 10)
        room.target = 24.0
        device.follows = False
        run(room, device, 10, 10)
        self.assertEqual(room.target, 24.0)
        device.follows = True
        run(room, device, 10, 20)
        self.assertEqual(device.setpoint, 21.0)

    def test_nothing_is_taken_over_before_the_thermostat_took_a_command(self) -> None:
        # After a restart the thermostat holds the plain target, and the first command fails.
        room, device = runner(), Device(setpoint=23.0)
        device.follows = False
        device.setpoint = 22.0
        run(room, device, 10)
        self.assertEqual(room.target, 23.0)

    def test_the_plain_target_on_the_thermostat_is_not_a_change(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        device.setpoint = 23.0
        run(room, device, 1, 10)
        self.assertEqual(room.target, 23.0)

    def test_the_target_stays_within_its_limits(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        device.setpoint = 34.5
        run(room, device, 1, 10)
        self.assertEqual(room.target, 30.0)

    def test_in_hand_back_mode_the_target_takes_the_new_setpoint(self) -> None:
        room, device = runner(mode=Mode.HANDBACK), Device()
        run(room, device, 10)
        self.assertEqual(device.setpoint, 23.0)
        device.setpoint = 21.5
        run(room, device, 10, 10)
        self.assertEqual(room.target, 21.5)
        self.assertEqual(device.setpoint, 21.5)

    def test_in_observe_mode_the_target_follows_the_thermostat(self) -> None:
        room, device = runner(mode=Mode.OBSERVE), Device(setpoint=22.0)
        run(room, device, 5)
        self.assertEqual(room.target, 23.0)
        device.setpoint = 21.5
        run(room, device, 1, 5)
        self.assertEqual(room.target, 21.5)

    def test_a_target_changed_in_home_assistant_is_no_wall_change(self) -> None:
        room, device = runner(), Device()
        run(room, device, 10)
        room.target = 22.0
        step = run(room, device, 10, 10)
        self.assertEqual(room.target, 22.0)
        self.assertEqual(device.setpoint, 25.0)
        self.assertIsNone(step.target_before_change)


if __name__ == "__main__":
    unittest.main()

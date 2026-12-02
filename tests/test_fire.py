import unittest

from custom_components.what_the_heat.core.fire import FireConfig, FireCorrection, FireDetector, FireLearningConfig
from custom_components.what_the_heat.core.runner import Mode, RunnerConfig, ThermostatReading, ZoneRunner
from custom_components.what_the_heat.core.zone import ZoneConfig

MINUTE = 60.0
HOUR = 3600.0


class FireDetectorTest(unittest.TestCase):
    def test_nothing_known_without_readings(self) -> None:
        detector = FireDetector()
        self.assertIsNone(detector.update(0.0, None, None))
        self.assertFalse(detector.recent(0.0))

    def test_the_running_pump_means_a_fire(self) -> None:
        detector = FireDetector()
        self.assertTrue(detector.update(0.0, 40.0, True))

    def test_a_quickly_warming_jacket_means_a_fire_before_the_pump_starts(self) -> None:
        detector = FireDetector()
        detector.update(0.0, 36.0, False)
        detector.update(5 * MINUTE, 37.0, False)
        self.assertFalse(detector.burning)
        self.assertTrue(detector.update(10 * MINUTE, 38.5, False))

    def test_a_warm_jacket_alone_is_no_fire(self) -> None:
        detector = FireDetector()
        for minute in range(0, 60, 5):
            detector.update(minute * MINUTE, 41.4, False)
        self.assertFalse(detector.burning)

    def test_a_slow_rise_is_no_fire(self) -> None:
        detector = FireDetector()
        for minute in range(0, 60, 5):
            detector.update(minute * MINUTE, 35.0 + minute * 0.02, False)
        self.assertFalse(detector.burning)

    def test_warming_below_the_threshold_is_no_fire(self) -> None:
        detector = FireDetector()
        detector.update(0.0, 20.0, None)
        self.assertFalse(detector.update(10 * MINUTE, 25.0, None))

    def test_learning_stays_paused_for_a_while_after_the_fire(self) -> None:
        detector = FireDetector()
        detector.update(0.0, 50.0, True)
        detector.update(MINUTE, 45.0, False)
        self.assertFalse(detector.burning)
        self.assertTrue(detector.recent(HOUR))
        self.assertFalse(detector.recent(MINUTE + FireConfig().pause_after_s))

    def test_the_last_fire_survives_a_restart(self) -> None:
        detector = FireDetector()
        detector.update(0.0, 50.0, True)
        restored = FireDetector(**detector.snapshot())
        self.assertTrue(restored.recent(HOUR))


class FireCorrectionTest(unittest.TestCase):
    def test_nothing_changes_without_a_fire(self) -> None:
        correction = FireCorrection(weight=20.0)
        self.assertEqual(correction.feedforward(False), 0.0)
        self.assertEqual(correction.feedforward(None), 0.0)
        correction.learn(-1.0, HOUR, False)
        self.assertEqual(correction.weight, 20.0)

    def test_a_room_too_warm_during_a_fire_learns_to_need_less(self) -> None:
        correction = FireCorrection()
        correction.learn(-0.5, HOUR, True)
        self.assertAlmostEqual(correction.weight, FireLearningConfig().rate * 0.5)
        self.assertAlmostEqual(correction.feedforward(True), -correction.weight)

    def test_a_room_too_cold_during_a_fire_learns_back_but_never_below_zero(self) -> None:
        correction = FireCorrection(weight=2.0)
        correction.learn(0.5, HOUR, True)
        self.assertEqual(correction.weight, 0.0)

    def test_the_weight_is_limited(self) -> None:
        correction = FireCorrection()
        correction.learn(-3.0, 10 * HOUR, True)
        self.assertEqual(correction.weight, FireLearningConfig().max_weight)


def reading(temperature: float) -> ThermostatReading:
    return ThermostatReading(temperature=temperature, setpoint=24.0, hvac_mode="heat", hvac_action="idle", hvac_modes=("heat",))


class RunnerFireTest(unittest.TestCase):
    def runner(self, **state) -> ZoneRunner:
        return ZoneRunner(RunnerConfig(zone=ZoneConfig(target=23.0)), Mode.ACTIVE, integral=40.0, **state)

    def test_a_room_overheated_by_the_fire_learns_and_then_opens_less(self) -> None:
        runner = self.runner()
        for minute in range(0, 121, 1):
            runner.step(minute * MINUTE, reading(23.6), 32.0, fire=True, fire_recent=True)
        weight = runner.learned().fire_weight
        self.assertGreater(weight, 0.0)
        for minute in range(121, 181):
            quiet = runner.step(minute * MINUTE, reading(23.0), 32.0, fire=False, fire_recent=True)
        self.assertEqual(quiet.decision.fire, 0.0)
        self.assertGreater(quiet.decision.duty, 0.0)
        step = runner.step(181 * MINUTE, reading(23.0), 32.0, fire=True, fire_recent=True)
        self.assertLess(step.decision.fire, 0.0)
        self.assertLess(step.decision.duty, quiet.decision.duty)
        self.assertAlmostEqual(runner.learned().fire_weight, weight, places=2)

    def test_the_weather_and_the_sun_learn_nothing_around_a_fire(self) -> None:
        runner = self.runner(outdoor={"weight": 1.0, "usual": 0.0, "smoothed": -5.0, "history_s": 2 * 86400.0})
        for minute in range(0, 61):
            runner.step(minute * MINUTE, reading(22.5), 32.0, outdoor=-5.0, fire=False, fire_recent=True)
        self.assertEqual(runner.learned().outdoor_weight, 1.0)

    def test_the_fire_weight_survives_a_restart_and_a_reset_forgets_it(self) -> None:
        runner = self.runner(fire={"weight": 12.0})
        self.assertEqual(ZoneRunner(**{"fire": runner.snapshot()["fire"]}).learned().fire_weight, 12.0)
        runner.reset_learning()
        self.assertEqual(runner.learned().fire_weight, 0.0)


if __name__ == "__main__":
    unittest.main()

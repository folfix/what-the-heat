"""The heat pump's measurements: cycles, days and the comparison at equal outdoor temperature."""

import unittest

from custom_components.what_the_heat.core.heat_pump_log import HeatPumpLog, PumpMinute, replay

MINUTE = 60.0
HOUR = 3600.0


class Pump:
    """A heat pump with counters, running and pausing for whole minutes."""

    def __init__(self, log: HeatPumpLog) -> None:
        self.log = log
        self.now = 0.0
        self.electricity = 1000.0
        self.heat = 5000.0

    def minutes(self, count: int, running: bool, power: float = 1.2, cop: float = 3.0, date: str | None = None, **values) -> None:
        for _ in range(count):
            self.now += MINUTE
            if running:
                self.electricity += power / 60.0
                self.heat += power * cop / 60.0
            minute = PumpMinute(
                **{"compressor": running, "electricity": self.electricity, "heat": self.heat, "outdoor": 7.0, "target": 36.0, **values}
            )
            self.log.add(self.now, date or f"day {int(self.now // 86400)}", minute)

    def cycles(self, count: int, run: int, pause: int, **values) -> None:
        for _ in range(count):
            self.minutes(run, True, **values)
            self.minutes(pause, False, **values)


class HeatPumpLogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.log = HeatPumpLog()
        self.pump = Pump(self.log)
        self.pump.minutes(1, False)

    def test_counts_starts_run_time_and_cop(self) -> None:
        self.pump.cycles(10, 5, 4)
        today = self.log.today
        self.assertEqual(today["starts"], 10)
        self.assertEqual(today["run_mean_min"], 5.0)
        self.assertAlmostEqual(today["electricity_kwh"], 1.0)
        self.assertEqual(today["cop"], 3.0)
        self.assertEqual(today["hot_water_electricity_kwh"], 0.0)
        cycles = self.log.cycles
        self.assertEqual(len(cycles), 9)
        self.assertEqual((cycles[0]["run_min"], cycles[0]["pause_min"]), (4.0, 5.0))
        self.assertEqual(cycles[-1]["cop"], 3.0)
        self.assertEqual(self.log.last_run, cycles[-1])

    def test_hot_water_is_kept_apart(self) -> None:
        self.pump.cycles(3, 5, 4)
        self.pump.minutes(30, True, power=3.0, cop=2.0, hot_water=True)
        self.pump.minutes(5, False)
        today = self.log.today
        self.assertEqual(today["cop"], 3.0)
        self.assertEqual(today["starts"], 3)
        self.assertAlmostEqual(today["hot_water_electricity_kwh"], 1.5)
        self.assertEqual(today["hot_water_cop"], 2.0)
        # The run with hot water in it has no COP, so the one before it stays the last.
        self.pump.minutes(5, True)
        self.assertTrue(self.log.cycles[-1]["mixed"])
        self.assertEqual(self.log.last_run["cop"], 3.0)

    def test_a_day_is_closed_when_the_date_changes(self) -> None:
        self.pump.cycles(5, 5, 4, date="2026-01-01")
        self.pump.cycles(2, 5, 4, date="2026-01-02")
        self.assertEqual([row["date"] for row in self.log.days][-1], "2026-01-01")
        self.assertEqual(self.log.days[-1]["starts"], 5)
        self.assertEqual(self.log.today["starts"], 2)

    def test_compares_only_at_the_same_outdoor_temperature(self) -> None:
        self.pump.cycles(80, 5, 4, cop=2.5)
        self.pump.cycles(80, 5, 4, cop=4.0, outdoor=11.0)
        self.pump.cycles(20, 25, 25, cop=3.0, longer=True)
        comparison = self.log.comparison()
        by_start = {row["from"]: row for row in comparison["rows"]}
        self.assertEqual(sorted(by_start), [6, 10])
        self.assertIsNone(by_start[10]["longer"])
        self.assertIsNone(by_start[10]["saved_pct"])
        # The same heat at a COP of 3 instead of 2.5 takes a sixth less electricity.
        self.assertAlmostEqual(by_start[6]["saved_pct"], 16.7, delta=0.3)
        self.assertAlmostEqual(comparison["saved_pct"], 16.7, delta=0.3)
        self.assertGreater(comparison["saved_kwh"], 0)

    def test_no_verdict_from_a_few_hours(self) -> None:
        self.pump.cycles(80, 5, 4)
        self.pump.cycles(4, 25, 25, longer=True)
        self.assertIsNone(self.log.comparison()["saved_pct"])

    def test_the_first_hour_after_a_change_counts_for_neither(self) -> None:
        self.pump.cycles(20, 5, 5)
        self.pump.minutes(59, False, longer=True)
        self.assertIsNone(self.log.comparison()["rows"][0]["longer"])
        self.pump.minutes(30, False, longer=True)
        self.assertGreater(self.log.comparison()["rows"][0]["longer"]["hours"], 0.4)

    def test_time_without_a_need_is_not_compared(self) -> None:
        self.pump.minutes(120, False, counted=False)
        self.assertLess(self.log.comparison()["rows"][0]["own"]["hours"] if self.log.comparison()["rows"] else 0.0, 0.1)

    def test_a_gap_a_reset_and_a_missing_counter_add_nothing_false(self) -> None:
        self.pump.cycles(3, 5, 4)
        before = self.log.today["electricity_kwh"]
        # Nothing was read for hours, and the counter went on.
        self.pump.now += 5 * HOUR
        self.pump.electricity += 10.0
        self.pump.minutes(1, False)
        self.assertEqual(self.log.today["electricity_kwh"], before)
        # The counter starts from zero again.
        self.pump.electricity = 0.0
        self.pump.minutes(1, False)
        self.assertEqual(self.log.today["electricity_kwh"], before)
        # One reading is missing, and the next one brings what was used meanwhile.
        self.pump.minutes(1, True, electricity=None)
        self.pump.minutes(1, True)
        self.assertAlmostEqual(self.log.today["electricity_kwh"], before + 0.04, places=2)

    def test_two_readings_at_one_moment_are_no_gap(self) -> None:
        self.pump.minutes(3, True)
        self.log.add(self.pump.now, "day 0", PumpMinute(compressor=True, electricity=self.pump.electricity, heat=self.pump.heat))
        self.pump.minutes(3, True)
        self.pump.minutes(3, False)
        self.pump.minutes(1, True)
        self.assertFalse(self.log.last_run["mixed"])
        self.assertEqual(self.log.today["starts"], 2)

    def test_counts_rests_and_those_given_up(self) -> None:
        self.pump.minutes(5, True, longer=True)
        self.pump.minutes(10, False, longer=True, resting=True)
        self.pump.minutes(1, False, longer=True, given_up=True)
        self.assertEqual((self.log.today["rests"], self.log.today["given_up"]), (1, 1))
        self.assertIn("rest", {row[3] for row in self.log.samples})

    def test_continues_after_a_restart(self) -> None:
        self.pump.cycles(5, 5, 4)
        copy = HeatPumpLog(self.log.snapshot())
        self.assertEqual(copy.today, self.log.today)
        self.assertEqual(copy.comparison(), self.log.comparison())
        self.assertEqual(copy.samples, self.log.samples)
        self.assertFalse(copy.is_empty)
        self.assertTrue(HeatPumpLog().is_empty)

    def test_other_rules_of_longer_cycles_leave_the_comparison(self) -> None:
        self.pump.cycles(60, 5, 5)
        self.pump.cycles(60, 30, 30, longer=True)
        stored = self.log.snapshot()
        self.assertIsNotNone(HeatPumpLog(stored).comparison()["saved_pct"])
        # Saved by a version that had no number for its rules yet.
        del stored["longer_rules"]
        log = HeatPumpLog(stored)
        [row] = log.comparison()["rows"]
        self.assertIsNotNone(row["own"])
        self.assertIsNone(row["longer"])
        self.assertEqual(log.days, HeatPumpLog(self.log.snapshot()).days)

    def test_samples_cover_one_day(self) -> None:
        self.pump.minutes(26 * 60, False, asked=36.0, water=35.04)
        samples = self.log.samples
        self.assertLessEqual(samples[-1][0] - samples[0][0], 24 * HOUR)
        self.assertEqual(samples[-1][1:], [36.0, 35.0, "off"])

    def test_replays_recorded_history(self) -> None:
        compressor, electricity, heat = [], [(0.0, 100.0)], [(0.0, 200.0)]
        for cycle in range(60):
            start = 600.0 * cycle + 120.0
            compressor += [(start, True), (start + 300.0, False)]
            electricity.append((start + 300.0, 100.0 + 0.1 * (cycle + 1)))
            heat.append((start + 300.0, 200.0 + 0.3 * (cycle + 1)))
        series = {"compressor": compressor, "electricity": electricity, "heat": heat, "outdoor": [(0.0, 6.5)]}
        count = replay(self.log, series, 0.0, 36000.0, lambda now_s: "2026-01-01")
        self.assertEqual(count, 599)
        own = self.log.comparison()["rows"][0]["own"]
        self.assertEqual(own["cop"], 3.0)
        self.assertAlmostEqual(own["starts"], 59, delta=1)
        self.assertAlmostEqual(own["run_mean_min"], 5.0, delta=0.2)


if __name__ == "__main__":
    unittest.main()

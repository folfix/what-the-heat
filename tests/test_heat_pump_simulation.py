"""The simulated house: longer cycles must save electricity without costing comfort."""

import unittest

from tests.simulation.heat_pump import WEATHERS, run


class HeatPumpSimulationTest(unittest.TestCase):
    def test_longer_cycles_save_electricity_and_keep_the_rooms(self) -> None:
        mild = next(iter(WEATHERS.values()))
        own = run(mild, None, days=5.0, settle_days=3.0)
        longer = run(mild, 5.0, days=5.0, settle_days=3.0)
        self.assertGreater(own.starts_per_day, 80)
        # Hot water, four times a day, ends some of the runs early with either kind of control.
        self.assertLess(longer.starts_per_day, own.starts_per_day / 2)
        self.assertGreater(longer.run_median_min, 15)
        self.assertLess(longer.electricity_kwh_day, own.electricity_kwh_day * 0.92)
        self.assertGreater(longer.within_band_pct, 99.0)
        self.assertLess(longer.rms, own.rms + 0.03)
        # The rests must not talk the margin up.
        self.assertLessEqual(longer.margin, own.margin)

    def test_a_room_that_falls_behind_costs_neither_the_long_runs_nor_the_comfort(self) -> None:
        mild = next(iter(WEATHERS.values()))
        house = {"scale": 0.7, "floors": 2.0, "behind_hours": (2.0, 10.0)}
        own = run(mild, None, days=5.0, settle_days=3.0, **house)
        longer = run(mild, 5.0, days=5.0, settle_days=3.0, **house)
        self.assertLess(longer.starts_per_day, own.starts_per_day / 3)
        self.assertGreater(longer.run_median_min, 15)
        self.assertLess(longer.electricity_kwh_day, own.electricity_kwh_day * 0.88)
        self.assertGreater(longer.within_band_pct, 99.0)
        self.assertLess(longer.rms, own.rms + 0.03)


if __name__ == "__main__":
    unittest.main()

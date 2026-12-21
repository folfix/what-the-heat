"""The simulated house: longer cycles must save electricity without costing comfort."""

import unittest

from tests.simulation.heat_pump import WEATHERS, run


class HeatPumpSimulationTest(unittest.TestCase):
    def test_longer_cycles_save_electricity_and_keep_the_rooms(self) -> None:
        mild = next(iter(WEATHERS.values()))
        own = run(mild, None, days=5.0, settle_days=3.0)
        longer = run(mild, 5.0, days=5.0, settle_days=3.0)
        self.assertGreater(own.starts_per_day, 80)
        self.assertLess(longer.starts_per_day, own.starts_per_day / 3)
        self.assertGreater(longer.run_median_min, 15)
        self.assertLess(longer.electricity_kwh_day, own.electricity_kwh_day * 0.95)
        self.assertGreater(longer.within_band_pct, 99.0)
        self.assertLess(longer.rms, own.rms + 0.03)
        # The rests must not talk the margin up.
        self.assertLessEqual(longer.margin, own.margin)


if __name__ == "__main__":
    unittest.main()

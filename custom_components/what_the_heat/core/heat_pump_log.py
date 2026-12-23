"""What the heat pump's cycles cost: starts, run times, electricity, heat and the COP.

The electricity and the heat come from the heat pump's own counters. What it uses for
domestic hot water is kept apart, since its water is much hotter and says nothing about the
house. The COP depends on the weather more than on anything the integration does, so the
time with longer cycles and the time with the heat pump's own control are compared only at
the same outdoor temperature, in steps of 2 °C.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields

BIN_K = 2
MAX_DAYS = 400
MAX_CYCLES = 60
SAMPLE_S = 120.0
SAMPLES_S = 24 * 3600.0
# Longer gaps, such as a night without Home Assistant, are left out.
MAX_GAP_S = 10 * 60.0
# The buffer needs this long to forget the other kind of control after a change.
SETTLE_S = 3600.0
# The rules longer cycles worked by. What was measured with other rules says nothing about these,
# so its totals leave the comparison. The days keep it.
LONGER_RULES = 2
# A comparison needs this many hours of both kinds at one outdoor temperature.
MIN_COMPARE_H = 6.0


@dataclass(frozen=True)
class PumpMinute:
    """The heat pump during one interval, as read at its end. Counters are in kWh."""

    compressor: bool | None = None
    hot_water: bool = False
    defrost: bool = False
    electricity: float | None = None
    heat: float | None = None
    outdoor: float | None = None
    target: float | None = None  # the full target, without a rest
    asked: float | None = None  # what the heat pump is asked for now
    water: float | None = None
    longer: bool = False  # longer cycles are in force
    resting: bool = False
    given_up: bool = False  # a rest was just kept short, because the rooms needed heat
    # False while the fire does the work, no circuit runs or the heat pump is handed back.
    counted: bool = True


@dataclass
class _Sums:
    """Running totals of space heating."""

    seconds: float = 0.0
    run_s: float = 0.0
    starts: int = 0
    electricity: float = 0.0
    heat: float = 0.0
    outdoor_s: float = 0.0
    outdoor_sum: float = 0.0
    target_s: float = 0.0
    target_sum: float = 0.0

    def add(self, dt_s: float, minute: PumpMinute, electricity: float, heat: float, start: bool) -> None:
        self.seconds += dt_s
        self.electricity += electricity
        self.heat += heat
        self.starts += start
        if minute.compressor:
            self.run_s += dt_s
        if minute.outdoor is not None:
            self.outdoor_s += dt_s
            self.outdoor_sum += minute.outdoor * dt_s
        if minute.target is not None:
            self.target_s += dt_s
            self.target_sum += minute.target * dt_s

    def row(self) -> dict:
        hours = self.seconds / 3600.0
        return {
            "hours": round(hours, 1),
            "starts": self.starts,
            "starts_per_day": round(self.starts / hours * 24.0, 1) if hours > 0 else None,
            "run_h": round(self.run_s / 3600.0, 2),
            "run_mean_min": round(self.run_s / 60.0 / self.starts, 1) if self.starts else None,
            "electricity_kwh": round(self.electricity, 2),
            "heat_kwh": round(self.heat, 2),
            "cop": cop(self.heat, self.electricity),
            "outdoor_mean": round(self.outdoor_sum / self.outdoor_s, 1) if self.outdoor_s > 0 else None,
            "target_mean": round(self.target_sum / self.target_s, 1) if self.target_s > 0 else None,
        }


@dataclass
class _Day(_Sums):
    """One calendar day, with hot water beside the heating."""

    date: str = ""
    longer_s: float = 0.0
    rests: int = 0
    given_up: int = 0
    hot_water_s: float = 0.0
    hot_water_electricity: float = 0.0
    hot_water_heat: float = 0.0

    def row(self) -> dict:
        return {
            "date": self.date,
            **super().row(),
            "longer_pct": round(self.longer_s / self.seconds * 100.0) if self.seconds > 0 else None,
            "rests": self.rests,
            "given_up": self.given_up,
            "hot_water_h": round(self.hot_water_s / 3600.0, 2),
            "hot_water_electricity_kwh": round(self.hot_water_electricity, 2),
            "hot_water_heat_kwh": round(self.hot_water_heat, 2),
            "hot_water_cop": cop(self.hot_water_heat, self.hot_water_electricity),
        }


@dataclass
class _Cycle:
    """One run of the compressor and the pause after it."""

    start: float
    longer: bool = False
    run_s: float = 0.0
    pause_s: float = 0.0
    electricity: float = 0.0
    heat: float = 0.0
    outdoor: float | None = None
    top: float | None = None
    bottom: float | None = None
    # Hot water, a defrost or a gap in the readings came between, so its figures say little.
    mixed: bool = False

    def row(self) -> dict:
        return {
            "start": round(self.start),
            "run_min": round(self.run_s / 60.0, 1),
            "pause_min": round(self.pause_s / 60.0, 1),
            "cop": None if self.mixed else cop(self.heat, self.electricity),
            "outdoor": self.outdoor,
            "water_high": self.top,
            "water_low": self.bottom,
            "longer": self.longer,
            "mixed": self.mixed,
        }


def cop(heat: float, electricity: float) -> float | None:
    """Return the heat made from each unit of electricity, once there is enough to tell."""
    return round(heat / electricity, 2) if electricity >= 0.05 else None


def _known(kind: type, data: dict) -> dict:
    # Saved state may come from a version with other fields.
    names = {item.name for item in fields(kind)}
    return {key: value for key, value in data.items() if key in names}


class HeatPumpLog:
    """Adds up what the heat pump does, by day, by outdoor temperature and by cycle."""

    def __init__(self, stored: dict | None = None) -> None:
        stored = stored or {}
        self._rows: list[dict] = list(stored.get("rows") or [])
        day = stored.get("day")
        self._day = _Day(**_known(_Day, day)) if day else None
        same_rules = stored.get("longer_rules") == LONGER_RULES
        self._totals = {
            key: _Sums(**_known(_Sums, value))
            for key, value in (stored.get("totals") or {}).items()
            if same_rules or not key.startswith("longer|")
        }
        self._cycles: list[dict] = list(stored.get("cycles") or [])
        self._samples: list[list] = list(stored.get("samples") or [])
        self._cycle: _Cycle | None = None
        self._last_s: float | None = None
        self._last: PumpMinute | None = None
        self._running: bool | None = None
        self._longer: bool | None = stored.get("longer")
        self._longer_since_s: float = stored.get("longer_since", -math.inf)

    def snapshot(self) -> dict:
        """Return everything needed to continue after a restart."""
        return {
            "rows": list(self._rows),
            "day": asdict(self._day) if self._day else None,
            "totals": {key: asdict(value) for key, value in self._totals.items()},
            "cycles": list(self._cycles),
            "samples": list(self._samples),
            "longer": self._longer,
            "longer_rules": LONGER_RULES,
            **({"longer_since": self._longer_since_s} if math.isfinite(self._longer_since_s) else {}),
        }

    @property
    def is_empty(self) -> bool:
        """Return whether nothing worth comparing has been measured yet."""
        return not self._totals and not self._rows

    @property
    def today(self) -> dict | None:
        """Return the current day so far."""
        return self._day.row() if self._day else None

    @property
    def days(self) -> list[dict]:
        """Return the completed days, oldest first."""
        return list(self._rows)

    @property
    def cycles(self) -> list[dict]:
        """Return the last completed cycles, oldest first."""
        return list(self._cycles)

    @property
    def current(self) -> dict | None:
        """Return the cycle under way: the last run and the pause since."""
        return self._cycle.row() if self._cycle else None

    @property
    def last_run(self) -> dict | None:
        """Return the last completed cycle whose COP is known: a run and the pause after it."""
        return next((cycle for cycle in reversed(self._cycles) if cycle["cop"] is not None), None)

    @property
    def samples(self) -> list[list]:
        """Return the last day as [time, asked, water, state] rows, oldest first."""
        return list(self._samples)

    def add(self, now_s: float, date: str, minute: PumpMinute) -> None:
        """Add the interval since the last call to the given date."""
        dt_s = 0.0 if self._last_s is None else now_s - self._last_s
        last = self._last
        gap = last is None or dt_s < 0 or dt_s > MAX_GAP_S
        electricity = 0.0 if gap else _used(last.electricity, minute.electricity)
        heat = 0.0 if gap else _used(last.heat, minute.heat)
        # A counter that is missing for a moment keeps its last value, so nothing is lost.
        if last is not None and not gap:
            minute_kept = PumpMinute(
                **{
                    **asdict(minute),
                    "electricity": last.electricity if minute.electricity is None else minute.electricity,
                    "heat": last.heat if minute.heat is None else minute.heat,
                }
            )
        else:
            minute_kept = minute
        self._last, self._last_s = minute_kept, now_s
        if self._day is None or self._day.date != date:
            if self._day is not None:
                self._rows.append(self._day.row())
                del self._rows[:-MAX_DAYS]
            self._day = _Day(date=date)
        if minute.longer != self._longer:
            if self._longer is not None:
                self._longer_since_s = now_s
            self._longer = minute.longer
        self._sample(now_s, minute)
        # The counters lag behind by up to a minute, so the interval after hot water is its too.
        hot_water = minute.hot_water or (last is not None and last.hot_water)
        start = self._follow_cycle(now_s, dt_s, minute, electricity, heat, gap, hot_water)
        day = self._day
        if minute.resting and last is not None and not last.resting:
            day.rests += 1
        day.given_up += minute.given_up
        if gap:
            return
        if hot_water:
            day.hot_water_s += dt_s
            day.hot_water_electricity += electricity
            day.hot_water_heat += heat
            return
        day.add(dt_s, minute, electricity, heat, start)
        if minute.longer:
            day.longer_s += dt_s
        if minute.outdoor is None or not minute.counted or now_s - self._longer_since_s < SETTLE_S:
            return
        key = f"{'longer' if minute.longer else 'own'}|{math.floor(minute.outdoor / BIN_K) * BIN_K}"
        self._totals.setdefault(key, _Sums()).add(dt_s, minute, electricity, heat, start)

    def _follow_cycle(
        self, now_s: float, dt_s: float, minute: PumpMinute, electricity: float, heat: float, gap: bool, hot_water: bool
    ) -> bool:
        """Follow the compressor, and return whether it has just started for the house."""
        running = minute.compressor
        start = bool(running) and self._running is False and not hot_water
        cycle = self._cycle
        if cycle is not None:
            if gap or hot_water or minute.defrost:
                cycle.mixed = True
            if not start:
                if running:
                    cycle.run_s += dt_s
                else:
                    cycle.pause_s += dt_s
            else:
                cycle.pause_s += dt_s
            cycle.electricity += electricity
            cycle.heat += heat
            if minute.water is not None and not hot_water:
                cycle.top = minute.water if cycle.top is None else max(cycle.top, minute.water)
                cycle.bottom = minute.water if cycle.bottom is None else min(cycle.bottom, minute.water)
        if start:
            if cycle is not None:
                self._cycles.append(cycle.row())
                del self._cycles[:-MAX_CYCLES]
            self._cycle = _Cycle(start=now_s, longer=minute.longer, outdoor=minute.outdoor)
        if running is not None:
            self._running = running
        return start

    def _sample(self, now_s: float, minute: PumpMinute) -> None:
        if self._samples and now_s - self._samples[-1][0] < SAMPLE_S - 5.0:
            return
        if minute.compressor is None:
            state = None
        elif minute.hot_water:
            state = "hot_water"
        elif minute.defrost:
            state = "defrost"
        elif minute.compressor:
            state = "run"
        else:
            state = "rest" if minute.resting else "off"
        self._samples.append([round(now_s), _round(minute.asked), _round(minute.water), state])
        while self._samples and self._samples[0][0] < now_s - SAMPLES_S:
            self._samples.pop(0)

    def comparison(self) -> dict:
        """Compare longer cycles with the heat pump's own control at the same outdoor temperatures.

        `saved_pct` is how much less electricity the heat made with longer cycles took than it
        would have taken at the COP of the heat pump's own control, over the temperatures seen
        for long enough with both. None until there are any.
        """
        rows = []
        expected = used = hours = 0.0
        for start in sorted({int(key.split("|")[1]) for key in self._totals}):
            own = self._totals.get(f"own|{start}")
            longer = self._totals.get(f"longer|{start}")
            comparable = (
                own is not None
                and longer is not None
                and min(own.seconds, longer.seconds) >= MIN_COMPARE_H * 3600.0
                and min(own.heat, own.electricity, longer.heat, longer.electricity) > 0
            )
            saved = None
            if comparable:
                would = longer.heat * own.electricity / own.heat
                expected += would
                used += longer.electricity
                hours += longer.seconds / 3600.0
                saved = round((1.0 - longer.electricity / would) * 100.0, 1)
            rows.append(
                {
                    "from": start,
                    "to": start + BIN_K,
                    "own": own.row() if own else None,
                    "longer": longer.row() if longer else None,
                    "saved_pct": saved,
                }
            )
        return {
            "rows": rows,
            "saved_pct": round((1.0 - used / expected) * 100.0, 1) if expected > 0 else None,
            "saved_kwh": round(expected - used, 1) if expected > 0 else None,
            "hours": round(hours, 1),
            "min_hours": MIN_COMPARE_H,
        }


def _used(before: float | None, after: float | None) -> float:
    """Return what a counter has grown by. One that went back was reset or replaced."""
    if before is None or after is None or after < before or after - before > 20.0:
        return 0.0
    return after - before


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


Series = list[tuple[float, float | bool | None]]


def replay(
    log: HeatPumpLog, series: dict[str, Series], start_s: float, end_s: float, date: Callable[[float], str], step_s: float = 60.0
) -> int:
    """Feed the log with recorded history, minute by minute, and return the number of minutes.

    `series` holds the recorded changes of each field of PumpMinute, oldest first. It is how
    the time before the measurements began gets into the comparison.
    """
    place = dict.fromkeys(series, -1)
    now_s = start_s
    count = 0
    while now_s <= end_s:
        values = {}
        for name, changes in series.items():
            index = place[name]
            while index + 1 < len(changes) and changes[index + 1][0] <= now_s:
                index += 1
            place[name] = index
            if index >= 0 and changes[index][1] is not None:
                values[name] = changes[index][1]
        if "compressor" in values:
            log.add(now_s, date(now_s), PumpMinute(**values))
            count += 1
        now_s += step_s
    return count

"""Compares the heat pump's own control with longer cycles of several bands, on an assumed house.

Six assumed rooms on two circuits draw their water through mixing valves from a layered
buffer, which a heat pump warms by its own rules: it stops once its water is a little above
its target, and starts again a few minutes later when the water coming back to it is below
the target. The rooms, the circuits and the heat source run the integration's own code. The
heat pump's figures are assumed, close to a 12 kW air-to-water unit at its lowest output, so
the results compare the bands with each other and do not predict a real house.
Run from the repository root with: python -m tests.simulation.heat_pump
"""

from __future__ import annotations

import math
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace

from custom_components.what_the_heat.core.circuit import CircuitConfig, CircuitRunner, RoomDemand
from custom_components.what_the_heat.core.heat_source import (
    CircuitNeed,
    HeatPumpReading,
    HeatSourceCommandKind,
    HeatSourceConfig,
    HeatSourceRunner,
)
from custom_components.what_the_heat.core.runner import CommandKind, Mode, RunnerConfig, ThermostatReading, ZoneRunner
from custom_components.what_the_heat.core.valve import WatchdogConfig
from custom_components.what_the_heat.core.zone import ZoneConfig

from .harness import DAY_S, STEP_S, Environment
from .pilot import ROOMS
from .plant import Actuator, Room, Thermostat

TARGET = 21.0
BAND = 0.3
DAYS = 9.0
SETTLE_DAYS = 4.0
INNER_S = 10.0  # the buffer and the heat pump move in shorter steps than the rooms
CIRCUITS = (("reference", "low losses", "light room"), ("high losses", "reference", "slow floor"))
HOUSE_SCALE = 0.85
BANDS: tuple[float | None, ...] = (None, 3.0, 4.0, 5.0, 6.0)
WEATHERS: dict[str, dict] = {
    "mild, 8 °C": {"outdoor_mean": 8.0, "outdoor_swing": 2.0},
    "changing, 4 °C": {"outdoor_mean": 4.0, "outdoor_swing": 6.0},
    "cool, 2 °C": {"outdoor_mean": 2.0, "outdoor_swing": 3.0},
    "frost, -8 °C": {"outdoor_mean": -8.0, "outdoor_swing": 3.0},
}
# The heat pump heats hot water at these hours of the day for this long, and does not heat the buffer.
HOT_WATER_HOURS = (3.0, 10.0, 16.0, 21.0)
HOT_WATER_S = 30 * 60.0
WATER_HEAT = 4186.0  # J per litre and kelvin


def _between(x: float, xs: tuple[float, ...], ys: tuple[float, ...]) -> float:
    if x <= xs[0]:
        return ys[0]
    for left, right, low, high in zip(xs, xs[1:], ys, ys[1:]):
        if x <= right:
            return low + (high - low) * (x - left) / (right - left)
    return ys[-1]


class Buffer:
    """A layered tank. Heights are shares of it from the top."""

    def __init__(self, temperature: float, litres: float = 660.0, layers: int = 20) -> None:
        self.layers = [temperature - 4.0 * index / layers for index in range(layers)]
        self._node = litres / layers
        self._to = lambda height: min(layers - 1, int(height * layers))
        self.supply_port, self.draw_port = self._to(0.0), self._to(0.12)
        self.return_port, self.circuit_port = self._to(0.33), self._to(0.58)

    def step(self, dt_s: float, pump_flow: float, pump_water: float, draw: float, draw_return: float) -> None:
        """Move the water of both sides through the tank. Flows are in litres a minute."""
        old = self.layers
        count = len(old)
        source = [0.0] * count
        source[self.supply_port] += pump_flow
        source[self.return_port] -= pump_flow
        source[self.circuit_port] += draw
        source[self.draw_port] -= draw
        new = old[:]
        down = 0.0  # the flow into this layer from the one above
        for index in range(count):
            heat = down * (old[index - 1] if down > 0 else old[index]) if index else 0.0
            down += source[index]
            heat -= down * old[index] if down > 0 or index + 1 == count else down * old[index + 1]
            if index == self.supply_port:
                heat += pump_flow * pump_water
            if index == self.return_port:
                heat -= pump_flow * old[index]
            if index == self.circuit_port:
                heat += draw * draw_return
            if index == self.draw_port:
                heat -= draw * old[index]
            new[index] = old[index] + heat / 60.0 * dt_s / self._node
        # The layers mix a little, and warmer water below colder rises.
        for index in range(count - 1):
            exchange = 0.004 * dt_s / 10.0 * (new[index] - new[index + 1])
            new[index] -= exchange
            new[index + 1] += exchange
        for _ in range(3):
            for index in range(count - 1):
                if new[index + 1] > new[index]:
                    new[index] = new[index + 1] = (new[index] + new[index + 1]) / 2.0
        self.layers = new


class HeatPump:
    """Makes at least its lowest output while it runs, and starts and stops by its own rules."""

    FLOW = 23.6
    # Its water pump goes on this long after a stop, and then runs for a moment this often, to
    # see how warm the water coming back is. The compressor starts at the end of such a moment.
    AFTER_RUN_S = 216.0
    LOOK_EVERY_S = 420.0
    LOOK_S = 60.0
    HERTZ = (20.0, 28.0, 40.0, 52.0, 70.0)

    def __init__(self, target: float) -> None:
        self.target = target
        self.running = False
        self.supply = self.back = target
        self.power_kw = 0.0
        self.flow = self.FLOW
        self.starts = 0
        self.runs: list[float] = []
        self._state_s = 0.0

    def step(self, dt_s: float, back: float, outdoor: float, hot_water: bool = False) -> None:
        """Advance by dt_s with this water coming back from the buffer, or while heating hot water."""
        self.back = back
        self._state_s += dt_s
        if hot_water:
            # What it makes and uses for hot water is left out. Afterwards it stands still for a while.
            if self.running:
                self.runs.append(self._state_s / 60.0)
            self.running, self._state_s = False, 0.0
            self.supply, self.power_kw, self.flow = back, 0.0, 0.0
            return
        if not self.running:
            since = (self._state_s - self.AFTER_RUN_S) % self.LOOK_EVERY_S
            looked = self._state_s >= self.AFTER_RUN_S and since < dt_s
            self.flow = self.FLOW if self._state_s <= self.AFTER_RUN_S or since >= self.LOOK_EVERY_S - self.LOOK_S else 0.0
            self.power_kw = 0.12 if self.flow else 0.015
            if self.flow or looked:
                self.supply = back
            if looked and back < self.target - 0.1:
                self.running = True
                self._state_s = 0.0
                self.starts += 1
            return
        self.flow = self.FLOW
        heat_scale = 1.0 + 0.02 * (outdoor - 8.0)
        hertz = 38.0 if self._state_s < 200 else _between(self.target - self.supply, (0.0, 2.0, 5.0, 8.0, 12.0), self.HERTZ)
        heat = _between(hertz, self.HERTZ, (3.8, 5.0, 6.0, 7.2, 9.5)) * heat_scale
        # Warmer water costs about 2.5% more electricity a kelvin.
        power = _between(hertz, self.HERTZ, (0.98, 1.28, 1.67, 2.1, 3.0)) * (1.0 + 0.025 * (self.supply - 37.0))
        # The first minutes of a run make little heat.
        if self._state_s < 75.0:
            heat, power = 0.0, 0.5
        elif self._state_s < 150.0:
            heat *= (self._state_s - 75.0) / 75.0
        aim = back + heat * 1000.0 / (self.FLOW / 60.0 * WATER_HEAT)
        self.supply += (aim - self.supply) * min(1.0, dt_s / 40.0)
        self.power_kw = power + 0.12
        if self._state_s >= 282.0 and self.supply > self.target + 1.0:
            self.runs.append(self._state_s / 60.0)
            self.running = False
            self._state_s = 0.0


@dataclass
class Outcome:
    """One run, after settling."""

    within_band_pct: float
    rms: float
    low: float
    starts_per_day: float
    run_median_min: float
    heat_kwh_day: float
    electricity_kwh_day: float
    cop: float
    target: float
    draw_mean: float
    draw_low: float
    margin: float
    writes_per_day: float


def _room(label: str, scale: float = HOUSE_SCALE, floors: float = 1.0) -> dict:
    parameters, ground = ROOMS[label]
    parameters = parameters.scaled(scale)
    parameters = replace(
        parameters, water_to_floor=parameters.water_to_floor * floors, floor_to_air=parameters.floor_to_air * floors
    )
    thermostat = Thermostat(setpoint=TARGET)
    config = RunnerConfig(zone=ZoneConfig(target=TARGET), watchdog=WatchdogConfig(differential=thermostat.differential))
    return {
        "ground": ground,
        "room": Room(parameters, air=TARGET, floor=TARGET + 3.0, wall=TARGET - 1.0),
        "thermostat": thermostat,
        "actuator": Actuator(),
        "runner": ZoneRunner(config, Mode.ACTIVE, integral=40.0),
        "samples": [],
        "flow": 0.0,
    }


def run(
    weather: dict,
    band: float | None,
    days: float = DAYS,
    settle_days: float = SETTLE_DAYS,
    swing: float | None = None,
    runner: type[HeatSourceRunner] = HeatSourceRunner,
    scale: float = HOUSE_SCALE,
    floors: float = 1.0,
    behind_hours: tuple[float, float] = (0.0, 0.0),
) -> Outcome:
    """Run the house with the heat pump's own control, or with longer cycles of this band.

    With a `swing` the learning starts from it. `floors` scales how easily the floors take heat, so
    that more of it needs cooler water, and between the `behind_hours` a room says it falls behind.
    """
    environment = Environment(**weather)
    circuits = [
        {
            "rooms": [_room(label, scale, floors) for label in group],
            "runner": CircuitRunner(CircuitConfig(min_setpoint=25.0, max_setpoint=38.0), Mode.ACTIVE),
            "setpoint": 32.0,
            "supply": 32.0,
        }
        for group in CIRCUITS
    ]
    config = HeatSourceConfig(max_water=40.0, cycle_band=5.0 if band is None else band, **({} if swing is None else {"cycle_swing": swing}))
    source = runner(config, Mode.ACTIVE, margin=1.0, margin_rules=2)
    buffer = Buffer(34.0)
    pump = HeatPump(34.0)
    needs: list[CircuitNeed] = []
    settle_s = settle_days * DAY_S
    heat = electricity = target_sum = draw_sum = 0.0
    draw_low = 99.0
    count = inner = 0
    starts = writes = runs = 0
    step = None

    def tapped(now_s: float) -> bool:
        since = (now_s % DAY_S) / 3600.0
        return any(hour * 3600.0 <= since * 3600.0 < hour * 3600.0 + HOT_WATER_S for hour in HOT_WATER_HOURS)

    def control(now_s: float) -> None:
        nonlocal step
        away = tapped(now_s)
        reading = HeatPumpReading("heat", pump.target, ("heat", "auto"), 25.0, 55.0, 55.0 if away else pump.supply)
        step = source.step(
            now_s, needs, reading, buffer.layers[0], away, None, False, away or pump.running, band is not None
        )
        for command in step.commands:
            if command.kind is HeatSourceCommandKind.SET_TEMPERATURE:
                pump.target = command.temperature

    for index in range(int(days * DAY_S / STEP_S)):
        now_s = index * STEP_S
        outdoor = environment.outdoor(now_s)
        measuring = now_s >= settle_s
        if index == int(settle_s / STEP_S):
            starts, writes, runs = pump.starts, step.writes, len(pump.runs)
        needs = []
        draw = back_heat = 0.0
        available = buffer.layers[buffer.draw_port]
        for circuit in circuits:
            demands = []
            for item in circuit["rooms"]:
                thermostat = item["thermostat"]
                reading = ThermostatReading(
                    temperature=thermostat.read(item["room"].air),
                    setpoint=thermostat.setpoint,
                    hvac_mode="heat",
                    hvac_action="heating" if thermostat.heating else "idle",
                    hvac_modes=("heat",),
                )
                water = circuit.get("water", circuit["supply"])
                room_step = item["runner"].step(now_s, reading, water, supply=circuit["supply"])
                for command in room_step.commands:
                    if command.kind is CommandKind.SET_TEMPERATURE:
                        thermostat.setpoint = command.temperature
                decision = room_step.decision
                if decision.temperature is not None:
                    demands.append(RoomDemand("room", decision.duty, TARGET - decision.temperature))
            circuit_step = circuit["runner"].step(
                now_s, demands, circuit["supply"], circuit["setpoint"], disturbed=step is not None and step.disturbed
            )
            if circuit_step.command is not None:
                circuit["setpoint"] = circuit_step.command
            circuit["water"] = circuit_step.water if circuit_step.water is not None else circuit["supply"]
            behind = behind_hours[0] <= (now_s % DAY_S) / 3600.0 < behind_hours[1]
            needs.append(CircuitNeed(circuit_step.need, circuit_step.below, True, circuit_step.wants_more or behind))
            aim = min(circuit["setpoint"], available)
            circuit["supply"] += (aim - circuit["supply"]) * (1.0 - math.exp(-STEP_S / 120.0))
            for item in circuit["rooms"]:
                room = item["room"]
                item["flow"] = item["actuator"].step(STEP_S, item["thermostat"].step(room.air))
                taken = room.parameters.water_to_floor * item["flow"] * (circuit["supply"] - room.floor)
                back = circuit["supply"] - taken / (2.2 / 60.0 * WATER_HEAT) if item["flow"] else circuit["supply"]
                room.step(STEP_S, item["flow"], circuit["supply"], outdoor, item["ground"])
                if item["flow"] and available > back + 0.5:
                    # The mixing valve takes from the buffer only what the loop needs.
                    share = max(0.0, taken) * 60.0 / WATER_HEAT / (available - back)
                    draw += share
                    back_heat += share * back
                if measuring:
                    item["samples"].append(room.air)
        control(now_s)
        for part in range(int(STEP_S / INNER_S)):
            was = pump.running
            away = tapped(now_s + part * INNER_S)
            pump.step(INNER_S, buffer.layers[buffer.return_port], outdoor, away)
            if pump.running is not was:
                # The integration reads the heat pump at once when its compressor starts or stops.
                control(now_s + (part + 1) * INNER_S - 0.5)
            buffer.step(INNER_S, pump.flow, pump.supply, draw, back_heat / draw if draw else 0.0)
            if measuring:
                inner += 1
                electricity += pump.power_kw * INNER_S / 3600.0
                heat += pump.flow / 60.0 * WATER_HEAT * max(0.0, pump.supply - pump.back) / 1000.0 * INNER_S / 3600.0
                draw_sum += buffer.layers[buffer.draw_port]
                draw_low = min(draw_low, buffer.layers[buffer.draw_port])
        if measuring:
            count += 1
            target_sum += step.full_target
    measured_days = days - settle_days
    samples = [value for circuit in circuits for item in circuit["rooms"] for value in item["samples"]]
    lengths = sorted(pump.runs[runs:])
    return Outcome(
        sum(1 for value in samples if abs(value - TARGET) <= BAND) / len(samples) * 100.0,
        math.sqrt(sum((value - TARGET) ** 2 for value in samples) / len(samples)),
        min(samples),
        (pump.starts - starts) / measured_days,
        lengths[len(lengths) // 2] if lengths else 0.0,
        heat / measured_days,
        electricity / measured_days,
        heat / electricity,
        target_sum / count,
        draw_sum / inner,
        draw_low,
        step.margin,
        (step.writes - writes) / measured_days,
    )


# The house as it is, and with floors that need cooler water, where a room falls behind for eight hours a day.
HOUSES: dict[str, dict] = {"": {}, "behind": {"scale": 0.7, "floors": 2.0, "behind_hours": (2.0, 10.0)}}


def _job(job: tuple[str, str, float | None]) -> Outcome:
    return run(WEATHERS[job[0]], job[2], **HOUSES[job[1]])


def main() -> None:
    """Print one table: every weather with the heat pump's own control and with each band."""
    jobs = [(weather, house, band) for weather in WEATHERS for house in HOUSES for band in BANDS]
    with ProcessPoolExecutor(max_workers=8) as pool:
        outcomes = dict(zip(jobs, pool.map(_job, jobs)))
    print(f"{'weather':<22} {'band':>5} {'in band':>8} {'rms':>6} {'low':>6} {'starts':>7} {'run':>6} {'heat':>6} "
          f"{'el.':>6} {'COP':>5} {'saved':>6} {'target':>7} {'draw':>6} {'lowest':>7} {'margin':>7} {'wr/d':>5}")
    for (weather, house, band), o in outcomes.items():
        own = outcomes[weather, house, None]
        print(
            f"{f'{weather} {house}':<22} {'own' if band is None else f'{band:.0f} K':>5} {o.within_band_pct:>7.1f}% {o.rms:>6.3f} {o.low:>6.2f} "
            f"{o.starts_per_day:>7.0f} {o.run_median_min:>5.0f}m {o.heat_kwh_day:>6.1f} {o.electricity_kwh_day:>6.2f} {o.cop:>5.2f} "
            f"{(1 - o.electricity_kwh_day / own.electricity_kwh_day) * 100:>5.1f}% {o.target:>7.1f} {o.draw_mean:>6.1f} "
            f"{o.draw_low:>7.1f} {o.margin:>7.1f} {o.writes_per_day:>5.0f}"
        )


if __name__ == "__main__":
    main()

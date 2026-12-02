"""Compares fixed mixing valve setpoints with the circuit choosing its own, on assumed rooms.

Several assumed room types share one circuit. The source is ideal: the water follows the
valve's setpoint within minutes, so this compares how the circuit and the rooms work
together, not the heat pump or the buffer. The results compare the variants with each
other and do not predict a real house.
Run from the repository root with: python -m tests.simulation.circuit
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from custom_components.what_the_heat.core.circuit import CircuitConfig, CircuitRunner, RoomDemand
from custom_components.what_the_heat.core.runner import CommandKind, Mode, RunnerConfig, ThermostatReading, ZoneRunner
from custom_components.what_the_heat.core.valve import WatchdogConfig
from custom_components.what_the_heat.core.zone import ZoneConfig

from .harness import DAY_S, STEP_S, Environment
from .pilot import ROOMS
from .plant import Actuator, Room, Thermostat

TARGET = 21.0
DAYS = 21.0
SETTLE_DAYS = 9.0
BAND = 0.3
# The water reaches the valve's new setpoint with this time constant.
VALVE_LAG_S = 10 * 60.0
FRONTS = (0.0, -3.0, -6.0, -4.0, 0.0, 3.0, 1.0)
GROUPS: dict[str, tuple[str, ...]] = {
    "even rooms": ("reference", "low losses", "light room", "slow floor"),
    "one needy room": ("reference", "low losses", "high losses", "light room"),
    "cold ground": ("cold ground", "reference", "slow floor", "heavy air"),
}
SCENARIOS: dict[str, dict] = {
    "mild, 5 °C": {"outdoor_mean": 5.0, "outdoor_swing": 4.0},
    "fronts around 0 °C": {"outdoor_mean": 0.0, "outdoor_swing": 5.0, "outdoor_days": FRONTS},
    "frost, -8 °C": {"outdoor_mean": -8.0, "outdoor_swing": 4.0},
}


@dataclass
class Outcome:
    """Means over the rooms of one run, after settling."""

    within_band_pct: float
    rms: float
    low: float
    water: float
    mean_duty: float
    highest_duty: float
    changes_per_day: float


def run(group: tuple[str, ...], scenario: dict, fixed: float | None) -> Outcome:
    """Run the rooms of a group on one circuit, at a fixed setpoint or with the circuit deciding."""
    environment = Environment(**scenario)
    rooms = []
    for label in group:
        parameters, ground = ROOMS[label]
        thermostat = Thermostat(setpoint=TARGET)
        config = RunnerConfig(zone=ZoneConfig(target=TARGET), watchdog=WatchdogConfig(differential=thermostat.differential))
        rooms.append(
            {
                "label": label,
                "ground": ground,
                "room": Room(parameters, air=TARGET, floor=TARGET + 3.0, wall=TARGET - 1.0),
                "thermostat": thermostat,
                "actuator": Actuator(),
                "runner": ZoneRunner(config, Mode.ACTIVE, integral=40.0),
                "samples": [],
                "duty": 0.0,
            }
        )
    circuit = CircuitRunner(CircuitConfig(min_setpoint=25.0, max_setpoint=38.0), Mode.ACTIVE)
    valve_setpoint = 32.0 if fixed is None else fixed
    supply = valve_setpoint
    water = supply
    changes = 0
    water_sum = highest_sum = duty_sum = 0.0
    count = 0
    settle_s = SETTLE_DAYS * DAY_S
    for index in range(int(DAYS * DAY_S / STEP_S)):
        now_s = index * STEP_S
        supply += (valve_setpoint - supply) * (1.0 - math.exp(-STEP_S / VALVE_LAG_S))
        demands = []
        for item in rooms:
            thermostat, runner = item["thermostat"], item["runner"]
            reading = ThermostatReading(
                temperature=thermostat.read(item["room"].air),
                setpoint=thermostat.setpoint,
                hvac_mode="heat",
                hvac_action="heating" if thermostat.heating else "idle",
                hvac_modes=("heat",),
            )
            step = runner.step(now_s, reading, water)
            for command in step.commands:
                if command.kind is CommandKind.SET_TEMPERATURE:
                    thermostat.setpoint = command.temperature
            decision = step.decision
            item["duty"] = decision.duty
            if decision.temperature is not None:
                demands.append(RoomDemand(item["label"], decision.duty, TARGET - decision.temperature))
        if fixed is None:
            step = circuit.step(now_s, demands, supply, valve_setpoint)
            water = step.water if step.water is not None else supply
            if step.command is not None:
                valve_setpoint = step.command
                if now_s >= settle_s:
                    changes += 1
        else:
            water = supply
        for item in rooms:
            relay = item["thermostat"].step(item["room"].air)
            flow = item["actuator"].step(STEP_S, relay)
            item["room"].step(STEP_S, flow, supply, environment.outdoor(now_s), item["ground"])
            if now_s >= settle_s:
                item["samples"].append(item["room"].air)
        if now_s >= settle_s:
            count += 1
            water_sum += supply
            duties = [item["duty"] for item in rooms]
            highest_sum += max(duties)
            duty_sum += sum(duties) / len(duties)
    within = [sum(1 for value in item["samples"] if abs(value - TARGET) <= BAND) / len(item["samples"]) * 100.0 for item in rooms]
    rms = [math.sqrt(sum((value - TARGET) ** 2 for value in item["samples"]) / len(item["samples"])) for item in rooms]
    lows = [min(item["samples"]) for item in rooms]
    return Outcome(
        sum(within) / len(within),
        sum(rms) / len(rms),
        min(lows),
        water_sum / count,
        duty_sum / count,
        highest_sum / count,
        changes / (DAYS - SETTLE_DAYS),
    )


def main() -> None:
    """Print, for each scenario and group of rooms, fixed setpoints against the circuit deciding."""
    variants: dict[str, float | None] = {"fixed 30": 30.0, "fixed 32": 32.0, "fixed 35": 35.0, "circuit": None}
    totals: dict[str, list[Outcome]] = {name: [] for name in variants}
    for title, scenario in SCENARIOS.items():
        print(f"\n{title}")
        print(f"{'rooms':<16} {'variant':<9} {'in band':>8} {'rms':>6} {'low':>6} {'water':>6} {'duty':>6} {'max':>6} {'ch/d':>5}")
        for group_name, group in GROUPS.items():
            for name, fixed in variants.items():
                outcome = run(group, scenario, fixed)
                totals[name].append(outcome)
                print(
                    f"{group_name:<16} {name:<9} {outcome.within_band_pct:>7.1f}% {outcome.rms:>6.3f} {outcome.low:>6.2f} "
                    f"{outcome.water:>6.1f} {outcome.mean_duty:>5.0f}% {outcome.highest_duty:>5.0f}% {outcome.changes_per_day:>5.1f}"
                )
    print("\nMeans over all runs")
    for name, outcomes in totals.items():
        count = len(outcomes)
        print(
            f"{name:<9} in band {sum(o.within_band_pct for o in outcomes) / count:5.1f}%  rms {sum(o.rms for o in outcomes) / count:.3f} °C  "
            f"lowest {min(o.low for o in outcomes):.2f}  water {sum(o.water for o in outcomes) / count:.1f} °C  "
            f"duty {sum(o.mean_duty for o in outcomes) / count:.0f}%  neediest {sum(o.highest_duty for o in outcomes) / count:.0f}%"
        )


if __name__ == "__main__":
    main()

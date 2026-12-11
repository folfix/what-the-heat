# what-the-heat

Makes water-based underfloor heating work like PWM, to eliminate the delay.

A Home Assistant custom integration that keeps each room at its target temperature with the smallest possible deviation, using loops that stay open for as long as possible at the lowest water temperature that still keeps up. Requires Home Assistant 2026.11 or newer.

- **Per-room control:** a duty cycle applied through ordinary thermostat setpoints.
- **No floor sensors:** floor temperature is never needed.
- **Circuits and the heat pump, optional:** each floor circuit gets the lowest mixing valve setpoint at which its neediest room keeps up, and the heat pump the water the circuits need plus a learned margin. No water warmer than the highest allowed temperature, 38 °C unless set and at most 40 °C, is ever asked for.
- **Fireplace, optional:** a fireplace with a water jacket is recognised as it burns. The heat pump waits while the fire covers the need, and the room it warms learns to close earlier.
- **Learning:** each room's steady demand and, with a PV installation as the sun signal, what the sun does to it at each hour, what the weather and a fire do to it. Losses and recurring gains are planned.

## How it works

A plain thermostat heats until the room is warm and then stops, while the screed keeps releasing heat for hours. This integration instead gives the floor frequent smaller portions of heat, using the thermostat as a remotely controlled valve.

Each room runs on its own, once a minute:

1. **Read:** the room temperature comes from the thermostat and is smoothed over about 10 minutes.
2. **Calculate demand:** a PI controller works out how much heat the room needs from the distance to the target and how long it has lasted.
3. **Convert to duty:** demand becomes the share of time the valve should be open. The hotter the water, the shorter the opening.
4. **Plan cycles:** the duty is split into cycles of 30 minutes, with at least 5 minutes open and 5 minutes closed. An actuator takes 2 to 3 minutes to move, so a shorter pulse would pass little water. On-time too short to run moves to the next cycle. On a circuit, open time counts by the heat it delivers: while the water arriving is cooler than usual, after the circuit starts, while hot water is heated or during a defrost, the valve stays open longer.
5. **Move the valve:** a setpoint of target + 3 °C makes the thermostat open it, and target - 3 °C makes it close. A watchdog checks that the thermostat followed, and repeats the command if not. The thermostat's own dead zone should be at most about 2.5 °C, or these setpoints may not switch it while the room is near its target.

If everything stops, the thermostat keeps its last setpoint and holds the room near it. Outside that band the thermostat acts on its own, so the room stays safe.

### Changing the target on the thermostat

Where the thermostat has presets, such as the comfort and sleep presets of a Meross MTS200, the valve is opened and closed by switching between them, and their temperatures are kept at the target plus and minus 3 °C. Adding a room asks for them, and finds them by itself on a Meross thermostat.

A setpoint set on the thermostat itself, on the wall or in its own app, becomes the room's target exactly: set 20 and the target is 20. A step on the wall takes the thermostat out of its preset, which marks the change. The new setpoint counts once it has not changed for 2 minutes, and nothing is written to the thermostat meanwhile. Without presets the same works through the setpoint: a value the integration did not send counts as set by hand, while a command the thermostat did not take is sent again. In observe mode the target follows the thermostat.

### Switching it all off

The **Control** switch, also on the **What the Heat** page, switches the whole integration off for when anything goes wrong. Off, it hands everything back once: the thermostats get their targets in custom mode, the circuits are switched on and the heat pump goes back to auto. After that nothing is written or watched, so you may change anything by hand. Switched on again, everything takes over where it was, with its own mode and what it learned.

The **Away** switch is for trips. While it is on, every room is kept at 17 °C, or at its own target if that is lower, and nothing is learned. Each room keeps its own target and goes back to it when the switch goes off, so allow a day or so for the floors to warm the house up again. A Home Assistant automation can switch it on a date.

### Modes

A circuit and the heat source have the same three modes, for the mixing valve and the heat pump.

| Mode | What it does | Writes to the thermostat |
|---|---|---|
| **Observe** | Calculates and measures only. Useful as a baseline. | Never, apart from returning the target once when leaving Active |
| **Active** | Controls the thermostat as described above, and keeps it switched on and heating. The default for a new room. | About 100 times a day |
| **Hand back** | Gives the plain target to the thermostat, which then regulates on its own. | Once |

A room's mode is changed with its **Mode** entity, or with the preset of its thermostat entity.

### Shared settings

The first time the integration is added, it asks for the settings shared by all rooms. After that, **Add entry** asks whether to add a room or a circuit. The shared settings rarely change, so they are kept apart from the rooms: change them with **Configure** on the **Shared settings** entry of the integration. Without that entry the rooms use no sensors. None of them is required.

- **Outdoor temperature:** preferably in the shade. It drives the weather correction described below.
- **PV power:** the current power of a PV installation, in W or kW. It is the sun signal described below. Use one read locally, since a cloud service may stop for hours.
- **Heat pump:** its climate entity, with the **Highest water temperature**, 38 °C unless set, 40 °C at most. See the heat source below.
- **Buffer top temperature**, and a **Hot water heating sensor** that is on, or reads `tank`, while the heat pump heats domestic hot water.
- **Fireplace water jacket temperature** and **Fireplace pump**.

### Circuits

A circuit is a mixing valve that sets the water for the floors of some rooms, usually one per floor. Add it with **Add entry**, with its supply temperature sensor, the number or thermostat entity that sets the valve, its lowest and highest setpoint, and its rooms. A room chosen for one circuit leaves any other.

- The rooms on a circuit get its measured supply temperature, so their open time matches the water they really get.
- The setpoint goes up 1 °C when a room has been fully open and below its target for an hour, and down 1 °C when no room has needed 70% opening for 3 hours (a setting of each circuit). So the neediest room stays open most of the time, at the lowest water that keeps up.
- When the water stays more than 1 °C below the setpoint, the source cannot deliver it. The circuit then waits, and the heat source raises its margin.
- Nothing is decided from the valve's opening, only from temperatures. Without a setpoint entity the circuit only measures.
- With a **circuit switch**, the circuit and its pump are switched off as soon as no room on it heats, and on as soon as one does. So no thermostat has to stay at 30 °C to keep a loop open for the pump.
- A circuit shown as one thermostat entity, as the TECH RS gateway shows each mixing valve, can be chosen for both the setpoint and the switch. Its target temperature is the setpoint, within its own lowest and highest, and its heat and off modes switch the circuit.

In simulation, with assumed rooms sharing one circuit, this held the rooms better than any fixed setpoint tried, at a lower mean water temperature than fixed 35 °C. It has not yet been measured in a real house.

### Heat source

With a heat pump set, the integration switches it to heat mode and asks for the highest setpoint of the circuits plus a margin. The margin starts at 3 °C, grows when a circuit falls short and shrinks when none does for 6 hours, never while hot water is being heated. The temperature asked for never exceeds the highest water temperature, which protects the floors.

When every circuit has been switched off for 15 minutes, the heat pump is asked for its lowest temperature, which stops the compressor without switching the heat pump off.

While the fireplace burns and the buffer is already warmer than the circuits need, the heat pump is asked for its lowest temperature, so that the fire does the work. It gets its target back when the buffer cools, and waits an hour before handing over to the fire again.

In hand back mode, when the control switch goes off, when the shared settings are disabled or deleted, and when no circuit has needed anything for 30 minutes, the heat pump goes back to its own mode, its weather curve: `auto` in SmartThings, `heat_cool` in an ESPHome Samsung NASA climate. A restart, or a reload of the shared settings after a change of their options, leaves it in heat mode at its last water temperature, and control resumes within a minute. If Home Assistant fails, the heat pump keeps its last water temperature too.

### Water temperature for rooms on no circuit

One setting, by default 30 °C, on the **What the Heat** page or with the service `what_the_heat.set_water_temperature`. Set it to what the mixing valves of those rooms are set to. It only tells the controller what the temperature is: hot water delivers more heat in the same time, so the same demand needs a shorter opening. Keep it within about 2 °C of the real value.

### What a room learns so far

**Steady demand:** how much of the time the valve must be open to hold the target. The controller works this out while it is in charge. Before that, the integration watches how much the thermostat heats on its own. The value appears after about 6 hours of data near the target, as the **Learned demand** sensor and on the **What the Heat** page.

**The sun:** with a PV sensor set, each room in Active mode learns, for every hour of the day in solar time, how much less heat it needs while the sun shines. Solar time follows the sun rather than the clock, so the profile does not shift when the clocks change. If the room was above its target 2 hours after a sunny hour, that hour asks for less heat the next time the sun shines, and the other way round. After 3 sunny days it starts acting: while the panels see the sun, the valve opens less, in proportion to the PV power compared with the highest seen lately. The panels often see the sun well before the room shows it, so heating that the sun would make unnecessary is left out in advance. It never makes the valve open more. The **Sun correction** sensor shows how much it takes off the valve opening now. In simulated sunny rooms this cut the time above the band by about 30%, at the cost of slightly cooler mornings. It has not yet been measured in a real room.

**The weather:** with an outdoor sensor set, each room adds heat when it is colder outside than usual, and takes some away when it is warmer. The usual temperature is the average over about the last day, which the steady demand already covers, so the correction only follows the swings around it: the night, the afternoon, a front. Each room learns how strongly it feels them from its own deviations, only while the sun does not shine, and a basement room learns that it hardly does. The correction starts after a day of readings, and stops if the sensor is silent for 2 hours. The **Outdoor correction** sensor shows it now. In simulated rooms without sun it cut the typical deviation by about a fifth. It has not yet been measured in a real room.

**A fire:** with a fireplace set, the fire counts as burning while its pump runs, or while the water jacket warms quickly. Each room in Active mode learns from its own deviation during fires how much less heat it needs then, and takes that off while the fire burns. It never opens a valve, and a room the fire does not reach learns nothing. The sun and the weather learn nothing during a fire and for 2 hours after it. The **Fire correction** sensor shows it now.

The **Reset learning** button on a room's device page clears all of these when something unusual has misled the controller. The mode, the target and the daily measurements stay. The room needs time to learn again, so expect a temporary dip while the valve stays closed for longer. In simulated rooms the lowest temperature fell by 0.5 to 1.5 °C in most cases, and the room spent up to about half a day outside ±0.3 °C, or about 2.5 days in the slowest case.

### Not there yet

Prediction from the weather forecast and the rest of per-room learning, such as losses and recurring gains, are designed and simulated, but not implemented. See the [specification](docs/specification.md).

### Where to see it

- **Sidebar:** the **What the Heat** page shows the heat source, then each circuit with its rooms as tiles, from the lowest floor up, where you can change each room's target and see what each room has learned. Rooms on no circuit come last, with the water temperature setting.
- **Dashboards:** each room has a thermostat entity for a regular tile or thermostat card, along with separate sensors.
- **Full report:** the **Download full report** button at the bottom of the **What the Heat** page saves one JSON file with the last 7 days of all rooms: the recorded history of the thermostats, the outdoor and PV sensors, the circuits, the buffer, the fireplace and the heat pump, and the integration's own entities, everything each room has learned, the daily rows with what each room had learned at the end of each day, and the shared settings. Any other entities chosen under **Other entities in the full report** in the Shared settings, such as window sensors or a computer's power, go in too. It holds your entity names and room titles, so keep it private.
- **Diagnostics:** the file you can download on a room's device page contains its settings, what it has learned and one row per day.
- **Logs:** see the [pilot test guide](docs/pilot-test.md).

## Status

Early development. It has PI control and valve cycles, learns each room's steady demand, what the sun, the weather and a fire do to it, and controls circuits and a heat pump. Prediction from the weather forecast is not there yet. It runs on a real thermostat in a first test, and has otherwise been tested against simulated rooms and a stand-in thermostat. Figures in the specification come from simulations with assumed room data and have not been verified in a real house.

- [Pilot test](docs/pilot-test.md): installation and how to run the test.
- [Specification](docs/specification.md): requirements, architecture, parameters, simulation results and the roadmap.

## Development

The control core and its tests need Python 3.13 or newer and no other packages. Run from the repository root:

```bash
python -m unittest discover -s tests -t .
```

```bash
python -m tests.simulation.pilot
```

```bash
python -m tests.simulation.sun
```

```bash
python -m tests.simulation.outdoor
```

```bash
python -m tests.simulation.circuit
```

The integration tests run against a real Home Assistant core and need Python 3.14 and the packages in `requirements_test.txt`:

```bash
python -m pytest
```

Home Assistant does not support Windows. To run these tests there, add small stand-ins for the Unix modules `fcntl` and `resource` to the test environment.

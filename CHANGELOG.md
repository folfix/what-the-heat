# Changelog

Each version is also a GitHub release with the same notes, which Home Assistant shows when it offers the update.

## 0.25.0

- **Longer cycles now make the runs longer too, and learn how much.** The measurements since 3 December show what decides the COP: at the same weather and water, a run of 14 to 45 minutes makes about 25% more heat from the same electricity than one of 5 minutes. Until now only the rests were longer. When the buffer was still warm, the heat pump still stopped after its shortest run. Now each run warms the water by a few kelvin before it stops, and the integration learns how many from the runs themselves: more after a run under 15 minutes, less after one over 35 minutes.
- **A room short of heat no longer brings the short runs back.** The rests used to be given up then, 29 times on the morning of 23 December. Now the heat pump still rests, but only until its water falls to what the circuits need, never below it. The rooms still come first.
- **Hot water no longer ends a rest.** After it the heat pump started once for nothing, for under 5 minutes, although the buffer was warm.
- **The water can now be warmer than the circuits need** while the heat pump runs, by up to 6 K and never above your highest water temperature. The mixing valves keep the floors at their own temperature.
- On the Heat pump tab, the comparison of the COP starts again for longer cycles, because the old rules say nothing about the new ones. A verdict needs 6 hours at one outdoor temperature. The days and the heat pump's own control stay.
- The tab shows how much a run warms the water, and the heat pump's water temperature sensor has it as `learned_swing`.
- In simulation, with a room behind in mild weather, longer cycles now save 18% of the electricity instead of 12%. The real saving is what the tab will measure.

## 0.24.4

- **No more false alarms from a circuit that is switched off.** The TECH i-3 gives no supply temperature for a circuit that is off, so 0.24.3 reported missing readings whenever a circuit stayed off for more than 10 minutes. The supply sensor and the valve opening now count only while the circuit runs. A gateway that drops off the network is still reported at any time, and so is a sensor that gives nothing for 10 minutes while the circuit runs.

## 0.24.3

- **A circuit that loses its devices now raises a problem.** When the mixing valve's sensor, setpoint or switch stays unavailable for 10 minutes, for example because the TECH gateway dropped off the network, the circuit's status shows **No readings**, its **Problem** sensor turns on and names the devices, and Home Assistant shows a notification, which also reaches the phone. Until now the circuit went on showing normal. Shorter drops, such as a restart of the gateway, are not reported. The mixing valve keeps the setpoint it was last given.
- The page shows the reason for a circuit's problem instead of always saying the valve does not take its setpoint.

## 0.24.2

- **A rest of the heat pump goes on when the circuits come back.** When every circuit had been off for a while, the heat pump started as soon as one of them needed heat, although the buffer was still warm. With longer cycles on it now uses the warm water first.
- A rest really survives a restart of Home Assistant now. In the first seconds, before the circuits were there, it was forgotten.
- The Heat pump tab no longer lists longer cycles as not measured at every outdoor temperature.

## 0.24.1

- **COP of the last run**, a new sensor: the heat of the heat pump's last run for each unit of electricity used in it and in the pause after it, with their lengths. It suits a chart better than the momentary COP, which jumps because the heat pump's counters do not change at the same moment. Runs with hot water or a defrost in them are left out.
- A rest and the measurements are now saved whenever Home Assistant stops, not only every few minutes. Until now a restart could end a rest early and lose up to 15 minutes of the measurements.

## 0.24.0

- **Longer heat pump cycles.** A new switch, **Longer heat pump cycles**, off until you turn it on. In mild weather the heat pump makes more heat than the house takes, so it starts about a hundred times a day for under 5 minutes, and its first minutes make little heat. With the switch on:
  - after each run the heat pump is asked for water 5 K cooler than the circuits need, so it rests until the buffer has really cooled, and then starts by itself;
  - as soon as it runs, it is asked for the full temperature again;
  - the rooms come first. A rest does not begin, or ends, when a circuit is short of heat or a room falls behind with its valve open. Rooms set not to raise the water do not count;
  - nothing else changes. Switching it off gives the full temperature back at once, and in frost, when the heat pump runs for hours anyway, it does nothing.
  - In simulation this meant 17 starts a day instead of 114 and about 17% less electricity at 8 °C outside, with the rooms just as steady.
- **A new Heat pump tab** on the page, for the technical side: the switch, what the heat pump does now, its water and its compressor over the last 24 hours, starts and run times, and the COP by day and by run.
- **What it really does to the COP.** The tab compares longer cycles with the heat pump's own control at the same outdoor temperatures, since the COP depends mostly on the weather. The days still in Home Assistant's history are measured at the first start, so the comparison has something to compare with. A verdict needs 6 hours of both kinds at one temperature.
- **New sensors:** Compressor starts today, Average compressor run today and Heating COP today.
- **To set up:** under Settings → Devices & services → What the Heat → Shared settings → Configure, choose the **Heat pump compressor** (its speed is best, since it changes first) and the heat pump's **electricity** and **heat counters**. **Cooling during a rest** is the 5 K. The switch and the tab's contents appear once the compressor is chosen.

## 0.23.0

- **Away mode.** A new **Away** switch on the What the Heat device, for trips and holidays:
  - every room is kept at 17 °C, or at its own target if that is lower;
  - each room remembers its own target and goes back to it when you switch Away off. You can still change the targets meanwhile, and they apply afterwards;
  - nothing is learned, so a cooling house does not spoil what the rooms know about the sun. A room learns again once it is back within 0.5 °C of its target, or after two days at most.
- The page says when Away is on, and has a button to end it.
- Switch it off a day or so before you return, or let an automation do it, because the floors need that long to warm the house up.

## 0.22.1

- **A change of the shared settings no longer switches the heat pump to its weather curve.** Saving them reloads them, and until now that handed the heat pump back to Heat/Cool for about a minute before taking it again. Now it stays in heat mode at its last water temperature, as on a restart, and control resumes within a minute.
- The heat pump still gets its weather curve back in hand back mode, when the control switch goes off, after 30 minutes without any circuit to serve, and when the shared settings are disabled or deleted.

## 0.22.0

- **The highest water temperature can be 40 °C.** It was 38 °C at most. The **Highest water temperature** in the shared settings still decides, and stays 38 °C until you raise it. The heat pump's own limits must allow it too: the gateway's climate and the pump's heating water limit (FSV) on its panel.
- **Restarts no longer hold the heat pump at its temperature.** The margin's hour and the circuits' three hours towards cooler or warmer water used to start again at every restart. On 9 December five restarts within 70 minutes kept the margin at 5 K. They now carry on where they were.
- **The margin starts again from 3 K, once.** The 5 K came from the older rules, which raised the margin while the heat pump stood at its limit and could not tell a sensor reading 5 K low from a real shortfall. From 3 K it learns as usual: down 0.5 K after an hour without a shortfall, up 1 K after half an hour of one.

## 0.21.1

- **Room icons on the page.** Each room shows the icon of its area in Home Assistant, the same one as under Settings > Areas:
  - in the room list at the top, in the text colour;
  - in the sun map, the heat need and the chart's legend, in the room's colour, the same as its line in the chart.
- A room whose area has no icon gets a house in the list and a coloured square elsewhere. The Boiler room tab shows the icons too.

## 0.21.0

- **The What the Heat page in its final layout.** It opens on the new **Rooms** tab:
  - **Room targets first.** Every room, floor by floor from the top, with its temperature and the target to set with − and +. On a computer the list takes the page's full width.
  - **What the sun does.** A map of how much full sun takes off each room's heat need, hour by hour of solar time.
  - **Heat need and weather.** Each room's heat need at today's water, and what each degree colder than usual outside adds.
  - **The last 24 hours.** One chart of every room around its own target, with a legend. Each room has the same colour here as in the list above.
- The **Boiler room** tab stays as it was, with the heat pump, the circuits, every room's technical details and the full report.
- The trial layouts A, B and C are gone. A tab chosen among them before opens as Rooms.
- The page shows room names without a trailing "AUTO". The names in Home Assistant do not change.

## 0.20.1

- The charts on the page scale to their data, from ±1 °C up to ±3 °C around the target (±1.5 to ±4 °C on a room's week). A reading beyond that leaves the chart and is cut off, instead of being drawn as a flat line along its edge.

## 0.20.0

- **Three layouts of the What the Heat page to compare.** The page has tabs now, and the one you choose is kept in the browser:
  - **A · Thermostats**: a card per room, floor by floor, with the temperature, the target to set, its last 24 hours against the target band, and its time in band today. Below the cards, one table of what each room learned: its heat need, what full sun takes off, what each degree colder adds, and how much data that comes from.
  - **B · Floors**: each floor with its targets and a chart of its rooms around their own targets over the last day. Below, a map of what the sun does to each room hour by hour, and the rooms' heat need with their weather sensitivity.
  - **C · Rooms**: a short list to set the targets, and one room in detail: what it learned in words, today's figures, its last 7 days, its sun curve and its heat need over the last 30 days.
  - **Boiler room**: the page as it was, with the heat pump, the circuits and every room's technical details.
- None of the layouts shows whether a valve is open. What the sun and the weather do is shown as a share of each room's heat need, so it does not change with the water temperature.
- The sun sensor of each room now carries the learned hourly sun profile as an attribute.

## 0.19.0

- **A circuit's lowering threshold is a setting.** It is called **Lower the water below this opening**, under Configure on the circuit, 50-90%, 70% by default. The circuit lowers its water by 1 °C after the neediest room has wanted less opening than this for 3 hours.
  - The neediest room usually ends up open more than the threshold: 82% on average in the circuit simulation at 70%.
  - In the same simulation, 85-90% cooled the water by only 0.3-0.4 °C, about 1% of COP. The rooms were a little less often within their band, and the setpoint changed twice as often. So the default stays, and the setting lets a higher value be tried on one circuit in the house.
- Everything from 0.17.0 and 0.18.0 comes with this version as well, if those were not installed: rooms that do not raise their circuit's water, the heat pump's water in tenths of a degree, a margin that settles lower, the defrost sensor and learned sensor corrections.

## 0.18.0

- **Learned sensor corrections.** The TECH i-3 can calibrate only its outdoor sensor. Its circuit sensors are strapped on the pipes and its buffer sensors sit loose in their wells, so they read 2-5 K low. What the Heat now corrects them itself and keeps learning the correction:
  - A circuit has a new **Supply sensor correction** to start from, and a **Mixing valve opening** sensor. While the valve has stood fully open for 10 minutes and the heat pump has run steadily at its target, without hot water, a defrost or a fire, the water reaching the valve is the heat pump's own. The difference between the two is the sensor's error, and the correction learns it. On the logs of 3-9 December this gave +5.0 and +5.1 K for two circuits. A circuit whose valve never opens fully keeps its start value.
  - The shared settings have a **Buffer top sensor correction** to start from, learned the same way. They also have a **Fireplace sensor correction**, which stays as set.
  - Changing a start value starts the learning over from it, for example after a sensor has been moved.
  - The valve's opening is used only for this. The control still decides from temperatures alone.
- **What the correction changes.** The rooms, the heat pump and the circuit's limits work with the real water. The mixing valve keeps regulating by its own sensor, so the setpoint sent to it is lower by the correction, and 38 °C of real water stays the highest, also while the fire heats the buffer.
  - The correction in force follows the learned one at 0.25 K an hour, so that the rooms, which scale their open time by the water, can follow.
  - The TECH entities keep showing what the controller's panel shows. The circuit's **Water temperature** shows the corrected water, with the sensor's own reading as `measured`. The circuit's requested setpoint shows the learned correction.
- This version also brings everything from 0.17.0: rooms that do not raise their circuit's water, the heat pump's water in tenths of a degree, a margin that settles lower, and the defrost sensor.
- **After updating:**
  - give each circuit its start correction and its valve opening sensor with Configure, and the buffer top its start correction in the shared settings;
  - switch **Raises the circuit's water** off for the bathrooms and toilets;
  - choose the defrost sensor.

## 0.17.0

- **Rooms that do not raise the water.** A room has a new setting, **Raises the circuit's water**, under Configure. Switched off, the room still gets all the opening it asks for. But its shortfall no longer makes its circuit's water warmer, and no longer keeps that water from coming down.
  - It is meant for bathrooms and toilets. From 4 to 9 December one bathroom stood fully open for whole nights and kept its floor, and with it the heat pump, at the highest water.
  - If no room on a circuit may raise the water, all of them do.
- **The heat pump's water in tenths of a degree.** The heat source asks for the warmest circuit plus the margin, rounded up to 0.1 °C instead of a whole degree.
  - A heat pump whose climate keeps only whole degrees counts as following when it shows the nearest one, so it is not asked again and again.
- **A margin that settles lower.** The margin still grows by 1 K after a circuit has been short for 30 minutes, and it still never goes below 1 K.
  - It now shrinks by 0.5 K every hour without a shortfall, instead of 1 K every 6 hours.
  - A shortfall counts only while the heat pump's own water is within 1 K of what it was asked for. When the heat pump itself is behind, a larger margin would not help.
- **Hot water and defrosts teach nothing.** The shared settings have a new **Heat pump defrost sensor**.
  - While the heat pump heats hot water or defrosts, and for 30 minutes after, neither the margin nor the circuits' setpoints learn from circuits falling short.
- **More shown.** The heat pump water sensor shows the water leaving the heat pump, any defrost, and whether the buffer is still recovering. The sidebar page and the full report show them too.
- **After updating:** switch **Raises the circuit's water** off with Configure on each bathroom and toilet, and choose the defrost sensor in the shared settings.

## 0.16.1

- The heat source also hands the heat pump back to its weather curve when its climate entity calls that mode `heat_cool` instead of `auto`. The ESPHome Samsung NASA climate does that for Samsung's Auto mode. Before, such a heat pump was left in heat mode at its last water temperature. A heat pump that offers neither mode is still left as it is.

## 0.16.0

- **A circuit can be one thermostat entity.** Choose a thermostat (`climate`) entity as a circuit's **Mixing valve setpoint**, its **Circuit switch**, or both. Its target temperature is the valve's setpoint, kept within the thermostat's own lowest and highest temperature, and its heat and off modes switch the circuit. The TECH i-3 gateway now shows each mixing valve this way, so the separate setpoint number and circuit switch are no longer needed. Change them with **Configure** on each circuit.
- The form refuses a thermostat without a target temperature for the setpoint, and one that cannot switch between heat and off for the switch.
- The full report holds such a thermostat's target, reading and action.
- Room thermostats are still controlled through setpoints only; their off mode is never used.

## 0.15.4

- A command that a device's integration fails with an error of its own no longer stops a circuit, a room or the heat source. Before, only Home Assistant's own errors were caught. When the TECH cloud could not reach the controller, switching a circuit on or off failed the circuit's whole step, so its entities became unavailable for a minute. Every failed command is now logged as a warning with the error's name, and is sent again on a later step, as before.

## 0.15.3

- With presets, a thermostat in custom mode always holds what someone set, and its setpoint becomes the room's target once it has not changed for 2 minutes. The integration no longer first waits to see its own command taken. This also takes over a setpoint set while What the Heat was switched off or Home Assistant was stopped.

## 0.15.2

- A setpoint set on the thermostat soon after the valve opened or closed is now taken as the room's target. Before, it could be taken for a command the thermostat had not received and overwritten, because the integration waited 2 minutes, two of its steps, before trusting that the thermostat had taken its own command. It now waits 30 seconds.

## 0.15.1

- The full report also holds the thermostats' presets and preset temperatures, each room's target and requested valve, how much of the planned heat each open minute delivered, whether each circuit wanted to run, and the control switch.
- The **Duty** sensor shows that share of the planned heat as its `credit` attribute, and a circuit's **Status** whether it wants to run.

## 0.15.0

- **Open time counts by the heat it delivers.** A room on a circuit weighs each open minute by the water arriving now: cooler water after the circuit starts, while hot water is heated or during a defrost keeps its valve open longer, and warmer water closes it sooner, never before 5 minutes. What does not fit in the 30 minute cycle moves to the next one, so the learning no longer has to make up for it.
- A thermostat that drops out for a moment no longer starts a switched-off circuit. It still keeps a running one on.

## 0.14.2

- The **What the Heat** page lists the circuits from the lowest floor up, by the floors of their rooms, so basement, ground floor, first floor. Before, they were in alphabetical order.

## 0.14.1

- After the heat pump is switched to heat mode, its water temperature is set within about 10 seconds instead of a minute. Until then it keeps its own last heat mode temperature, which may be higher than the highest allowed one.

## 0.14.0

- **Presets open and close the valve.** On a thermostat with presets, such as the Meross MTS200, the valve opens with the comfort preset and closes with the sleep preset, whose temperatures are kept at the target plus and minus 3 °C. Adding a room asks for them and finds them by itself on a Meross thermostat; for a room added before, set them with **Configure**.
- **A setpoint set on the thermostat becomes the target exactly.** Set 20 on the wall and the target is 20. A step on the wall takes the thermostat out of its preset, which marks the change. It counts once it has not changed for 2 minutes, and nothing is written to the thermostat meanwhile. This replaces the shift by the same amount from 0.13.0.
- **Circuit switch.** A circuit can have a switch, which turns it and its pump off as soon as no room on it heats, and on as soon as one does. No thermostat needs to stay at 30 °C any more to protect the pump.
- When every circuit is switched off for 15 minutes, the heat pump is asked for its lowest temperature instead of being switched off.
- **Control switch.** One switch, also on the **What the Heat** page, switches the whole integration off: the thermostats get their targets in custom mode, the circuits are switched on and the heat pump goes back to auto, once. After that nothing is controlled or watched until it is switched on again.
- The device of the Shared settings is now called **What the Heat**, and holds the control switch, the heat source and the fire.

## 0.13.0

- **Changing the target on the thermostat.** A setpoint changed on the wall, or in the thermostat's own app, moves the room's target by the same amount. The wall shows the open or closed setpoint, 3 °C above or below the target, so one step down there means half a degree cooler, and the display keeps what was set until the valve next opens or closes. Before, the integration overwrote such a change.
  - In hand back mode the target becomes the new setpoint, and in observe mode it follows the thermostat.
  - The log shows each such change.

## 0.12.0

- **Circuits.** **Add entry** now asks whether to add a room or a circuit. A circuit is a mixing valve with its supply temperature sensor, the number entity that sets it, its lowest and highest setpoint, and the rooms on it. A room chosen for one circuit leaves any other.
  - The rooms on a circuit use its measured supply temperature instead of the setting on the page.
  - The circuit looks for the lowest setpoint at which its neediest room keeps up: 1 °C up after a room has been fully open and below its target for an hour, 1 °C down after no room has needed 70% opening for 3 hours. It never decides from the valve's opening.
  - Each circuit has a **Mode**, like a room. In observe mode it only calculates, and in hand back mode the valve keeps its own setpoint.
- **Heat pump.** New in the Shared settings: the heat pump, the **Highest water temperature** (38 °C at most), the buffer top, and a sensor that shows when the heat pump heats hot water.
  - The heat pump is switched to heat mode and asked for the warmest circuit setpoint plus a margin. The margin starts at 3 °C and learns from circuits that fall short.
  - It goes back to auto mode, its own weather curve, when the integration stops (on every restart too), in hand back mode, or when no circuit needs anything.
  - A new **Heat source** device shows the water asked for, its status and its mode.
- **Fireplace.** New in the Shared settings: the water jacket temperature and the fireplace pump.
  - A **Fire** sensor shows when it burns.
  - While it burns and the buffer is already warm enough, the heat pump is asked for its lowest temperature, so that the fire does the work.
  - Each room learns how much less heat it needs during a fire. The new **Fire correction** sensor shows it.
  - The sun and the weather learn nothing during a fire and for 2 hours after it.
- The **What the Heat** page shows the heat source at the top, then each circuit with its rooms. Rooms on no circuit come last, with the water temperature setting.
- The full report also holds the circuits, the heat source, the buffer, the fireplace and the heat pump.

## 0.11.1

- **Valve requested** is no longer listed under Security on Home Assistant's area pages, next to doors and windows. It still shows Open and Closed.

## 0.11.0

- A room follows its thermostat when the thermostat's entity ID is renamed in Home Assistant. Before, the room lost its thermostat, and the only way back was to delete the room and add it again. The room keeps everything it has learned.
- The Shared settings follow renamed outdoor, PV and report sensors in the same way.
- A renamed PV sensor keeps the full sun learned so far, also when it was renamed before this version.

## 0.10.0

- The full report shows how learning developed: every daily row keeps what the room had learned at the end of the day, such as the integral, the demand, the sunny days, the solar profile and the outdoor weight.
- New in the Shared settings: **Other entities in the full report**, for window sensors, a second thermometer, a computer's power or anything else that explains what a room does. They are not used for control.
- The report keeps the share of full sun and the difference from the usual outdoor temperature behind the corrections, and lists the columns of each entity's rows.

## 0.9.0

- **Download full report** at the bottom of the What the Heat page saves one file with the last 7 days of all rooms: the recorded history of the thermostats, the outdoor and PV sensors and the rooms' own entities, everything learned, the daily rows and the shared settings.

## 0.8.0

- The solar profile uses solar time, so it no longer shifts when the clocks change, and its correction moves smoothly between hours.
- Each room learns an outdoor correction: more heat when it is colder outside than usual, less when warmer. It learns only while the sun does not shine, starts after a day of readings and stops if the sensor is silent for 2 hours. New sensor: **Outdoor correction**.

## 0.7.1

- The water temperature is set on the What the Heat page again, since it may change over time.
- The shared settings entry is called **⚙ Shared settings**, so that it is listed above the rooms. An existing entry keeps its name until renamed.

## 0.7.0

- The outdoor and PV sensors are set in a **Shared settings** entry with Configure. The first setup asks for them.
- A new room starts in active mode.
- The What the Heat page no longer has mode or Reset learning buttons. Use each room's Mode entity and the Reset learning button on its device page.

## 0.6.0

- Each room learns, hour by hour, how much heat the sun makes unnecessary, using the power of a PV installation as the sun signal. After 3 sunny days the valve opens less while the panels see the sun. New sensor: **Sun correction**.
- The outdoor sensor is shared by all rooms. One set on a room by an older version is ignored.
- Daily rows include the day's PV energy and the mean sun correction.

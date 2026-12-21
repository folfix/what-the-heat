# what-the-heat

A Home Assistant custom integration for water-based underfloor heating. Requirements, architecture and the roadmap are in [docs/specification.md](docs/specification.md). Read it before changing the design, and keep it up to date when decisions change.

## Rules

- **English only in the repository:** code, comments, identifiers, documentation, commit messages, issues. Conversation with the owner may be in Polish. Local Polish notes must not be committed.
- **Work goes straight to `main`.** No feature branches or pull requests unless asked.
- **Public repository:** do not commit personal data or device identifiers such as MAC addresses, Zigbee addresses, tokens or local URLs.
- **Every new version gets release notes:** bump the version in `const.py` and `manifest.json`, add a section at the top of `CHANGELOG.md` written for the owner, push, then create a GitHub release with the same notes: `gh release create vX.Y.Z --title X.Y.Z --notes-file <the section>`. Home Assistant shows these notes when HACS offers the update.

## Commands

- Core and simulation tests: `python -m unittest discover -s tests -t .`
- Pilot room comparison: `python -m tests.simulation.pilot`
- Sun handling comparison: `python -m tests.simulation.sun`
- Circuit comparison: `python -m tests.simulation.circuit`
- Longer heat pump cycles comparison: `python -m tests.simulation.heat_pump`
- Outdoor correction comparison: `python -m tests.simulation.outdoor`
- Sidebar page with made-up rooms: run `python -m http.server 8765` in the repository root and open `/tests_ha/panel_preview.html`.
- Integration tests on a real Home Assistant core: `python -m pytest` in an environment with `requirements_test.txt`. On Windows that environment also needs stand-ins for the Unix modules `fcntl` and `resource`.

## Design constraints

- There are no floor sensors and there will be none. Floor temperature must never be a required input.
- Each floor circuit sets its mixing valve from the demand of its rooms, and the heat source asks the heat pump for the water the circuits need. The heat pump runs in heat mode while controlled and goes back to its own auto mode when it is handed back, when the control switch goes off, and when the shared settings are disabled or deleted. A reload of the shared settings or a restart leaves it in heat mode (owner decision, 2026-12-09). No water temperature above the highest allowed one, 40 °C at most (38 °C until 2026-12-09), is ever written. Rooms on no circuit use the global water temperature set on the sidebar page.
- `custom_components/what_the_heat/__init__.py` must stay free of top-level Home Assistant imports, since importing the core runs it.
- The control core has no Home Assistant imports and no third-party dependencies, so that it runs in the simulator and in unit tests. Decisions belong in the core, and the Home Assistant layer stays thin.
- A new room or circuit starts in active mode, and so does the heat source. Observe mode never writes to a device.
- The shared sensors, the heat pump, the buffer, the fireplace and the highest water temperature live in the Shared settings entry and change only through Configure. Each circuit is its own entry and lists its rooms. The global water temperature may change over time, so it is set on the sidebar page.
- Room thermostats are controlled through setpoints only. Do not rely on `hvac_mode: off` for them. A circuit's own thermostat entity, chosen as its switch, is the one exception.
- Longer heat pump cycles have a switch of their own and change only the heat pump's target. They always yield to the rooms (owner decision, 2026-12-21).
- Nothing critical may depend on a cloud service: AccuWeather, the eModul cloud of the mixing valves or SmartThings for the heat pump. Every value written must be safe to stay if the service stops, and without readings the integration falls back to what it knows locally.
- Simulation results compare options. Do not present them as predictions for the real house.

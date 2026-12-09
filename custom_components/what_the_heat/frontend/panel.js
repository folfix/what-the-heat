// Sidebar overview of the heat source, the circuits and their rooms. Plain JavaScript with no build step.
// It uses only what Home Assistant passes to a panel: entity states, the entity and device
// registries, and service calls.

(() => {
  const PLATFORM = "what_the_heat";
  const ELEMENT = "what-the-heat-panel";
  const VERSION = document.currentScript ? new URL(document.currentScript.src).searchParams.get("v") : null;
  // Rooms run in active mode. The other modes are set with a room's Mode entity.
  const MODE_NOTES = {
    observe: "Observe mode: calculating only. Nothing is written to the thermostat.",
    handback: "Hand back mode: the thermostat is regulating on its own.",
  };
  const REASONS = {
    thermostat_not_following: "The thermostat is not following commands.",
    thermostat_cannot_heat: "The thermostat cannot heat. Check its summer mode.",
    readings_missing: "Room temperature readings are missing.",
  };
  const CIRCUIT_MODE_NOTES = {
    observe: "Observe mode: calculating only. Nothing is written to the mixing valve.",
    handback: "Hand back mode: the mixing valve keeps its own setpoint.",
  };
  const CIRCUIT_STATUS = {
    normal: ["", "Normal"],
    below_setpoint: ["warn", "Water below setpoint"],
    no_readings: ["warn", "No readings"],
    switched_off: ["", "Switched off, no room heating"],
  };
  const SOURCE_MODE_NOTES = {
    observe: "Observe mode: calculating only. Nothing is written to the heat pump.",
    handback: "Hand back mode: the heat pump runs on its own curve.",
  };
  const SOURCE_STATUS = {
    normal: ["heating", "Following the circuits"],
    fire: ["fire", "Fire covers the need"],
    at_limit: ["warn", "At the highest water temperature"],
    idle: ["", "All circuits off, waiting at its lowest"],
    handed_back: ["", "On its own curve"],
  };
  const WATER_MIN = 20;
  const WATER_MAX = 38;
  const UNUSABLE = new Set(["unavailable", "unknown", undefined]);

  const STYLE = `
    :host {
      display: block;
      min-height: 100%;
      background: var(--primary-background-color, #f5f5f5);
      color: var(--primary-text-color, #1c1c1c);
      font-family: var(--paper-font-body1_-_font-family, Roboto, system-ui, sans-serif);
      -webkit-font-smoothing: antialiased;
    }
    * { box-sizing: border-box; }
    header {
      display: flex;
      align-items: center;
      gap: 8px;
      min-height: 56px;
      padding: 0 16px;
      background: var(--app-header-background-color, var(--primary-color, #03a9f4));
      color: var(--app-header-text-color, #fff);
    }
    h1 { margin: 0; font-size: 20px; font-weight: 400; }
    .version { margin-left: auto; font-size: 12px; opacity: 0.7; }
    main { max-width: 1280px; margin: 0 auto; padding: 16px; }
    .card {
      background: var(--card-background-color, #fff);
      border: 1px solid var(--divider-color, #e0e0e0);
      border-radius: var(--ha-card-border-radius, 12px);
    }
    .summary { display: flex; flex-wrap: wrap; gap: 8px 32px; padding: 12px 16px; margin-bottom: 16px; }
    .summary b { display: block; font-size: 22px; font-weight: 500; font-variant-numeric: tabular-nums; }
    .summary span { font-size: 12px; color: var(--secondary-text-color, #666); }
    .summary .alert b { color: var(--error-color, #db4437); }
    .summary .water { display: flex; align-items: center; gap: 4px; margin-left: auto; }
    .summary .water .water-value { min-width: 96px; text-align: center; }
    .summary .water b { font-size: 18px; }
    @media (max-width: 520px) { .summary .water { margin-left: 0; width: 100%; justify-content: space-between; } }
    .rooms { display: grid; gap: 16px; grid-template-columns: repeat(auto-fill, minmax(min(320px, 100%), 1fr)); }
    .room { display: flex; flex-direction: column; gap: 12px; padding: 16px; min-width: 0; }
    .room.problem { border-color: var(--error-color, #db4437); }
    .top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
    h2 { margin: 0; font-size: 16px; font-weight: 500; overflow-wrap: anywhere; }
    .area { font-size: 12px; color: var(--secondary-text-color, #666); }
    .chip {
      flex: none;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 2px 10px;
      border-radius: 999px;
      font-size: 12px;
      white-space: nowrap;
      background: var(--secondary-background-color, #eee);
      color: var(--secondary-text-color, #666);
    }
    .chip::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: currentColor; }
    .chip.heating { color: var(--state-climate-heat-color, #d9650a); }
    .chip.fire { color: var(--error-color, #db4437); }
    .chip.warn { color: var(--warning-color, #b35a00); }
    .source { display: flex; flex-direction: column; gap: 12px; padding: 16px; margin-bottom: 16px; }
    .source.problem { border-color: var(--error-color, #db4437); }
    .figures { display: flex; flex-wrap: wrap; gap: 8px 32px; }
    .figures b { display: block; font-size: 20px; font-weight: 500; font-variant-numeric: tabular-nums; }
    .figures span { display: block; font-size: 12px; color: var(--secondary-text-color, #666); }
    .circuit { margin-bottom: 24px; }
    .circuit-head { display: flex; flex-direction: column; gap: 12px; padding: 16px; margin-bottom: 12px; border-left: 4px solid var(--primary-color, #03a9f4); }
    .circuit-head.problem { border-color: var(--error-color, #db4437); }
    .control { display: flex; align-items: center; gap: 8px; }
    .control button { min-height: 40px; padding: 4px 16px; font-size: 14px; }
    .off-banner { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; padding: 12px 16px; margin-bottom: 16px; border-color: var(--error-color, #db4437); }
    .off-banner b { color: var(--error-color, #db4437); }
    .off-banner button { min-height: 40px; padding: 4px 16px; font-size: 14px; }
    .group-title { margin: 0 0 12px; font-size: 14px; font-weight: 500; color: var(--secondary-text-color, #666); }
    .temps { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
    .current { font-size: 40px; font-weight: 300; line-height: 1; font-variant-numeric: tabular-nums; }
    .current small { font-size: 16px; color: var(--secondary-text-color, #666); }
    .target { display: flex; align-items: center; gap: 4px; }
    .target-value { min-width: 64px; text-align: center; font-variant-numeric: tabular-nums; }
    .target-value span { display: block; font-size: 11px; color: var(--secondary-text-color, #666); }
    button {
      font: inherit;
      color: inherit;
      cursor: pointer;
      background: none;
      border: 1px solid var(--divider-color, #e0e0e0);
      border-radius: 8px;
    }
    button:hover { background: var(--secondary-background-color, #eee); }
    button:focus-visible { outline: 2px solid var(--primary-color, #03a9f4); outline-offset: 1px; }
    .step { width: 40px; height: 40px; font-size: 20px; line-height: 1; }
    .duty-label { display: flex; justify-content: space-between; gap: 8px; font-size: 13px; margin-bottom: 4px; }
    .duty-label span:last-child { color: var(--secondary-text-color, #666); text-align: right; }
    .bar { height: 8px; border-radius: 4px; overflow: hidden; background: var(--secondary-background-color, #eee); }
    .bar div { height: 100%; background: var(--state-climate-heat-color, #d9650a); }
    .bar.quiet div { background: var(--secondary-text-color, #888); }
    .today { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
    .today b { display: block; font-size: 15px; font-weight: 500; font-variant-numeric: tabular-nums; }
    .today span { display: block; font-size: 11px; color: var(--secondary-text-color, #666); }
    .learned { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
    .learned b { display: block; font-size: 15px; font-weight: 500; font-variant-numeric: tabular-nums; }
    .learned span { display: block; font-size: 11px; color: var(--secondary-text-color, #666); }
    .note { margin: 0; font-size: 12px; color: var(--secondary-text-color, #666); }
    .problems { margin: 0; padding: 8px 12px; font-size: 13px; border-radius: 8px; color: var(--error-color, #db4437); border: 1px solid currentColor; }
    .foot { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 12px; font-size: 12px; color: var(--secondary-text-color, #666); }
    a { color: var(--primary-color, #03a9f4); }
    .empty { padding: 32px 16px; text-align: center; color: var(--secondary-text-color, #666); }
    .report { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; padding: 12px 16px; margin-top: 16px; }
    .report span { font-size: 12px; color: var(--secondary-text-color, #666); }
    .report button { min-height: 40px; padding: 4px 16px; font-size: 14px; }
    button:disabled { opacity: 0.6; cursor: default; }
    @media (max-width: 360px) { .current { font-size: 32px; } }
  `;

  const escapeHtml = (value) =>
    String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  class WhatTheHeatPanel extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this._signature = null;
      this.shadowRoot.addEventListener("click", (event) => this._onClick(event));
    }

    set hass(hass) {
      this._hass = hass;
      this._update();
    }

    get hass() {
      return this._hass;
    }

    set narrow(narrow) {
      this._narrow = narrow;
      this._signature = null;
      this._update();
    }

    set panel(_panel) {}

    set route(_route) {}

    _rooms() {
      return this._devices().filter((device) => device.entities.zone);
    }

    // The devices of this integration: rooms, circuits and the heat source.
    _devices() {
      const rooms = new Map();
      for (const entity of Object.values(this._hass.entities || {})) {
        if (entity.platform !== PLATFORM || !entity.device_id || !entity.translation_key) continue;
        if (!rooms.has(entity.device_id)) rooms.set(entity.device_id, {});
        rooms.get(entity.device_id)[entity.translation_key] = entity.entity_id;
      }
      return [...rooms.entries()]
        .map(([id, entities]) => {
          const device = (this._hass.devices || {})[id] || {};
          const area = (this._hass.areas || {})[device.area_id];
          const floor = area && area.floor_id ? (this._hass.floors || {})[area.floor_id] : undefined;
          const level = floor && floor.level != null ? floor.level : null;
          return { id, entities, name: device.name_by_user || device.name || id, area: area ? area.name : "", level };
        })
        .sort((a, b) => a.name.localeCompare(b.name));
    }

    _state(room, key) {
      const entityId = room.entities[key];
      return entityId ? this._hass.states[entityId] : undefined;
    }

    _number(room, key, digits = 0) {
      if (!room) return null;
      const state = this._state(room, key);
      if (!state || UNUSABLE.has(state.state)) return null;
      const value = Number(state.state);
      if (!Number.isFinite(value)) return null;
      return this._format(value, digits);
    }

    _format(value, digits) {
      const language = this._hass.locale ? this._hass.locale.language : undefined;
      return value.toLocaleString(language, { minimumFractionDigits: digits, maximumFractionDigits: digits });
    }

    _update() {
      if (!this._hass) return;
      const devices = this._devices();
      const signature = JSON.stringify(
        devices.map((device) => [device.name, device.area, Object.values(device.entities).map((id) => (this._hass.states[id] || {}).last_updated)]),
      );
      if (signature === this._signature) return;
      this._signature = signature;
      this._render(devices);
    }

    _render(devices) {
      const menu = customElements.get("ha-menu-button") ? "<ha-menu-button></ha-menu-button>" : "";
      const rooms = devices.filter((device) => device.entities.zone);
      const circuits = devices.filter((device) => device.entities.circuit_mode);
      const shared = devices.find((device) => device.entities.control);
      const source = devices.find((device) => device.entities.heat_source_mode || device.entities.fire);
      const body = rooms.length || circuits.length
        ? this._offBanner(shared) + this._summary(rooms, circuits, shared) + (source ? this._source(source) : "") + this._groups(rooms, circuits) + this._report()
        : this._empty();
      this.shadowRoot.innerHTML = `
        <style>${STYLE}</style>
        <header>${menu}<h1>What the Heat</h1>${VERSION ? `<span class="version">${escapeHtml(VERSION)}</span>` : ""}</header>
        <main>${body}</main>
      `;
      const button = this.shadowRoot.querySelector("ha-menu-button");
      if (button) {
        button.hass = this._hass;
        button.narrow = this._narrow;
      }
    }

    _report() {
      const note = this._reportNote || "The last 7 days in one file: thermostats with their presets, circuits, the heat source, outdoor and PV history, and everything learned.";
      const label = this._reportBusy ? "Preparing…" : "Download full report";
      return `<div class="card report"><span role="status">${escapeHtml(note)}</span><button data-action="report" ${this._reportBusy ? "disabled" : ""}>${label}</button></div>`;
    }

    async _downloadReport() {
      if (this._reportBusy) return;
      this._reportBusy = true;
      this._reportNote = null;
      this._refresh();
      try {
        const response = await this._hass.fetchWithAuth(`/api/${PLATFORM}/report?days=7`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const named = (response.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/);
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = named ? named[1] : "what-the-heat-report.json";
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
        const size = blob.size >= 1e6 ? `${this._format(blob.size / 1e6, 1)} MB` : `${this._format(Math.max(1, blob.size / 1e3), 0)} kB`;
        this._reportNote = `Saved ${link.download}, ${size}.`;
      } catch (error) {
        this._reportNote = `The report could not be made: ${error.message}.`;
      }
      this._reportBusy = false;
      this._refresh();
    }

    // Renders again even though no entity has changed.
    _refresh() {
      this._signature = null;
      this._update();
    }

    _empty() {
      return `<div class="card empty">No rooms yet. Add one under Settings → Devices &amp; services → Add integration → What the Heat.</div>`;
    }

    // The rooms whose devices are listed by a circuit.
    _placed(circuits) {
      return new Set(circuits.flatMap((circuit) => ((this._state(circuit, "circuit_setpoint") || { attributes: {} }).attributes.room_devices || [])));
    }

    // Each circuit with its rooms, then the rooms on no circuit.
    // Circuits go from the lowest floor up, by the floors of their rooms, as in the boiler room.
    // Those whose rooms have no floor level come last, by name.
    _byFloor(rooms, circuits) {
      const lowest = (circuit) => {
        const ids = this._placed([circuit]);
        const levels = rooms.filter((room) => ids.has(room.id) && room.level !== null).map((room) => room.level);
        return levels.length ? Math.min(...levels) : Infinity;
      };
      return circuits
        .map((circuit) => ({ circuit, level: lowest(circuit) }))
        .sort((a, b) => (a.level === b.level ? a.circuit.name.localeCompare(b.circuit.name) : a.level - b.level))
        .map((item) => item.circuit);
    }

    _groups(rooms, circuits) {
      const placed = new Set();
      const sections = this._byFloor(rooms, circuits).map((circuit) => {
        const ids = this._placed([circuit]);
        const members = rooms.filter((room) => ids.has(room.id));
        members.forEach((room) => placed.add(room.id));
        const grid = members.length ? `<div class="rooms">${members.map((room) => this._room(room)).join("")}</div>` : "";
        return `<section class="circuit" aria-label="${escapeHtml(circuit.name)}">${this._circuit(circuit, members)}${grid}</section>`;
      });
      const others = rooms.filter((room) => !placed.has(room.id));
      if (others.length) {
        const title = circuits.length ? `<h2 class="group-title">Rooms on no circuit</h2>` : "";
        sections.push(`<section class="circuit">${title}<div class="rooms">${others.map((room) => this._room(room)).join("")}</div></section>`);
      }
      return sections.join("");
    }

    _figure(value, label) {
      return `<div><b>${value}</b><span>${label}</span></div>`;
    }

    _circuit(circuit, members) {
      const mode = (this._state(circuit, "circuit_mode") || {}).state || "active";
      const status = (this._state(circuit, "circuit_status") || {}).state;
      const chip = CIRCUIT_STATUS[status] || ["", "–"];
      const setpoint = this._state(circuit, "circuit_setpoint");
      const attributes = setpoint ? setpoint.attributes : {};
      const problem = (this._state(circuit, "circuit_problem") || {}).state === "on";
      const asked = this._number(circuit, "circuit_setpoint");
      const water = this._number(circuit, "circuit_water", 1);
      const valve = attributes.valve_setpoint;
      const neediest = attributes.neediest_room;
      const correction = attributes.sensor_correction || 0;
      const askedLabel = mode === "active" ? "Asked of the valve" : mode === "observe" ? "Would ask of the valve" : "Set on the valve";
      const valveDiffers = mode === "active" && valve != null && setpoint && valve !== Number(setpoint.state);
      const name = escapeHtml(circuit.name);
      return `
        <div class="card circuit-head ${problem ? "problem" : ""}">
          <div class="top">
            <div><h2>${name}</h2><div class="area">${members.length} ${members.length === 1 ? "room" : "rooms"}</div></div>
            <span class="chip ${chip[0]}">${chip[1]}</span>
          </div>
          <div class="figures">
            ${this._figure(asked === null ? "–" : `${asked} °C`, correction && attributes.water_aimed_at != null ? `${askedLabel}, by its sensor; water ${this._format(attributes.water_aimed_at, 1)} °C` : askedLabel)}
            ${valveDiffers ? this._figure(`${this._format(valve, 0)} °C`, "Valve now") : ""}
            ${this._figure(water === null ? "–" : `${water} °C`, correction ? `Water into the floors, sensor ${correction > 0 ? "+" : ""}${this._format(correction, 1)} K` : "Water into the floors")}
            ${this._figure(neediest ? `${this._format(attributes.highest_duty, 0)}%` : "–", neediest ? `Valve opening, ${escapeHtml(neediest)}` : "Neediest room")}
          </div>
          ${problem ? `<p class="problems" role="alert">The mixing valve is not taking the setpoint.</p>` : ""}
          ${CIRCUIT_MODE_NOTES[mode] ? `<p class="note">${CIRCUIT_MODE_NOTES[mode]}</p>` : ""}
          <div class="foot"><span>Writes ${this._number(circuit, "circuit_writes") ?? "–"}</span><a href="/config/devices/device/${encodeURIComponent(circuit.id)}">Details</a></div>
        </div>`;
    }

    _source(source) {
      const fire = this._state(source, "fire");
      const target = this._state(source, "heat_pump_target");
      const items = [];
      let chip = "";
      let note = "";
      if (target) {
        const mode = (this._state(source, "heat_source_mode") || {}).state || "active";
        const status = (this._state(source, "heat_source_status") || {}).state;
        const look = SOURCE_STATUS[status] || ["", "–"];
        chip = `<span class="chip ${look[0]}">${look[1]}</span>`;
        const attributes = target.attributes;
        const asked = this._number(source, "heat_pump_target", 1);
        items.push(this._figure(asked === null ? "–" : `${asked} °C`, mode === "observe" ? "Would ask of the heat pump" : "Asked of the heat pump"));
        if (attributes.buffer_top != null) items.push(this._figure(`${this._format(attributes.buffer_top, 1)} °C`, "Buffer top"));
        if (attributes.need != null) items.push(this._figure(`${this._format(attributes.need, 0)} °C`, "Warmest circuit"));
        if (attributes.margin != null) items.push(this._figure(`${this._format(attributes.margin, 1)} K`, "Margin"));
        if (attributes.heat_pump_water != null) items.push(this._figure(`${this._format(attributes.heat_pump_water, 1)} °C`, "Leaving the heat pump"));
        if (attributes.hot_water) items.push(this._figure("Now", "Heating hot water"));
        else if (attributes.defrost) items.push(this._figure("Now", "Defrosting"));
        else if (attributes.disturbed) items.push(this._figure("Recovering", "After hot water or a defrost"));
        note = SOURCE_MODE_NOTES[mode] || "";
      }
      if (fire && !UNUSABLE.has(fire.state)) {
        const jacket = fire.attributes.jacket_temperature;
        items.push(this._figure(fire.state === "on" ? "Burning" : "Out", jacket == null ? "Fireplace" : `Fireplace, jacket ${this._format(jacket, 0)} °C`));
      }
      const problem = (this._state(source, "heat_source_problem") || {}).state === "on";
      return `
        <section class="card source ${problem ? "problem" : ""}" aria-label="Heat source">
          <div class="top"><h2>Heat source</h2>${chip}</div>
          <div class="figures">${items.join("")}</div>
          ${problem ? `<p class="problems" role="alert">The heat pump is not following commands.</p>` : ""}
          ${note ? `<p class="note">${note}</p>` : ""}
          <div class="foot"><span>Writes ${this._number(source, "heat_source_writes") ?? "–"}</span><a href="/config/devices/device/${encodeURIComponent(source.id)}">Details</a></div>
        </section>`;
    }

    _controlOn(shared) {
      const state = shared ? this._state(shared, "control") : undefined;
      return !state || state.state !== "off";
    }

    // While control is off, nothing is written or watched, and the page says so first.
    _offBanner(shared) {
      if (this._controlOn(shared)) return "";
      return `
        <div class="card off-banner" role="alert">
          <div><b>What the Heat is switched off.</b><br><span class="note">Nothing is controlled or watched: the thermostats, the circuits and the heat pump are yours to change.</span></div>
          <button data-action="control" data-on="1">Switch on</button>
        </div>`;
    }

    _summary(rooms, circuits, shared) {
      const count = (test) => rooms.filter(test).length;
      const heating = count((room) => (this._state(room, "zone") || { attributes: {} }).attributes.hvac_action === "heating");
      const active = count((room) => (this._state(room, "mode") || {}).state === "active");
      const problems = count((room) => (this._state(room, "problem") || {}).state === "on");
      const item = (value, label, alert) => `<div class="${alert ? "alert" : ""}"><b>${value}</b><span>${label}</span></div>`;
      // The water temperature may change over time, so unlike the other shared settings it is set here.
      // Rooms on a circuit get the circuit's water, so it only matters for the others.
      const placed = this._placed(circuits);
      const loose = rooms.filter((room) => !placed.has(room.id));
      const water = this._number(loose[0], "water_temperature", 1);
      const label = circuits.length ? "Water, rooms on no circuit" : "Water, all rooms";
      const control = loose.length
        ? `
        <div class="water" role="group" aria-label="${label}">
          <button class="step" data-action="water" data-delta="-0.5" aria-label="Lower the water temperature">−</button>
          <div class="water-value"><b>${water ?? "–"} °C</b><span>${label}</span></div>
          <button class="step" data-action="water" data-delta="0.5" aria-label="Raise the water temperature">+</button>
        </div>`
        : "";
      const circuitCount = circuits.length ? item(circuits.length, "Circuits") : "";
      const lever = shared && this._controlOn(shared)
        ? `<div class="control"><button data-action="control" data-on="0" aria-label="Switch What the Heat off and hand everything back">Switch off</button></div>`
        : "";
      return `<div class="card summary">${item(rooms.length, "Rooms")}${circuitCount}${item(heating, "Heating now")}${item(active, "Controlled")}${item(problems, "Problems", problems > 0)}${control}${lever}</div>`;
    }

    _room(room) {
      const climate = this._state(room, "zone");
      const attributes = climate ? climate.attributes : {};
      const mode = (this._state(room, "mode") || {}).state || "active";
      const problem = this._state(room, "problem");
      const reasons = problem && problem.state === "on" ? problem.attributes.reasons || [] : [];
      const temperature = attributes.current_temperature;
      const action = attributes.hvac_action;
      const chip = action === "heating" ? ["heating", "Heating"] : action === "idle" ? ["", "Idle"] : action === "off" ? ["", "Thermostat off"] : ["", "No reading"];
      const target = attributes.temperature;
      const duty = this._number(room, "duty");
      const dutyValue = duty === null ? 0 : Number((this._state(room, "duty") || {}).state);
      const wants = (this._state(room, "valve_requested") || {}).state === "on";
      const dutyLabel = mode === "active" ? "Valve open" : mode === "observe" ? "Would keep the valve open" : "Calculated valve opening";
      const valveNow = mode === "handback" ? "Not in use" : mode === "active" ? (wants ? "Open now" : "Closed now") : wants ? "Would be open now" : "Would be closed now";
      const today = (key, label, digits, unit) => {
        const value = this._number(room, key, digits);
        return `<div><b>${value === null ? "–" : value + unit}</b><span>${label}</span></div>`;
      };
      const name = escapeHtml(room.name);
      return `
        <section class="card room ${reasons.length ? "problem" : ""}" aria-label="${name}">
          <div class="top">
            <div><h2>${name}</h2>${room.area ? `<div class="area">${escapeHtml(room.area)}</div>` : ""}</div>
            <span class="chip ${chip[0]}">${chip[1]}</span>
          </div>
          <div class="temps">
            <div class="current">${temperature == null ? "–" : this._format(temperature, 1)}<small> °C</small></div>
            <div class="target">
              <button class="step" data-action="target" data-room="${room.id}" data-delta="-0.5" aria-label="Lower the target of ${name}">−</button>
              <div class="target-value"><b>${target == null ? "–" : this._format(target, 1)} °C</b><span>Target</span></div>
              <button class="step" data-action="target" data-room="${room.id}" data-delta="0.5" aria-label="Raise the target of ${name}">+</button>
            </div>
          </div>
          ${reasons.length ? `<p class="problems" role="alert">${reasons.map((reason) => escapeHtml(REASONS[reason] || reason)).join("<br>")}</p>` : ""}
          <div>
            <div class="duty-label"><span>${dutyLabel}: ${duty === null ? "–" : duty + "%"}</span><span>${valveNow}</span></div>
            <div class="bar ${mode === "active" ? "" : "quiet"}" role="img" aria-label="${dutyLabel}: ${dutyValue.toFixed(0)}%"><div style="width:${Math.min(100, Math.max(0, dutyValue))}%"></div></div>
          </div>
          <div class="today">
            ${today("time_in_band_today", "In band today", 0, "%")}
            ${today("rms_deviation_today", "Deviation", 2, "°")}
            ${today("heating_today", "Heating", 0, "%")}
            ${today("longest_closed_today", "Longest off", 1, " h")}
          </div>
          ${this._learned(room)}
          ${this._sun(room)}
          ${this._outdoor(room)}
          ${this._fire(room)}
          ${MODE_NOTES[mode] ? `<p class="note">${MODE_NOTES[mode]}</p>` : ""}
          <div class="foot">
            <span>Writes ${this._number(room, "setpoint_writes") ?? "–"} · Resent ${this._number(room, "resends") ?? "–"}</span>
            <a href="/config/devices/device/${encodeURIComponent(room.id)}">Details</a>
          </div>
        </section>
      `;
    }

    _learned(room) {
      const state = this._state(room, "learned_demand");
      if (!state) return "";
      const demand = this._number(room, "learned_demand");
      const { source, learned_from_hours: hours = 0 } = state.attributes;
      const seen = source === "thermostat" ? "Valve opening seen on the thermostat" : "Valve opening this room needs";
      const label = demand === null ? "Nothing learned yet. It takes a few hours near the target." : `${seen}, from ${this._duration(hours)} of data`;
      return `<div class="learned"><div><b>${demand === null ? "–" : demand + "%"}</b><span>${label}</span></div></div>`;
    }

    // Shown only while a PV sensor is set.
    _sun(room) {
      const state = this._state(room, "sun_correction");
      if (!state || UNUSABLE.has(state.state)) return "";
      const { sunny_days: days = 0, active = false } = state.attributes;
      const correction = this._number(room, "sun_correction");
      const sunnyDays = `${days} sunny ${days === 1 ? "day" : "days"}`;
      const label = active ? `Valve opening the sun takes off now, learned from ${sunnyDays}` : `Learning what the sun does here, from ${sunnyDays} so far`;
      return `<div class="learned"><div><b>${active && correction !== null ? correction + "%" : "–"}</b><span>${label}</span></div></div>`;
    }

    // Shown only while an outdoor sensor is set.
    _outdoor(room) {
      const state = this._state(room, "outdoor_correction");
      if (!state || UNUSABLE.has(state.state)) return "";
      const colder = state.attributes.colder_than_usual;
      if (colder == null) return `<div class="learned"><div><b>–</b><span>Learning the usual outdoor temperature, which takes a day</span></div></div>`;
      const correction = this._number(room, "outdoor_correction");
      const sign = Number(state.state) > 0 ? "+" : "";
      const how = colder >= 0 ? `${this._format(colder, 1)} K colder` : `${this._format(-colder, 1)} K warmer`;
      return `<div class="learned"><div><b>${correction === null ? "–" : sign + correction + "%"}</b><span>Valve opening for the weather, ${how} than usual outside</span></div></div>`;
    }

    // Shown once the room has learned that a fire warms it.
    _fire(room) {
      const state = this._state(room, "fire_correction");
      if (!state || UNUSABLE.has(state.state)) return "";
      const { burning = false, weight = 0 } = state.attributes;
      if (!weight) return "";
      if (burning) {
        const correction = this._number(room, "fire_correction");
        return `<div class="learned"><div><b>${correction === null ? "–" : correction + "%"}</b><span>Valve opening the fire takes off now</span></div></div>`;
      }
      return `<div class="learned"><div><b>${this._format(weight, 0)}</b><span>Less heat while the fireplace burns, learned from fires here</span></div></div>`;
    }

    _duration(hours) {
      return hours >= 48 ? `${this._format(hours / 24, 0)} days` : `${this._format(hours, 0)} h`;
    }

    _onClick(event) {
      const button = event.target.closest("button[data-action]");
      if (!button) return;
      if (button.dataset.action === "report") {
        this._downloadReport();
        return;
      }
      if (button.dataset.action === "control") {
        this._switchControl(button.dataset.on === "1");
        return;
      }
      if (button.dataset.action === "water") {
        this._changeWater(Number(button.dataset.delta));
        return;
      }
      const room = this._rooms().find((item) => item.id === button.dataset.room);
      if (room) this._changeTarget(room, Number(button.dataset.delta));
    }

    _switchControl(on) {
      const shared = this._devices().find((device) => device.entities.control);
      if (!shared) return;
      const question = on
        ? "Switch What the Heat on? It takes over the thermostats, the circuits and the heat pump again."
        : "Switch What the Heat off? The thermostats get their targets, the circuits are switched on and the heat pump goes back to auto. After that nothing is controlled until you switch it on again.";
      if (!window.confirm(question)) return;
      this._hass.callService("switch", on ? "turn_on" : "turn_off", { entity_id: shared.entities.control });
    }

    _changeWater(delta) {
      const devices = this._devices();
      const placed = this._placed(devices.filter((device) => device.entities.circuit_mode));
      const loose = devices.filter((device) => device.entities.zone && !placed.has(device.id));
      const state = loose.length ? this._state(loose[0], "water_temperature") : undefined;
      if (!state || UNUSABLE.has(state.state)) return;
      const next = Math.min(WATER_MAX, Math.max(WATER_MIN, Number(state.state) + delta));
      this._hass.callService(PLATFORM, "set_water_temperature", { temperature: next });
    }

    _changeTarget(room, delta) {
      const climate = this._state(room, "zone");
      if (!climate || climate.attributes.temperature == null) return;
      const { temperature, min_temp: low = 5, max_temp: high = 30 } = climate.attributes;
      const next = Math.min(high, Math.max(low, temperature + delta));
      this._hass.callService("climate", "set_temperature", { entity_id: room.entities.zone, temperature: next });
    }
  }

  // A page left open across an update loads this file again, and an element cannot be
  // defined twice, so the new code replaces the methods of the class already registered.
  const registered = customElements.get(ELEMENT);
  if (registered) {
    const { constructor, ...members } = Object.getOwnPropertyDescriptors(WhatTheHeatPanel.prototype);
    Object.defineProperties(registered.prototype, members);
  } else {
    customElements.define(ELEMENT, WhatTheHeatPanel);
  }
})();

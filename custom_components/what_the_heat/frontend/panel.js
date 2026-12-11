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
  const WATER_MAX = 40;
  const UNUSABLE = new Set(["unavailable", "unknown", undefined]);
  // The rooms, and the boiler room view with everything technical.
  const TABS = [["rooms", "Rooms"], ["tech", "Boiler room"]];
  const TAB_KEY = "what-the-heat-tab";
  // One colour per room, far enough apart for a house of rooms on one chart.
  const PALETTE = [
    "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647",
    "#17becf", "#8c564b", "#bcbd22", "#1f3a93", "#c2185b", "#7f7f7f", "#ff9da7", "#2f6f4f",
  ];
  const HOUR = 3600000;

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
    .away-banner { border-color: var(--primary-color, #03a9f4); }
    .away-banner b { color: var(--primary-color, #03a9f4); }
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
    .tabs { display: flex; flex-wrap: wrap; gap: 4px; max-width: 1280px; margin: 0 auto; padding: 8px 16px 0; }
    .tabs button { border: none; border-bottom: 2px solid transparent; border-radius: 0; padding: 8px 12px; font-size: 14px; color: var(--secondary-text-color, #666); }
    .tabs button[aria-selected="true"] { color: var(--primary-text-color, #1c1c1c); border-bottom-color: var(--primary-color, #03a9f4); }
    .section { margin: 28px 0 4px; font-size: 16px; font-weight: 500; }
    .small { font-size: 12px; color: var(--secondary-text-color, #666); }
    p.small { margin: 0 0 8px; }
    .rlist { padding: 4px 0; }
    .rfloor { padding: 10px 16px 4px; font-size: 13px; color: var(--secondary-text-color, #666); }
    .rrow { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; gap: 12px; align-items: center; padding: 6px 16px; border-top: 1px solid var(--divider-color, #e0e0e0); }
    .rname { display: flex; align-items: center; min-width: 0; font-size: 16px; overflow-wrap: anywhere; }
    .rtemp { font-size: 14px; color: var(--secondary-text-color, #666); font-variant-numeric: tabular-nums; min-width: 48px; text-align: right; }
    .stepper { display: flex; align-items: center; gap: 4px; flex: none; }
    .stepper .step { width: 38px; height: 38px; font-size: 18px; }
    .stepper b { min-width: 52px; text-align: center; font-size: 17px; font-weight: 500; font-variant-numeric: tabular-nums; }
    .swatch { display: inline-block; flex: none; width: 10px; height: 10px; border-radius: 2px; margin-right: 8px; }
    .table-card { padding: 4px 8px; overflow-x: auto; }
    .lbar { flex: 1; height: 8px; border-radius: 4px; overflow: hidden; background: var(--secondary-background-color, #eee); min-width: 60px; }
    .lbar div { height: 100%; background: var(--primary-color, #03a9f4); }
    .heat { border-collapse: separate; border-spacing: 2px; font-size: 12px; }
    .heat th { font-weight: 400; color: var(--secondary-text-color, #666); text-align: center; min-width: 22px; }
    .heat td { height: 20px; min-width: 22px; border-radius: 3px; }
    .heat td.hname { background: none; padding-right: 8px; white-space: nowrap; color: var(--primary-text-color, #1c1c1c); }
    .nbars { padding: 8px 12px; }
    .nrow { display: grid; grid-template-columns: minmax(0, 160px) minmax(0, 1fr) minmax(0, 130px); gap: 10px; align-items: center; font-size: 13px; padding: 4px 0; }
    .house { padding: 12px 12px 8px; }
    .chart { display: grid; grid-template-columns: 44px minmax(0, 1fr); gap: 4px; }
    .chart svg { display: block; width: 100%; height: 200px; overflow: hidden; }
    .yl { display: flex; flex-direction: column; justify-content: space-between; font-size: 11px; color: var(--secondary-text-color, #666); text-align: right; }
    .xl { display: flex; justify-content: space-between; font-size: 11px; color: var(--secondary-text-color, #666); margin-left: 48px; }
    .legend { display: flex; flex-wrap: wrap; gap: 6px 16px; margin: 10px 0 0 48px; font-size: 12px; color: var(--secondary-text-color, #666); }
    .legend span { display: inline-flex; align-items: center; }
    .legend .swatch { margin-right: 6px; }
    .ricon { flex: none; --mdc-icon-size: 22px; margin-right: 10px; color: var(--primary-text-color, #1c1c1c); --icon-primary-color: var(--primary-text-color, #1c1c1c); }
    .ticon { flex: none; --mdc-icon-size: 16px; margin-right: 6px; vertical-align: -3px; }
    .licon { flex: none; --mdc-icon-size: 16px; margin-right: 4px; }
    .hicon { --mdc-icon-size: 20px; margin-right: 6px; vertical-align: -3px; color: var(--secondary-text-color, #666); }
    .nname { display: flex; align-items: center; min-width: 0; }
    .heat td.hname .swatch { vertical-align: 0; }
    @media (max-width: 520px) {
      .rrow { gap: 8px; padding: 6px 10px; }
      .rname { font-size: 15px; }
      .stepper .step { width: 34px; height: 34px; }
      .stepper b { min-width: 44px; font-size: 16px; }
      .nrow { grid-template-columns: minmax(0, 110px) minmax(0, 1fr) minmax(0, 110px); }
      .chart svg { height: 160px; }
      .heat { border-spacing: 1px; font-size: 11px; }
      .heat th, .heat td { min-width: 13px; }
      .heat td { height: 18px; }
      .heat td.hname { white-space: normal; max-width: 110px; padding-right: 4px; }
      .legend { margin-left: 0; }
    }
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
          const floorName = floor ? floor.name : "";
          const icon = area && area.icon ? area.icon : "";
          return { id, entities, name: device.name_by_user || device.name || id, area: area ? area.name : "", icon, level, floorName };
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
      const tab = this._currentTab();
      let body;
      if (!rooms.length && !circuits.length) body = this._empty();
      else if (tab === "rooms" && rooms.length) body = this._banner(shared) + this._roomsView(rooms);
      else body = this._banner(shared) + this._summary(rooms, circuits, shared) + (source ? this._source(source) : "") + this._groups(rooms, circuits) + this._report();
      this.shadowRoot.innerHTML = `
        <style>${STYLE}</style>
        <header>${menu}<h1>What the Heat</h1>${VERSION ? `<span class="version">${escapeHtml(VERSION)}</span>` : ""}</header>
        ${rooms.length ? this._tabs() : ""}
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

    // While control is off, nothing is written or watched, and the page says so first. Being
    // away comes second, since the targets below do not apply then.
    _banner(shared) {
      if (this._controlOn(shared)) return this._awayBanner(shared);
      return `
        <div class="card off-banner" role="alert">
          <div><b>What the Heat is switched off.</b><br><span class="note">Nothing is controlled or watched: the thermostats, the circuits and the heat pump are yours to change.</span></div>
          <button data-action="control" data-on="1">Switch on</button>
        </div>`;
    }

    _awayBanner(shared) {
      const away = shared && shared.entities.away ? this._state(shared, "away") : undefined;
      if (!away || away.state !== "on") return "";
      return `
        <div class="card off-banner away-banner" role="status">
          <div><b>Away.</b><br><span class="note">No room is kept warmer than 17 °C, and nothing is learned. The targets here apply again once you end it.</span></div>
          <button data-action="away-off">End away</button>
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
            <div><h2>${room.icon ? `<ha-icon class="hicon" icon="${escapeHtml(room.icon)}"></ha-icon>` : ""}${name}</h2>${room.area ? `<div class="area">${escapeHtml(room.area)}</div>` : ""}</div>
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

    _tabs() {
      const current = this._currentTab();
      const buttons = TABS.map(([id, label]) => `<button role="tab" data-action="tab" data-tab="${id}" aria-selected="${id === current}">${label}</button>`);
      return `<nav class="tabs" role="tablist" aria-label="Views">${buttons.join("")}</nav>`;
    }

    _currentTab() {
      if (!this._tab) {
        let saved = null;
        try {
          saved = window.localStorage.getItem(TAB_KEY);
        } catch (_error) {
          saved = null;
        }
        this._tab = TABS.some(([id]) => id === saved) ? saved : "rooms";
      }
      return this._tab;
    }

    _setTab(tab) {
      this._tab = tab;
      try {
        window.localStorage.setItem(TAB_KEY, tab);
      } catch (_error) {
        // Private browsing: the tab is kept until the page is reloaded.
      }
      this._refresh();
    }

    // Long-term statistics from the recorder, asked again at most every 10 minutes.
    _want(ids, period, hours) {
      const key = `${period}|${hours}|${ids.join(",")}`;
      this._stats = this._stats || {};
      const entry = this._stats[key];
      const now = Date.now();
      if (entry && (entry.pending || now - entry.at < 10 * 60000)) return entry.data;
      const data = entry ? entry.data : {};
      if (!ids.length || !this._hass.callWS) {
        this._stats[key] = { at: now, data };
        return data;
      }
      this._stats[key] = { pending: true, at: now, data };
      this._hass
        .callWS({ type: "recorder/statistics_during_period", start_time: new Date(now - hours * HOUR).toISOString(), statistic_ids: ids, period, types: ["mean"] })
        .then((result) => {
          this._stats[key] = { at: Date.now(), data: result || {} };
          this._refresh();
        })
        .catch(() => {
          this._stats[key] = { at: Date.now(), data };
        });
      return data;
    }

    _points(stats, entityId) {
      return ((stats || {})[entityId] || [])
        .map((row) => [typeof row.start === "number" ? row.start : Date.parse(row.start), row.mean])
        .filter(([time, value]) => Number.isFinite(time) && Number.isFinite(value));
    }

    // An SVG path through [time, value] points, scaled into a box. What lies beyond the box
    // is clipped by the SVG, rather than drawn flat along its edge.
    _path(points, from, to, low, high, width, height) {
      if (!points.length) return "";
      const x = (time) => ((time - from) / (to - from)) * width;
      const y = (value) => height - ((value - low) / (high - low)) * height;
      return points.map(([time, value], index) => `${index ? "L" : "M"}${x(time).toFixed(1)},${y(value).toFixed(1)}`).join("");
    }

    // How far a chart reaches either side of the target: enough for the data, in half degrees,
    // between the given bounds.
    _span(deviations, minimum, maximum) {
      const peak = deviations.reduce((largest, value) => Math.max(largest, Math.abs(value)), 0);
      return Math.min(maximum, Math.max(minimum, Math.ceil(peak * 2) / 2));
    }

    _degrees(value) {
      return `${this._format(value, value % 1 ? 1 : 0)} °C`;
    }

    _signed(value, digits) {
      return `${value >= 0 ? "+" : "−"}${this._format(Math.abs(value), digits)}%`;
    }

    // The icon of a room's area in the room's colour, or a square of that colour when the area
    // has none. The theme's icon colour is overridden too, since it would win over the text colour.
    // Without a colour the icon takes the text's, and a room with no area icon gets a house.
    _icon(room, color, kind) {
      if (!color) return `<ha-icon class="${kind}" icon="${escapeHtml(room.icon || "mdi:home-outline")}"></ha-icon>`;
      if (!room.icon) return `<span class="swatch" style="background:${color}"></span>`;
      return `<ha-icon class="${kind}" icon="${escapeHtml(room.icon)}" style="color:${color};--icon-primary-color:${color}"></ha-icon>`;
    }

    // A room's name as the page shows it, without the " AUTO" its device is often named with.
    _label(room) {
      return room.name.replace(/\s+AUTO$/i, "") || room.name;
    }

    // What a room shows on the page. What the sun and the weather do is shown relative to the
    // room's integral, so it does not depend on the water temperature.
    _info(room) {
      const climate = this._state(room, "zone");
      const attributes = climate ? climate.attributes : {};
      const number = (key) => {
        const state = this._state(room, key);
        if (!state || UNUSABLE.has(state.state)) return null;
        const value = Number(state.state);
        return Number.isFinite(value) ? value : null;
      };
      const extra = (key) => (this._state(room, key) || { attributes: {} }).attributes || {};
      const integral = number("integral");
      const relative = (value) => (integral !== null && integral > 1 && value != null ? (value / integral) * 100 : null);
      const sun = extra("sun_correction");
      const profile = Array.isArray(sun.profile) && sun.profile.length === 24 ? sun.profile : null;
      return {
        cur: attributes.current_temperature,
        target: attributes.temperature,
        demand: number("learned_demand"),
        sunActive: Boolean(sun.active),
        sunRel: profile ? profile.map((value) => relative(value)) : null,
        weatherRel: relative(extra("outdoor_correction").weight),
        temperatureId: room.entities.filtered_temperature,
      };
    }

    // Floors from the top down, rooms with no floor last.
    _floors(rooms) {
      const floors = new Map();
      for (const room of rooms) {
        const name = room.floorName || "Other rooms";
        if (!floors.has(name)) floors.set(name, { name, level: room.level === null ? -Infinity : room.level, rooms: [] });
        floors.get(name).rooms.push(room);
      }
      return [...floors.values()].sort((a, b) => (a.level === b.level ? 0 : b.level > a.level ? 1 : -1));
    }

    _stepper(room, target) {
      const name = escapeHtml(this._label(room));
      return `<div class="stepper"><button class="step" data-action="target" data-room="${room.id}" data-delta="-0.5" aria-label="Lower the target of ${name}">−</button><b>${target == null ? "–" : this._format(target, 1)}</b><button class="step" data-action="target" data-room="${room.id}" data-delta="0.5" aria-label="Raise the target of ${name}">+</button></div>`;
    }

    // The rooms' page: their targets, then what they learned, then the whole house's last day.
    // Each room keeps one colour, by its place in the list, in the list and in the chart.
    _roomsView(rooms) {
      const floors = this._floors(rooms);
      const ordered = floors.flatMap((floor) => floor.rooms);
      const colors = new Map(ordered.map((room, index) => [room.id, PALETTE[index % PALETTE.length]]));
      const infos = new Map(rooms.map((room) => [room.id, this._info(room)]));
      const list = floors
        .map(
          (floor) =>
            `<div class="rfloor">${escapeHtml(floor.name)}</div>` +
            floor.rooms
              .map((room) => {
                const info = infos.get(room.id);
                return `<div class="rrow"><span class="rname">${this._icon(room, null, "ricon")}${escapeHtml(this._label(room))}</span><span class="rtemp">${info.cur == null ? "–" : this._format(info.cur, 1) + "°"}</span>${this._stepper(room, info.target)}</div>`;
              })
              .join(""),
        )
        .join("");
      return `<div class="card rlist" role="group" aria-label="Room targets">${list}</div>${this._sunMap(ordered, infos, colors)}${this._needBars(ordered, infos, colors)}${this._houseChart(ordered, infos, colors)}`;
    }

    _sunMap(rooms, infos, colors) {
      const hours = Array.from({ length: 14 }, (_, index) => index + 6);
      const learned = rooms.filter((room) => {
        const info = infos.get(room.id);
        return info.sunRel && info.sunRel.some((value) => value !== null && value > 0.5);
      });
      if (!learned.length) return `<h2 class="section">What the sun does</h2><p class="small">Nothing learned about the sun yet.</p>`;
      const max = Math.max(1, ...learned.flatMap((room) => hours.map((hour) => infos.get(room.id).sunRel[hour] || 0)));
      const head = `<tr><th></th>${hours.map((hour) => `<th>${hour % 3 === 0 ? hour : ""}</th>`).join("")}</tr>`;
      const body = learned
        .map((room) => {
          const info = infos.get(room.id);
          const cells = hours
            .map((hour) => {
              const value = info.sunRel[hour] || 0;
              const alpha = value > 0.5 ? 0.12 + (0.78 * value) / max : 0;
              return `<td title="${this._format(value, 0)}% at ${hour}:00" style="background:${alpha ? `rgba(242, 166, 0, ${alpha.toFixed(2)})` : "var(--secondary-background-color, #eee)"}"></td>`;
            })
            .join("");
          return `<tr><td class="hname">${this._icon(room, colors.get(room.id), "ticon")}${escapeHtml(this._label(room))}${info.sunActive ? "" : ' <span class="small">(still learning)</span>'}</td>${cells}</tr>`;
        })
        .join("");
      return `<h2 class="section">What the sun does</h2><p class="small">The share of the heat need that full sun takes off, by hour of solar time. Darker is more.</p><div class="card table-card"><table class="heat">${head}${body}</table></div>`;
    }

    _needBars(rooms, infos, colors) {
      const rows = rooms
        .map((room) => ({ room, info: infos.get(room.id) }))
        .filter(({ info }) => info.demand !== null)
        .sort((a, b) => b.info.demand - a.info.demand)
        .map(({ room, info }) => `<div class="nrow"><span class="nname">${this._icon(room, colors.get(room.id), "ticon")}<span>${escapeHtml(this._label(room))}</span></span><div class="lbar"><div style="width:${Math.min(100, Math.max(0, info.demand))}%"></div></div><span class="small">${this._format(info.demand, 0)}%${info.weatherRel !== null ? ` · ${this._signed(info.weatherRel, 1)}/°C` : ""}</span></div>`)
        .join("");
      return `<h2 class="section">Heat need and weather</h2><p class="small">The share of time each loop must be open at today's water, and what each degree colder than usual outside adds.</p><div class="card nbars">${rows || '<span class="small">Nothing learned yet.</span>'}</div>`;
    }

    // Every room's last day around its own target, on one chart, with a legend.
    _houseChart(rooms, infos, colors) {
      const stats = this._want(rooms.map((room) => room.entities.filtered_temperature).filter(Boolean), "5minute", 24);
      const now = Date.now();
      const from = now - 24 * HOUR;
      const deviations = rooms.map((room) => {
        const info = infos.get(room.id);
        return info.target == null ? [] : this._points(stats, info.temperatureId).map(([time, value]) => [time, value - info.target]);
      });
      const span = this._span(deviations.flat().map(([, value]) => value), 1, 3);
      const lines = rooms
        .map((room, index) => {
          const path = this._path(deviations[index], from, now, -span, span, 600, 200);
          return path ? `<path d="${path}" fill="none" stroke="${colors.get(room.id)}" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>` : "";
        })
        .join("");
      const band = (0.3 / span) * 100;
      const legend = rooms.map((room) => `<span>${this._icon(room, colors.get(room.id), "licon")}${escapeHtml(this._label(room))}</span>`).join("");
      return `<h2 class="section">The last 24 hours</h2><p class="small">Each room against its own target. The band is the target ±0.3 °C.</p>
        <div class="card house"><div class="chart"><div class="yl"><span>+${this._degrees(span)}</span><span>target</span><span>−${this._degrees(span)}</span></div><svg viewBox="0 0 600 200" preserveAspectRatio="none" role="img" aria-label="Last 24 hours of every room against its own target"><rect x="0" y="${(100 - band).toFixed(1)}" width="600" height="${(2 * band).toFixed(1)}" style="fill:var(--primary-color, #03a9f4);opacity:0.1"/><line x1="0" x2="600" y1="100" y2="100" style="stroke:var(--divider-color, #e0e0e0)" vector-effect="non-scaling-stroke"/>${lines}</svg></div><div class="xl"><span>24 h ago</span><span>12 h ago</span><span>now</span></div><div class="legend">${legend}</div></div>`;
    }

    _onClick(event) {
      const button = event.target.closest("button[data-action]");
      if (!button) return;
      if (button.dataset.action === "tab") {
        this._setTab(button.dataset.tab);
        return;
      }
      if (button.dataset.action === "report") {
        this._downloadReport();
        return;
      }
      if (button.dataset.action === "control") {
        this._switchControl(button.dataset.on === "1");
        return;
      }
      if (button.dataset.action === "away-off") {
        const shared = this._devices().find((device) => device.entities.away);
        if (shared) this._hass.callService("switch", "turn_off", { entity_id: shared.entities.away });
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

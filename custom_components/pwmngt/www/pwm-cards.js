/**
 * PwMngt custom Lovelace cards.
 *
 * Plain JavaScript custom elements (no build step) implementing Home
 * Assistant's "custom card" contract: setConfig(config), a hass setter,
 * and getCardSize(). Background on the pattern:
 * https://developers.home-assistant.io/docs/frontend/custom-ui/custom-card
 *
 * Five card types are defined here:
 *   - pwm-hub-card:         the "PwM" hub device's charger/PV configuration
 *                           fields.
 *   - pwm-charger-card:     a charger device's configuration fields. Takes
 *                           a `charger` config key ("charger1" / "charger2",
 *                           or any future charger id from CHARGERS in
 *                           devices.py) so the same card type is reused for
 *                           every charger.
 *   - pwm-pv-card:          the "PwM PV" device's configuration fields.
 *   - pwm-electricity-card: the "PwM" hub device's electricity billing/
 *                           tariff configuration fields (a separate card
 *                           from pwm-hub-card, mirroring the "Strøm" vs.
 *                           "Ladestander konfiguration" split on the
 *                           Konfiguration dashboard, even though both sets
 *                           of entities live on the same hub device).
 *   - pwm-battery-card:     house battery control -- tonight's charge plan
 *                           and manual "charge now"/stop/postpone/auto
 *                           buttons. A port of Claus's Node-RED dashboard
 *                           card "Hus batteri styring" (issue #16); unlike
 *                           the config cards it is not field-driven.
 *
 * Each card's field list mirrors the matching Python entity descriptions
 * (select.py / number.py / text.py / sensor.py) as of this writing, in the
 * same order. This file does NOT discover which fields to show -- if a
 * config field is added, removed, reordered, or renamed in Python, update
 * the matching `fields` array below to match.
 *
 * Entities are never referenced by entity_id here. Each field names the
 * PwMngt device it lives on ("hub", "pv" or a charger id) plus its Python
 * description key, and pwmFindEntityId() resolves that through
 * hass.devices (the "pwmngt" device identifiers) and hass.entities
 * (platform "pwmngt" + translation_key, which every PwMngt entity sets to
 * its description key -- see use_description_key_as_translation_key() in
 * base.py). So the cards keep working when Home Assistant adds a "_2"
 * suffix, or the user renames a device or an entity -- e.g. in the "Name
 * and assign" dialog Home Assistant shows right after setup.
 *
 * The one bit of real behaviour these cards implement today: a charger's
 * "Charger identification (Easee serial number)" field is only shown
 * while that charger's own "type" select is set to "Easee" (see
 * `hideUnless` below) -- the same rule PwMngtText enforces server-side via
 * the entity registry's hidden_by, kept in sync here for any dashboard
 * that places these entities directly instead of using this card.
 */

const PWM_CARD_STYLE = `
  ha-card {
    padding: 16px;
  }
  .pwm-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 0;
    border-bottom: 1px solid var(--divider-color);
  }
  .pwm-row:last-child {
    border-bottom: none;
  }
  .pwm-row.pwm-hidden {
    display: none;
  }
  .pwm-row-label {
    display: flex;
    align-items: center;
    gap: 10px;
    color: var(--primary-text-color);
  }
  .pwm-row-label ha-icon {
    color: var(--state-icon-color, var(--paper-item-icon-color));
    flex-shrink: 0;
  }
  .pwm-row-hint {
    display: block;
    font-size: 12px;
    color: var(--secondary-text-color);
  }
  .pwm-row-control select,
  .pwm-row-control input {
    font-family: inherit;
    font-size: 14px;
    padding: 6px 8px;
    border-radius: 4px;
    border: 1px solid var(--divider-color);
    background: var(--card-background-color);
    color: var(--primary-text-color);
    min-width: 120px;
  }
  .pwm-row-control .pwm-row-value {
    font-size: 14px;
    color: var(--primary-text-color);
    min-width: 120px;
    text-align: right;
  }
  .pwm-warning {
    color: var(--error-color);
    font-size: 13px;
  }
  /* Issue #242: the recommended price difference under its setting. */
  .pwm-advice {
    padding: 0 0 10px;
    border-bottom: 1px solid var(--divider-color);
    font-size: 13px;
    color: var(--secondary-text-color);
  }
  .pwm-advice.pwm-hidden {
    display: none;
  }
  .pwm-row.pwm-has-advice {
    border-bottom: none;
  }
  .pwm-advice summary {
    cursor: pointer;
  }
  .pwm-advice summary.change {
    color: var(--primary-color);
    font-weight: 500;
  }
  .pwm-advice table {
    width: 100%;
    margin-top: 8px;
    border-collapse: collapse;
  }
  .pwm-advice th,
  .pwm-advice td {
    padding: 4px;
    text-align: right;
    font-weight: normal;
  }
  .pwm-advice th:first-child,
  .pwm-advice td:first-child {
    text-align: left;
  }
  .pwm-advice tr.good td {
    color: var(--primary-text-color);
  }
  .pwm-advice tr.now td {
    font-weight: 600;
  }
  .pwm-settings-link {
    display: flex;
    justify-content: flex-end;
    padding-top: 8px;
    border-top: 1px solid var(--divider-color);
  }
  .pwm-settings-link.pwm-hidden {
    display: none;
  }
  .pwm-settings-link a {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--primary-color);
    text-decoration: none;
    font-size: 14px;
    cursor: pointer;
  }
`;

/**
 * Issue #143: the config cards' own texts, picked by the user's HA language
 * (English fallback) -- the frontend only loads an integration's entity
 * translations, so card sentences live here.
 */
const PWM_CONFIG_CARD_TEXTS = {
  en: {
    allSettings: "All settings",
    decimal: ".",
    adviceOk: (value) => `${value} kr suits your installation`,
    adviceChange: (value) => `Recommended: ${value} kr`,
    adviceCollecting: (days) => `Recommendation in ${days} ${days === 1 ? "day" : "days"}`,
    adviceNote: (days) =>
      `Per month against your current value, calculated from your own last ${days} days. Selling from the battery isn't counted.`,
    adviceValue: "Value",
    adviceSaved: "Savings",
    adviceKwh: "Through battery",
    adviceCycles: "Full charges",
    adviceNow: "now",
  },
  da: {
    allSettings: "Alle indstillinger",
    decimal: ",",
    adviceOk: (value) => `${value} kr passer til dit anlæg`,
    adviceChange: (value) => `Anbefalet: ${value} kr`,
    adviceCollecting: (days) => `Anbefaling om ${days} døgn`,
    adviceNote: (days) =>
      `Pr. måned i forhold til din nuværende værdi, regnet på dine egne seneste ${days} døgn. Salg fra batteriet er ikke med.`,
    adviceValue: "Værdi",
    adviceSaved: "Besparelse",
    adviceKwh: "Gennem batteriet",
    adviceCycles: "Fulde opladninger",
    adviceNow: "nu",
  },
};

/**
 * Opens a frontend path inside HA without reloading the page -- the same
 * history.pushState + "location-changed" event HA's own cards use.
 */
function pwmNavigate(path) {
  history.pushState(null, "", path);
  window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
}

/**
 * Shared behaviour for all PwMngt config cards. A subclass sets
 * this.cardTitle and this.fields inside its own setConfig(), then calls
 * super.setConfig(config). Setting this.settingsDevice ("hub" | "pv" |
 * "ev" | "charger1" | ...) adds a link at the bottom to that device's page in HA,
 * which lists all its settings, also the ones not on the card (#143).
 *
 * Each entry in `fields` looks like:
 *   {
 *     device: "hub" | "pv" | "ev" | "charger1" | ...,   // which PwMngt device
 *     key: "charger1_type",                      // Python description key
 *     label: "Charger1 type",
 *     icon: "mdi:ev-station",
 *     type: "select" | "number" | "text" | "sensor",   // also the domain
 *     hideUnless: { device: "hub", key: "...", equals: "Easee" },  // optional, a select
 *     hint: "Shown in small text under the label",  // optional
 *   }
 * "sensor" is read-only: it just displays the entity's current state (plus
 * its unit_of_measurement, if any), with no input control and no service
 * call -- for informational fields like a live battery percentage.
 */
const PWM_DOMAIN = "pwmngt";

// This copy's version, from the "?v=" the integration loads it with (see
// _async_register_frontend() in __init__.py); "0" when it has none.
const PWM_CARDS_VERSION = (() => {
  try {
    return new URL(import.meta.url).searchParams.get("v") || "0";
  } catch (error) {
    return "0";
  }
})();

/** Whether version a (e.g. "0.4.37") is newer than version b. */
function pwmIsNewer(a, b) {
  const pa = String(a).split(".").map(Number);
  const pb = String(b).split(".").map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const x = pa[i] || 0;
    const y = pb[i] || 0;
    if (x !== y) return x > y;
  }
  return false;
}

/**
 * customElements.define(), but safe when this file runs more than once.
 * It is loaded both as an extra JS URL and as a dashboard resource (the
 * companion app only loads the latter), so in a browser it runs twice; a
 * second define() would throw and stop the rest of the file.
 *
 * Those two can be different versions: a cached Home Assistant page still
 * lists the previous release's URL, and whichever copy runs first owns the
 * element (issue #34 -- the battery card lost the night result that way).
 * So a newer copy moves its code onto the already registered class, the
 * whole prototype chain (PwMngtBaseCard too): the newest always wins.
 * Cards already on screen pick it up at their next render.
 */
function pwmDefine(name, elementClass) {
  const existing = customElements.get(name);
  if (!existing) {
    elementClass.pwmVersion = PWM_CARDS_VERSION;
    customElements.define(name, elementClass);
    return;
  }
  if (!pwmIsNewer(PWM_CARDS_VERSION, existing.pwmVersion || "0")) return;
  let source = elementClass.prototype;
  let target = existing.prototype;
  while (source && target && source !== HTMLElement.prototype && target !== HTMLElement.prototype) {
    for (const key of Object.getOwnPropertyNames(source)) {
      if (key === "constructor") continue;
      Object.defineProperty(target, key, Object.getOwnPropertyDescriptor(source, key));
    }
    source = Object.getPrototypeOf(source);
    target = Object.getPrototypeOf(target);
  }
  existing.pwmVersion = PWM_CARDS_VERSION;
}

/** A device's own "pwmngt" identifier (see devices.py), or undefined. */
function pwmIdentifier(device) {
  const pair = (device.identifiers || []).find(([domain]) => domain === PWM_DOMAIN);
  return pair ? pair[1] : undefined;
}

/**
 * Issue #203: the chargers set up in the wizard -- only they have a
 * device. Both ids while Home Assistant's devices aren't known yet.
 */
function pwmChargerIds(hass) {
  if (!hass || !hass.devices) return ["charger1", "charger2"];
  return Object.values(hass.devices)
    .map((d) => pwmIdentifier(d))
    .filter((identifier) => /^charger\d+$/.test(String(identifier)))
    .sort();
}

/**
 * The Home Assistant device id of one PwMngt device, found by its
 * identifiers (devices.py), never by its (user-renamable) name:
 *   "hub"      -> the PwMngt device with no via_device (hub_device_info())
 *   "pv"       -> identifier "<entry_id>_pv" (pv_device_info())
 *   "charger1" -> identifier "charger1" (charger_device_info())
 */
function pwmFindDeviceId(hass, deviceRef) {
  for (const device of Object.values(hass.devices || {})) {
    const identifier = pwmIdentifier(device);
    if (identifier === undefined) continue;
    const matches =
      deviceRef === "hub"
        ? !device.via_device_id
        : deviceRef === "pv"
          ? String(identifier).endsWith("_pv")
          : deviceRef === "ev"
            ? String(identifier).endsWith("_ev")
            : identifier === deviceRef;
    if (matches) return device.id;
  }
  return undefined;
}

/** The address of a PwMngt device's page in HA, or "" when there is none. */
function pwmDevicePath(hass, deviceRef) {
  const deviceId = deviceRef ? pwmFindDeviceId(hass, deviceRef) : undefined;
  return deviceId ? `/config/devices/device/${deviceId}` : "";
}

/** entity_id of the PwMngt entity with this device/domain/description key. */
function pwmFindEntityId(hass, deviceRef, domain, key) {
  const deviceId = pwmFindDeviceId(hass, deviceRef);
  if (!deviceId) return undefined;
  const entity = Object.values(hass.entities || {}).find(
    (e) =>
      e.platform === PWM_DOMAIN &&
      e.device_id === deviceId &&
      e.translation_key === key &&
      e.entity_id.startsWith(`${domain}.`)
  );
  return entity ? entity.entity_id : undefined;
}

/* ---------------------------------------------------------------------------
 * Issue #145: a power or current sensor that stands still. On Claus's
 * install (2026-11-28) the main panel's meter stopped reporting without
 * going unavailable, and the power flow card kept showing its last value.
 * Home Assistant only moves last_updated when the value (or an attribute)
 * changes, and a real meter's reading always moves a little -- but 0 W can
 * stand still for hours (a device switched off), and so can counters and
 * the SoC, so only power/current sensors with a value other than 0 count.
 * The cards keep using the value; they only mark it.
 * ------------------------------------------------------------------------- */
const PWM_STALE_DEFAULT_MINUTES = 5;
const PWM_STALE_UNITS = ["W", "kW", "MW", "A", "mA"];
// How often a card looks again -- a sensor that stands still sends no update.
const PWM_STALE_RECHECK_MS = 30000;

const PWM_STALE_TEXTS = {
  en: { line: (name, time) => `${name}: no new value since ${time}` },
  da: { line: (name, time) => `${name}: ingen ny værdi siden ${time}` },
};

function pwmLanguage(hass) {
  return (
    (hass && ((hass.locale && hass.locale.language) || hass.language)) ||
    document.documentElement.lang ||
    "en"
  );
}

function pwmStaleTexts(hass) {
  return PWM_STALE_TEXTS[String(pwmLanguage(hass)).split("-")[0]] || PWM_STALE_TEXTS.en;
}

/** The card's stale_minutes: 5 when not set, 0 (off) for anything not above 0. */
function pwmStaleMinutes(config) {
  const value = config && config.stale_minutes;
  if (value === undefined || value === null || value === "") return PWM_STALE_DEFAULT_MINUTES;
  const minutes = Number(value);
  return Number.isFinite(minutes) && minutes > 0 ? minutes : 0;
}

/** When a power/current sensor with a value other than 0 last changed, if
 * that is at least `minutes` ago; otherwise null. */
function pwmStaleSince(state, minutes) {
  if (!state || !(minutes > 0)) return null;
  const unit = String(state.attributes.unit_of_measurement || "").trim();
  const deviceClass = state.attributes.device_class;
  if (deviceClass !== "power" && deviceClass !== "current" && !PWM_STALE_UNITS.includes(unit)) return null;
  const value = parseFloat(state.state);
  if (!Number.isFinite(value) || value === 0) return null;
  const since = new Date(state.last_updated);
  return Date.now() - since.getTime() >= minutes * 60000 ? since : null;
}

/** "Grid: no new value since 11:52" (the date too when it is not today). */
function pwmStaleLine(hass, name, since) {
  const today = since.toDateString() === new Date().toDateString();
  const time = since.toLocaleString(pwmLanguage(hass), {
    ...(today ? {} : { day: "numeric", month: "short" }),
    hour: "2-digit",
    minute: "2-digit",
  });
  return pwmStaleTexts(hass).line(name, time);
}

/** The display name of an entity: the card's own name, else its friendly name. */
function pwmEntityName(hass, entityId, name) {
  const state = hass.states[entityId];
  return name || (state && state.attributes.friendly_name) || entityId;
}

/** The lines for those of these entity ids that stand still -- also part
 * of a card's render signature, so the card re-renders when one starts or
 * stops standing still. */
function pwmStaleLinesFor(hass, entityIds, minutes) {
  return entityIds
    .map((entityId) => {
      const since = entityId ? pwmStaleSince(hass.states[entityId], minutes) : null;
      return since ? pwmStaleLine(hass, pwmEntityName(hass, entityId), since) : null;
    })
    .filter(Boolean);
}

/** For the cards that re-render on a signature: hand them hass again every
 * PWM_STALE_RECHECK_MS, so a sensor that has started standing still shows. */
function pwmStartStaleRecheck(card) {
  clearInterval(card._staleTimer);
  card._staleTimer = setInterval(() => {
    if (card._hass) card.hass = card._hass;
  }, PWM_STALE_RECHECK_MS);
}

/** A warning box for a card's content, or null when nothing stands still. */
function pwmStaleBox(lines) {
  if (!lines.length) return null;
  const box = document.createElement("div");
  box.className = "pwm-stale";
  pwmShowStaleLines(box, lines);
  return box;
}

/** Fills a card's warning box with one line per stale sensor, hidden when there are none. */
function pwmShowStaleLines(box, lines) {
  box.replaceChildren(
    ...lines.map((text) => {
      const row = document.createElement("div");
      const icon = document.createElement("ha-icon");
      icon.setAttribute("icon", "mdi:alert-outline");
      const span = document.createElement("span");
      span.textContent = text;
      row.append(icon, span);
      return row;
    })
  );
  box.style.display = lines.length ? "" : "none";
}

const PWM_STALE_STYLE = `
  .pwm-stale { display:flex; flex-direction:column; gap:2px; padding:6px 8px 2px;
               color:var(--warning-color, #ffa600); font-size:.85em; }
  .pwm-stale div { display:flex; align-items:center; gap:6px; }
  .pwm-stale ha-icon { --mdc-icon-size:16px; flex:none; }`;

/*
 * Issue #180: numbers in a card's header, like the apexcharts cards' header
 * states -- a big value with a small unit and the name small below. Shared,
 * so any PwMngt card can take `header_entities` with a few lines: the style,
 * pwmRenderHeaderStates() in its update and pwmHeaderStatesEditor() in its
 * editor. Each item: entity, name, unit, decimals, color, colorize (the
 * card's own colour for that entity, via the card's colorFor callback).
 */
const PWM_HEADER_STATES_STYLE = `
  .pwm-hs { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:4px 16px; margin-left:auto; }
  .pwm-hs:empty { display:none; }
  .pwm-hs-item { display:flex; flex-direction:column; align-items:flex-end; line-height:1.15; }
  .pwm-hs-val { font-size:1.4em; font-weight:500; white-space:nowrap; }
  .pwm-hs-unit { font-size:.6em; font-weight:400; margin-left:2px; opacity:.85; }
  .pwm-hs-name { font-size:.65em; font-weight:400; opacity:.65; white-space:nowrap; }`;

const PWM_HEADER_STATES_TEXTS = {
  en: {
    heading: "Numbers in the header",
    add: "+ Add number",
    remove: "Remove",
    labels: { entity: "Entity", name: "Name", unit: "Unit (empty = the entity's)", decimals: "Decimals",
      color: "Colour (e.g. #9ccc65)", colorize: "Colour as on the card" },
  },
  da: {
    heading: "Tal i toppen",
    add: "+ Tilføj tal",
    remove: "Fjern",
    labels: { entity: "Entitet", name: "Navn", unit: "Enhed (tom = entitetens)", decimals: "Decimaler",
      color: "Farve (fx #9ccc65)", colorize: "Farve som på kortet" },
  },
};

function pwmHeaderStatesTexts(hass) {
  const language = (hass && ((hass.locale && hass.locale.language) || hass.language)) || "en";
  return PWM_HEADER_STATES_TEXTS[String(language).split("-")[0]] || PWM_HEADER_STATES_TEXTS.en;
}

/** `header_entities` may hold entity_ids or {entity, ...} objects. */
function pwmHeaderStateList(items) {
  if (!items) return [];
  return (Array.isArray(items) ? items : [items])
    .map((item) => (typeof item === "string" ? { entity: item } : item))
    .filter((item) => item && item.entity);
}

/** The value and unit apart, so the unit can be drawn small. */
function pwmHeaderStateParts(hass, item) {
  const state = hass.states[item.entity];
  if (!state) return { value: "—", unit: "" };
  const unit = item.unit !== undefined && item.unit !== "" ? item.unit : state.attributes.unit_of_measurement || "";
  const value = Number(state.state);
  if (state.state === "" || !Number.isFinite(value)) {
    // unavailable, text: as HA shows it, without the unit.
    const text = typeof hass.formatEntityState === "function" ? hass.formatEntityState(state) : state.state;
    return { value: text, unit: "" };
  }
  const language = (hass.locale && hass.locale.language) || hass.language || "en";
  const entry = hass.entities && hass.entities[item.entity];
  const fixed = Number(item.decimals);
  const digits = item.decimals !== undefined && item.decimals !== "" && Number.isInteger(fixed) && fixed >= 0
    ? fixed
    : entry && Number.isInteger(entry.display_precision) ? entry.display_precision : null;
  const options = digits === null
    ? { maximumFractionDigits: 2 }
    : { minimumFractionDigits: digits, maximumFractionDigits: digits };
  return { value: value.toLocaleString(language, options), unit };
}

/**
 * Fills `box` (a .pwm-hs element made once by the card, so card-mod
 * survives -- #115) with the header numbers. colorFor(entityId) gives the
 * card's own colour for an item with `colorize`.
 */
function pwmRenderHeaderStates(box, hass, items, colorFor) {
  const list = pwmHeaderStateList(items);
  if (box.childElementCount !== list.length) {
    box.replaceChildren(...list.map(() => {
      const item = document.createElement("div");
      item.className = "pwm-hs-item";
      item.innerHTML = `<div class="pwm-hs-val"><span></span><span class="pwm-hs-unit"></span></div><div class="pwm-hs-name"></div>`;
      item.addEventListener("click", () => {
        if (!item.dataset.entity) return;
        box.dispatchEvent(new CustomEvent("hass-more-info", {
          detail: { entityId: item.dataset.entity }, bubbles: true, composed: true,
        }));
      });
      return item;
    }));
  }
  list.forEach((cfg, i) => {
    const el = box.children[i];
    const parts = pwmHeaderStateParts(hass, cfg);
    const [value, unit] = el.querySelectorAll(".pwm-hs-val span");
    value.textContent = parts.value;
    unit.textContent = parts.unit;
    unit.style.display = parts.unit ? "" : "none";
    el.querySelector(".pwm-hs-name").textContent = pwmEntityName(hass, cfg.entity, cfg.name);
    el.dataset.entity = cfg.entity;
    el.style.cursor = "pointer";
    const color = cfg.color || (cfg.colorize && colorFor ? colorFor(cfg.entity) : "");
    el.querySelector(".pwm-hs-val").style.color = color || "";
  });
}

const PWM_HEADER_STATE_SCHEMA = [
  { name: "entity", selector: { entity: {} } },
  { type: "grid", name: "", schema: [
    { name: "name", selector: { text: {} } },
    { name: "unit", selector: { text: {} } },
    { name: "decimals", selector: { number: { min: 0, max: 4, mode: "box" } } },
    { name: "color", selector: { text: {} } },
    { name: "colorize", selector: { boolean: {} } },
  ] },
];

/**
 * The editor part for `header_entities`: one box per number plus an add
 * button, in `container`. makeForm(container, schema, data, labels, onChange)
 * is the card editor's own ha-form helper; onChange(list) gets the new list
 * (empty = leave the key out), rerender() redraws the editor.
 */
function pwmHeaderStatesEditor(container, hass, items, makeForm, onChange, rerender) {
  const t = pwmHeaderStatesTexts(hass);
  // Not pwmHeaderStateList(): a new row has no entity yet and must stay.
  const list = (Array.isArray(items) ? items : items ? [items] : [])
    .map((item) => (typeof item === "string" ? { entity: item } : { ...item }));
  const heading = document.createElement("h3");
  heading.textContent = t.heading;
  container.appendChild(heading);
  list.forEach((item, i) => {
    const box = document.createElement("div");
    box.className = "pwm-flow-dev";
    const head = document.createElement("div");
    head.className = "pwm-flow-dev-head";
    const title = document.createElement("span");
    const name = () => {
      const state = hass && hass.states[item.entity];
      return `#${i + 1} ${item.name || (state ? state.attributes.friendly_name : item.entity || "")}`;
    };
    title.textContent = name();
    const remove = document.createElement("button");
    remove.className = "pwm-flow-btn";
    remove.textContent = "✕";
    remove.title = t.remove;
    remove.addEventListener("click", () => {
      list.splice(i, 1);
      onChange(list);
      rerender();
    });
    head.append(title, remove);
    box.appendChild(head);
    container.appendChild(box);
    makeForm(box, PWM_HEADER_STATE_SCHEMA, item, t.labels, (v) => {
      const next = pwmFlowClean(v);
      if (!next.colorize) delete next.colorize;
      list[i] = next;
      item = next;
      title.textContent = name();
      onChange(list);
    });
  });
  const add = document.createElement("button");
  add.className = "pwm-flow-add";
  add.textContent = t.add;
  add.addEventListener("click", () => {
    list.push({ entity: "" });
    onChange(list);
    rerender();
  });
  container.appendChild(add);
}

function pwmFieldDomain(field) {
  return field.type === "sensor" ? "sensor" : field.type;
}

class PwMngtBaseCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._built = false;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._built) {
      this._build();
      this._built = true;
    }
    this._update();
  }

  getCardSize() {
    return 1 + (this.fields ? this.fields.length : 1);
  }

  _build() {
    this.attachShadow({ mode: "open" });

    const style = document.createElement("style");
    style.textContent = PWM_CARD_STYLE;

    const card = document.createElement("ha-card");
    card.header = this.cardTitle || "";

    const content = document.createElement("div");
    content.className = "card-content";

    this._rows = [];
    for (const field of this.fields || []) {
      const row = this._buildRow(field);
      content.appendChild(row.rowEl);
      if (field.advice) {
        row.adviceEl = document.createElement("div");
        row.adviceEl.className = "pwm-advice pwm-hidden";
        content.appendChild(row.adviceEl);
      }
      this._rows.push(row);
    }

    card.appendChild(content);
    if (this.settingsDevice) {
      card.appendChild(this._buildSettingsLink());
    }
    this.shadowRoot.append(style, card);
  }

  _configTexts() {
    const language = String(
      (this._hass.locale && this._hass.locale.language) || this._hass.language || "en"
    ).split("-")[0];
    return PWM_CONFIG_CARD_TEXTS[language] || PWM_CONFIG_CARD_TEXTS.en;
  }

  /**
   * Issue #242: the line under "PV battery price difference" -- what
   * data/price_difference_advice.py advises; tapping it shows what each
   * value gives a month against the current one.
   */
  _updateAdvice(row) {
    const entityId = pwmFindEntityId(this._hass, "pv", "sensor", "price_difference_advice");
    const state = entityId ? this._hass.states[entityId] : undefined;
    if (state === row.adviceState) return;
    row.adviceState = state;
    const t = this._configTexts();
    const a = state ? state.attributes : {};
    const table = a.table || [];
    const number = (value, digits) => Number(value).toFixed(digits).replace(".", t.decimal);
    const missing = Number(a.days_needed) - Number(a.days);
    let text = null;
    if (a.status === "ok") text = t.adviceOk(number(a.current, 2));
    else if (a.status === "change") text = t.adviceChange(number(a.recommended, 2));
    // Before the first calculation the number of days isn't known.
    else if (a.status === "collecting" && Number(a.days) > 0 && missing > 0) text = t.adviceCollecting(missing);
    row.adviceEl.classList.toggle("pwm-hidden", !text);
    row.rowEl.classList.toggle("pwm-has-advice", !!text);
    const wasOpen = !!row.adviceEl.querySelector("details[open]");
    row.adviceEl.textContent = "";
    if (!text) return;
    if (a.status === "collecting" || !table.length) {
      row.adviceEl.textContent = text;
      return;
    }

    const details = document.createElement("details");
    details.open = wasOpen;
    const summary = document.createElement("summary");
    summary.className = a.status;
    summary.textContent = text;
    const now = table.reduce((best, item) =>
      Math.abs(item.value - a.current) < Math.abs(best.value - a.current) ? item : best
    );
    const signed = (value, digits, unit) =>
      `${value > 0 ? "+" : ""}${number(value, digits).replace(/^-(0([.,]0+)?)$/, "$1")}${unit}`;
    const tableEl = document.createElement("table");
    const addRow = (tag, cells, className) => {
      const tr = document.createElement("tr");
      tr.className = className;
      for (const cell of cells) {
        const el = document.createElement(tag);
        el.textContent = cell;
        tr.appendChild(el);
      }
      tableEl.appendChild(tr);
    };
    addRow("th", [t.adviceValue, t.adviceSaved, t.adviceKwh, t.adviceCycles], "");
    for (const item of table) {
      const isNow = item === now;
      const good = item.value >= a.good_from && item.value <= a.good_to;
      addRow(
        "td",
        [
          isNow ? `${number(item.value, 2)} (${t.adviceNow})` : number(item.value, 2),
          signed(item.saved - now.saved, 0, " kr"),
          signed(item.kwh - now.kwh, 0, " kWh"),
          signed(item.cycles - now.cycles, 1, ""),
        ],
        `${good ? "good" : ""} ${isNow ? "now" : ""}`
      );
    }
    const note = document.createElement("div");
    note.textContent = t.adviceNote(a.days);
    details.append(summary, tableEl, note);
    row.adviceEl.appendChild(details);
  }

  _buildSettingsLink() {
    const texts = this._configTexts();

    // Hidden until _resolveEntityIds() has found the device.
    this._settingsLinkEl = document.createElement("div");
    this._settingsLinkEl.className = "pwm-settings-link pwm-hidden";
    const linkEl = document.createElement("a");
    const iconEl = document.createElement("ha-icon");
    iconEl.icon = "mdi:cog";
    const textEl = document.createElement("span");
    textEl.textContent = texts.allSettings;
    linkEl.append(iconEl, textEl);
    linkEl.addEventListener("click", (event) => {
      // A plain href would reload the whole frontend.
      event.preventDefault();
      const path = linkEl.getAttribute("href");
      if (path) pwmNavigate(path);
    });
    this._settingsLinkEl.appendChild(linkEl);
    return this._settingsLinkEl;
  }

  _buildRow(field) {
    const rowEl = document.createElement("div");
    rowEl.className = "pwm-row";

    const labelEl = document.createElement("div");
    labelEl.className = "pwm-row-label";
    if (field.icon) {
      const iconEl = document.createElement("ha-icon");
      iconEl.icon = field.icon;
      labelEl.appendChild(iconEl);
    }
    const labelText = document.createElement("span");
    labelText.textContent = field.label;
    if (field.hint) {
      const hintEl = document.createElement("span");
      hintEl.className = "pwm-row-hint";
      hintEl.textContent = field.hint;
      labelText.appendChild(hintEl);
    }
    labelEl.appendChild(labelText);

    const controlWrap = document.createElement("div");
    controlWrap.className = "pwm-row-control";

    // row.entityId/gateEntityId are filled in (and refreshed whenever the
    // registries change) by _resolveEntityIds(); the listeners below read
    // row.entityId at call time.
    const row = { rowEl, controlEl: null, entityId: undefined, gateEntityId: undefined };

    let controlEl;
    if (field.type === "sensor") {
      controlEl = document.createElement("span");
      controlEl.className = "pwm-row-value";
    } else if (field.type === "select") {
      controlEl = document.createElement("select");
      controlEl.addEventListener("change", () => {
        if (!row.entityId) return;
        this._hass.callService("select", "select_option", {
          entity_id: row.entityId,
          option: controlEl.value,
        });
      });
    } else if (field.type === "number") {
      controlEl = document.createElement("input");
      controlEl.type = "number";
      controlEl.addEventListener("change", () => {
        if (!row.entityId) return;
        this._hass.callService("number", "set_value", {
          entity_id: row.entityId,
          value: Number(controlEl.value),
        });
      });
    } else {
      // "text"
      controlEl = document.createElement("input");
      controlEl.type = "text";
      controlEl.addEventListener("change", () => {
        if (!row.entityId) return;
        this._hass.callService("text", "set_value", {
          entity_id: row.entityId,
          value: controlEl.value,
        });
      });
    }
    controlWrap.appendChild(controlEl);

    rowEl.append(labelEl, controlWrap);
    row.controlEl = controlEl;
    return row;
  }

  /**
   * Map every field to its current entity_id via pwmFindEntityId(). Only
   * redone when Home Assistant hands us a new entity or device registry
   * (hass.entities / hass.devices are replaced, not mutated, on change),
   * so a rename is picked up without scanning the registry on every
   * state update.
   */
  _resolveEntityIds() {
    if (
      this._resolvedEntities === this._hass.entities &&
      this._resolvedDevices === this._hass.devices
    ) {
      return;
    }
    this._resolvedEntities = this._hass.entities;
    this._resolvedDevices = this._hass.devices;
    (this.fields || []).forEach((field, index) => {
      const row = this._rows[index];
      row.entityId = pwmFindEntityId(this._hass, field.device, pwmFieldDomain(field), field.key);
      row.gateEntityId = field.hideUnless
        ? pwmFindEntityId(this._hass, field.hideUnless.device, "select", field.hideUnless.key)
        : undefined;
    });
    if (this._settingsLinkEl) {
      const deviceId = pwmFindDeviceId(this._hass, this.settingsDevice);
      const linkEl = this._settingsLinkEl.firstChild;
      if (deviceId) {
        linkEl.setAttribute("href", `/config/devices/device/${deviceId}`);
      } else {
        linkEl.removeAttribute("href");
      }
      this._settingsLinkEl.classList.toggle("pwm-hidden", !deviceId);
    }
  }

  _update() {
    this._resolveEntityIds();
    (this.fields || []).forEach((field, index) => {
      const row = this._rows[index];

      // Visibility, for fields that only apply given another entity's
      // current value (e.g. the Easee-only identification field).
      let visible = true;
      if (field.hideUnless) {
        const gate = row.gateEntityId ? this._hass.states[row.gateEntityId] : undefined;
        visible = !!gate && gate.state === field.hideUnless.equals;
      }
      row.rowEl.classList.toggle("pwm-hidden", !visible);
      if (row.adviceEl) this._updateAdvice(row);

      const state = row.entityId ? this._hass.states[row.entityId] : undefined;
      if (!state) {
        return; // Entity not available yet -- leave the control as-is.
      }

      const isBeingEdited = document.activeElement === row.controlEl;

      if (field.type === "sensor") {
        const unit = state.attributes.unit_of_measurement;
        row.controlEl.textContent = unit ? `${state.state} ${unit}` : state.state;
      } else if (field.type === "select") {
        const options = state.attributes.options || [];
        const currentOptions = Array.from(row.controlEl.options).map((o) => o.value);
        if (currentOptions.join("|") !== options.join("|")) {
          row.controlEl.innerHTML = "";
          for (const option of options) {
            const optionEl = document.createElement("option");
            optionEl.value = option;
            // "guest" among the cars' names (#206) is a translated state.
            optionEl.textContent =
              option === "guest" && typeof this._hass.formatEntityState === "function"
                ? this._hass.formatEntityState(state, option)
                : option;
            row.controlEl.appendChild(optionEl);
          }
        }
        if (!isBeingEdited) {
          row.controlEl.value = state.state;
        }
      } else {
        if (field.type === "number") {
          if (state.attributes.min !== undefined) row.controlEl.min = state.attributes.min;
          if (state.attributes.max !== undefined) row.controlEl.max = state.attributes.max;
          if (state.attributes.step !== undefined) row.controlEl.step = state.attributes.step;
        }
        if (!isBeingEdited) {
          row.controlEl.value = state.state;
        }
      }
    });
  }
}

/** Builds one charger-device field descriptor for a given charger id. */
function chargerField(charger, type, key, label, icon, extra) {
  return Object.assign(
    {
      device: charger,
      key,
      label,
      icon,
      type,
    },
    extra || {}
  );
}

class PwMChargerCard extends PwMngtBaseCard {
  setConfig(config) {
    if (!config || !config.charger) {
      throw new Error("pwm-charger-card: set 'charger' to e.g. 'charger1' or 'charger2'");
    }
    const charger = config.charger;
    const chargerNumber = charger.replace("charger", "");
    this.cardTitle = config.title || `Charger ${chargerNumber}`;
    this.settingsDevice = charger;

    this.fields = [
      // Km per kWh, the daily limit and the period are the car's (#206).
      chargerField(charger, "select", "car", "Car", "mdi:car-electric"),
      chargerField(charger, "select", "standard_car", "Standard car", "mdi:car-cog"),
      chargerField(
        charger,
        "select",
        "defer_surplus_charging",
        "Defer surplus charging",
        "mdi:solar-power"
      ),
      chargerField(charger, "select", "charger_max_load", "Charger max load", "mdi:current-ac"),
      chargerField(charger, "select", "pv_max_price", "Solar charging max sale price", "mdi:cash-lock"),
      // Not charger-specific -- this is the shared PwM PV device's battery
      // SoC sensor (see PwM_PV_MIRROR_SENSORS in sensor.py), shown here
      // read-only since it's informational context for charging decisions,
      // same placement as "Batteri tilstand" on the old Ladeboks dashboard.
      {
        device: "pv",
        key: "battery_soc",
        label: "Battery SoC",
        icon: "mdi:battery",
        type: "sensor",
      },
      // "Charger identification (Easee serial number)" is left off: nothing
      // reads it -- PwMngt finds the charger through its HA device (#192).
    ];
    super.setConfig(config);
  }

  // Called by Home Assistant when this card type is picked from the "Add
  // Card" list without going into YAML mode -- gives it a working default
  // instead of erroring on a missing 'charger'.
  static getStubConfig(hass) {
    return { charger: pwmChargerIds(hass)[0] || "charger1" };
  }

  // Called by Home Assistant to get a small visual editor for this card's
  // config, shown in the card's edit panel instead of raw YAML. See
  // PwMChargerCardEditor below.
  static getConfigElement() {
    return document.createElement("pwm-charger-card-editor");
  }
}
pwmDefine("pwm-charger-card", PwMChargerCard);

/**
 * Visual editor for pwm-charger-card: a single "Charger" dropdown, listing
 * every charger device this PwMngt install currently has (discovered via
 * hass.devices, matching on a "pwmngt" device identifier of the form
 * "charger<N>" -- never the device name, which the user can rename) -- so
 * adding a future charger in devices.py needs no change here. Home Assistant wires this up automatically because of
 * PwMChargerCard.getConfigElement() above; it just needs to implement
 * setConfig()/set hass() and fire a "config-changed" event on changes.
 * See https://developers.home-assistant.io/docs/frontend/custom-ui/custom-card/#configuration-editor
 */
class PwMChargerCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  _chargerOptions() {
    const ids = pwmChargerIds(this._hass);
    return ids.length ? ids : ["charger1"];
  }

  _render() {
    const options = this._chargerOptions();
    const currentValue = (this._config && this._config.charger) || options[0];

    if (!this._built) {
      this.innerHTML = `
        <div style="padding: 12px 16px;">
          <label style="display: block; font-size: 13px; font-weight: 500; margin-bottom: 4px; color: var(--primary-text-color);">
            Charger
          </label>
          <select style="padding: 6px 8px; min-width: 160px; font: inherit;"></select>
        </div>
      `;
      this._selectEl = this.querySelector("select");
      this._selectEl.addEventListener("change", () => {
        const newConfig = Object.assign({}, this._config, { charger: this._selectEl.value });
        this._config = newConfig;
        this.dispatchEvent(
          new CustomEvent("config-changed", {
            detail: { config: newConfig },
            bubbles: true,
            composed: true,
          })
        );
      });
      this._built = true;
    }

    const currentOptionValues = Array.from(this._selectEl.options).map((o) => o.value);
    if (currentOptionValues.join("|") !== options.join("|")) {
      this._selectEl.innerHTML = "";
      for (const option of options) {
        const optionEl = document.createElement("option");
        optionEl.value = option;
        optionEl.textContent = option;
        this._selectEl.appendChild(optionEl);
      }
    }
    this._selectEl.value = currentValue;
  }
}
pwmDefine("pwm-charger-card-editor", PwMChargerCardEditor);

class PwMHubCard extends PwMngtBaseCard {
  setConfig(config) {
    this.cardTitle = (config && config.title) || "Power Management Configuration";
    // Issue #192: the EV settings shared by all chargers live on PwM EV.
    this.settingsDevice = "ev";
    this.fields = [
      { device: "ev", key: "charger1_type", label: "Charger1 type", icon: "mdi:ev-station", type: "select" },
      { device: "ev", key: "charger2_type", label: "Charger2 type", icon: "mdi:ev-station", type: "select" },
      {
        device: "ev", key: "charger_priority",
        label: "Charger priority",
        icon: "mdi:sort-numeric-ascending",
        type: "select",
      },
      {
        device: "ev", key: "minimum_solar_power_to_charge",
        label: "Minimum solar power to charge (%)",
        icon: "mdi:solar-power",
        type: "select",
      },
      {
        device: "ev", key: "buffer_minimum_soc",
        label: "Buffer minimum SoC",
        icon: "mdi:battery-arrow-down",
        type: "select",
      },
      {
        device: "ev", key: "buffer_maximum_soc",
        label: "Buffer maximum SoC",
        icon: "mdi:battery-arrow-up",
        type: "select",
      },
      {
        device: "ev", key: "chargers_max_load_combined",
        label: "Chargers max load (Combined)",
        icon: "mdi:fuse",
        type: "select",
      },
    ];
    super.setConfig(config || {});
  }
}
pwmDefine("pwm-hub-card", PwMHubCard);

class PwMElectricityCard extends PwMngtBaseCard {
  setConfig(config) {
    this.cardTitle = (config && config.title) || "Electricity";
    this.settingsDevice = "hub";
    this.fields = [
      {
        device: "hub", key: "billing_period",
        label: "Billing period",
        icon: "mdi:calendar-month",
        type: "select",
      },
      {
        device: "hub", key: "electricity_tax",
        label: "Electricity tax",
        icon: "mdi:receipt-text",
        type: "select",
      },
      // Note: "Electricity pricing model" / "Fixed price agreement" /
      // "Spot price surcharge" used to be here -- retired, since
      // the spot electricity price sensor below now covers this (mirrors
      // whatever product is configured in the Stromligning integration).
      {
        device: "hub", key: "tariff_fuse_size",
        label: "Tariff fuse size (Ampere)",
        icon: "mdi:fuse",
        type: "select",
      },
      // Read-only: live-mirrors sensor.stromligning_current_price_vat_2
      // (see PwM_HUB_MIRROR_SENSORS in sensor.py). Not editable.
      {
        device: "hub", key: "spot_electricity_price",
        label: "Electricity price (incl. VAT)",
        icon: "mdi:cash",
        type: "sensor",
      },
    ];
    super.setConfig(config || {});
  }
}
pwmDefine("pwm-electricity-card", PwMElectricityCard);

class PwMPvCard extends PwMngtBaseCard {
  setConfig(config) {
    this.cardTitle = (config && config.title) || "Solar PV Plant";
    this.settingsDevice = "pv";
    this.fields = [
      {
        device: "pv", key: "battery_size",
        label: "Battery size (kWh)",
        icon: "mdi:home-battery",
        type: "select",
      },
      {
        device: "pv", key: "battery_min_soc",
        label: "Battery minimum SoC (%)",
        hint: "Only used in PwMngt's calculations - does not change the battery's discharge limit in the inverter",
        icon: "mdi:battery-10",
        type: "select",
      },
      {
        device: "pv", key: "history_period_days",
        label: "History period (days)",
        icon: "mdi:history",
        type: "select",
      },
      {
        device: "pv", key: "solar_inverter_max_ac_kw",
        label: "Solar inverter max AC output (kW)",
        icon: "mdi:solar-power",
        type: "select",
      },
      {
        device: "pv", key: "pv_battery_price_difference",
        advice: true,
        label: "PV battery price difference",
        icon: "mdi:currency-usd",
        type: "select",
      },
      {
        device: "pv", key: "pv_battery_sell_price_difference",
        label: "PV battery sell price difference",
        icon: "mdi:cash-plus",
        type: "select",
      },
      {
        device: "pv", key: "pv_battery_always_charge_price",
        label: "Always charge battery below price",
        icon: "mdi:battery-charging-100",
        type: "select",
      },
      {
        device: "pv", key: "battery_max_charge_effect",
        label: "Battery max charge effect (W)",
        icon: "mdi:lightning-bolt",
        type: "select",
      },
      {
        device: "pv", key: "battery_target_end_time",
        label: "Battery target end time",
        icon: "mdi:battery-clock",
        type: "select",
      },
    ];
    super.setConfig(config || {});
  }
}
pwmDefine("pwm-pv-card", PwMPvCard);

/**
 * Card texts. Entity states are shown through hass.formatEntityState()
 * (strings.json / translations/*.json), but these sentences are the card's
 * own -- the frontend only loads an integration's entity translations, so
 * they live here, picked by the user's HA language (English fallback).
 */
const PWM_BATTERY_TEXTS = {
  en: {
    title: "House battery control",
    manual: "Automation and battery hold are off - manual charging only",
    // Issue #92: level is the charge power ("11.3 kW"), or "75% power"
    // while Battery max charge effect isn't known (see _chargeLevel()).
    charging: (level) => `Battery is charging at ${level}`,
    autoControls: "Tonight's charge is controlled by the automation",
    manualCharging: (level) => `Manual charge at ${level}`,
    manualRuns: (target) => `Runs until ${target}% SoC or until stopped`,
    reducedByFuse: (level) => `Reduced from ${level} because of the main fuse - goes up again when there is room`,
    pausedByFuse: (level) => `Manual charge at ${level} paused because of the main fuse`,
    kw: (value) => `${pwmKwText(value, ".")} kW`,
    pctPower: (pct) => `${pct}% power`,
    status: {
      yes_today: "Battery charges today in these hours",
      yes_tomorrow: "Battery charges tomorrow in these hours",
      no_price: "Battery is not charged tonight, no hour tomorrow is expensive enough",
      no_surplus: "Battery is not charged tonight, PV surplus tomorrow",
      no_charge_needed: "Battery is not charged tonight, no charge needed",
      no_deferred: "Charging postponed one day",
      no_manual: "Battery is not charged tonight - chosen manually",
      not_calculated: "Waiting for electricity prices (after 14)",
      not_calculated_recheck: "Not calculated yet - calculated at the next full hour",
    },
    skippedHours: "Red = skipped by the automation - the later hours are enough to reach the target",
    extendedHours: "Dashed = extra hour outside the plan, because the target couldn't be reached in the planned hours",
    todayHours: "Orange = charges this evening (today)",
    unusedHours: "Grey = not used, the target was already reached",
    chargeNotResponding: "The battery doesn't respond to the charge command - check the inverter",
    balancing: "Battery at 100% - charging on slowly while the cells balance",
    chargeRetry: (n, max) => `The battery didn't charge - command sent again (attempt ${n} of ${max})`,
    lastChargeDone: (time, target) =>
      `Tonight's charge finished at ${time}${target !== null ? ` - target ${target}% reached` : ""}`,
    lastChargeStopped: (time) => `Tonight's charge stopped at ${time} - the target wasn't reached`,
    planEnded: (time, target, soc) =>
      `The charge plan ended at ${time}${soc !== null ? ` at ${soc}%` : ""} - the target of ${target}% wasn't reached`,
    kwh: (value) => `${value.toFixed(1)} kWh`,
    partialCharge: (pct, target, kwh) =>
      `Charges to ${pct}% from the grid - tomorrow's PV (${kwh} surplus expected) fills it up to the target of ${target}%`,
    fullCharge: (pct, kwh) =>
      `Charges all the way to ${pct}% from the grid - tomorrow's PV surplus is only ${kwh}`,
    fullChargeNoSurplus: (pct) => `Charges all the way to ${pct}% from the grid - no PV surplus expected tomorrow`,
    chargeTo: (pct) => `Charges to ${pct}% from the grid`,
    surplusCovers: (target, kwh) =>
      `Tomorrow's PV surplus (${kwh}, cautious estimate) covers the target of ${target}%`,
    chargeCovers: (pct, hours) => `Charges to ${pct}% from the grid - enough for ${hours}`,
    chargeWithPvCovers: (pct, kwh, hours) =>
      `Charges to ${pct}% from the grid - together with tomorrow's PV (${kwh} surplus expected) it lasts until ${hours}`,
    // Issue #214: the part of the charge kept for an evening above the average.
    eveningExtra: (pct) => `Of this ${pct}% extra, in case the evening uses more than usual`,
    dayHours: (kwh, hours, reserve, floor, after) =>
      floor < reserve
        ? `Of which about ${kwh} for the daytime hours ${hours} - down to ${floor}% before the sun refills ${reserve}% for the evening` +
          (after ? `, at ${after} down to ${reserve}%` : "")
        : `Of which about ${kwh} for the daytime hours ${hours} - the battery keeps ${reserve}% for the evening`,
    dayPlanToday: (hours, reserve) =>
      `Today the battery covers the house at ${hours} - down to ${reserve}%, the rest is kept for the evening`,
    dayPlanFromToday: "Worked out from today's prices and what the battery's grid power cost",
    saleTonight: (kwh, hours, profit, pvKwh) =>
      `Plus about ${kwh} for selling at ${hours}` +
      (pvKwh ? ` (${pvKwh} of it tomorrow's PV)` : "") +
      ` - expected profit about ${profit} kr`,
    saleToday: (hours) => `Today the battery sells at ${hours}`,
    saleKept: (kwh, hours) => `Today's sale at ${hours} keeps about ${kwh} in the battery`,
    saleKeptNote: (sale, charge) =>
      `The sale earns ${sale} kr/kWh, but the energy saves tonight's charge at ${charge} kr/kWh - with the losses the difference is below the sale threshold`,
    pvDirect: (kwh, hours, price) =>
      `Tomorrow's PV at ${hours} (about ${kwh}) is sold straight to the grid - it sells for at least ${price} kr, more than the night charge costs`,
    pvRelease: (hours, floor) => `Today the battery uses solar power at ${hours} - down to ${floor}%`,
    pvReleaseNote: (kwh, instead) => `About ${kwh} that would otherwise be used at ${instead}`,
    gridRelease: (hours, floor) => `Today the battery uses its spare energy at ${hours} - down to ${floor}%`,
    gridKept: (kwh) =>
      `The battery has about ${kwh} to spare, kept for later - today's remaining hours aren't dearer`,
    pvKept: (kwh) =>
      `Solar power above the evening reserve (about ${kwh}) is kept for later - today's remaining hours aren't dearer`,
    pvNight: (hours) => `${hours} tonight`,
    and: " and ",
    sellingNow: "The battery is selling to the grid now",
    pvFills: (target) => `Tomorrow's PV is expected to fill it up to the target of ${target}%`,
    decimal: ".",
    notHigher: (price) =>
      `Not charged higher - only hours priced above ${price} kr/kWh (charge price + price difference) are worth charging for`,
    // The words in notHigher that open the "PV battery price difference" setting.
    priceDifferenceLink: "price difference",
    // Issue #242: a better price difference.
    adviceSaveTitle: "You can save more with the battery",
    adviceSpareTitle: "You can spare the battery",
    adviceSet: (value, current) => `Set the price difference to ${value} kr instead of ${current} kr.`,
    adviceSaves: (kr) => `It would have given about ${kr} kr more a month.`,
    adviceMoreKwh: (kwh, cycles) =>
      `About ${kwh} kWh more goes through the battery a month - equal to ${cycles} extra full charges.`,
    adviceLessKwh: (kwh, cycles) =>
      `About ${kwh} kWh less goes through the battery a month - equal to ${cycles} fewer full charges.`,
    adviceCosts: (kr) => `It costs about ${kr} kr a month.`,
    adviceCostsNothing: "It costs nothing in savings.",
    adviceChange: "Change price difference",
    adviceIgnore: "Ignore",
    surplusCoversWorth: (hours, kwh) =>
      `Tomorrow's PV surplus (${kwh}, cautious estimate) covers ${hours}, the hours tonight's charge would cover`,
    manualTitle: "Manual battery control",
    // Issue #112: the title while the manual buttons are unlocked.
    manualActiveTitle: "Manual control active",
    // Issue #110: the title while the manual buttons are locked and the
    // automation runs.
    autoTitle: "Automatic operation active",
    stop: "Stop charging",
    postpone: "Postpone charging 1 day",
    cancelPostpone: "Cancel postponement",
    disableAuto: "Disable automatic charging",
    enableAuto: "Enable automatic charging",
    unlockHold: "🔒 Unlock manual control - hold 2 s",
    holdHint: "Hold the button for 2 seconds",
    // Issue #117: the always-shown buttons are held for 2 s too.
    holdLabel: (text) => `${text} - hold 2 s`,
    relock: "🔓 Lock",
    relockToAuto: "🔒 Lock and go back to automatic operation",
    // Issue #112: one "Charge now" with power and target SoC.
    chargeNowButton: "Charge now",
    chargePower: (level) => `Power: ${level}`,
    chargeUntil: (pct) => `Charge to: ${pct}%`,
    startCharge: "Start charging",
    soc: "Battery SoC",
    missing: "PwMngt battery entities not found - is the Solar PV Plant set up?",
    // Issue #105: the night's charge target, chosen by hand.
    manualChosen: (pct) => `Chosen manually: charges to ${pct}% tonight`,
    manualNone: "Chosen manually: no grid charge tonight",
    autoWould: (pct) =>
      pct > 0
        ? `The automation would charge to ${pct}% - it takes over again tomorrow`
        : "The automation wouldn't charge - it takes over again tomorrow",
    editTonight: "Choose tonight's charge",
    // Tomorrow is a dark day: the automation charges up to 100 %.
    darkDay: "Very little sun tomorrow - so up to 100% instead of 95%",
    tenants: (pct, kwh, expected, source) =>
      `Of this for the tenants: ${pct}% (${kwh}) - they are expected to use ${expected} tomorrow (${source})`,
    tenantsSource: {
      profile: "their weekday profile",
      preliminary: "preliminary, from what is measured so far",
      fallback: "a reserve of 10 points until they are measured",
    },
    tenantsLeftOut: "The tenants are left out of tonight's plan - their use looks too large; check Main meter power",
    // Issue #141 -- not "fullCharge", which is the decision text above.
    fullChargeCheap: (soc, price) =>
      soc >= 100
        ? `The charge hours cost only ${price} kr/kWh on average - so the battery is charged all the way up`
        : `The charge hours cost only ${price} kr/kWh on average - so charged to ${soc}%, with room for tomorrow's sun up to 100%`,
    editorNone: "No grid charge",
    editorAuto: (label) => `Automatic: ${label}`,
    // Issue #160: a manual target is planned without the automation's sale.
    editorNoSale: (kwh, hours, profit) =>
      `The automation's plan sells ${kwh} at ${hours} (approx. ${profit} kr) - with your own charge level nothing is sold`,
    noSaleTitle: "The sale is dropped",
    noSaleText: (kwh, hours, profit, chosen) =>
      `The automation's plan sells ${kwh} at ${hours} for approx. ${profit} kr. With your own charge level (${chosen}) nothing is sold. Use it anyway?`,
    noSaleConfirm: (chosen) => `Yes, use ${chosen}`,
    noSaleBack: "Back",
    quickNone: "No charge",
    quickAuto: (label) => `Automatic (${label})`,
    quickFull: (pct) => `Full (${pct}%)`,
    useTonight: "Save and use tonight",
    resetAuto: "Reset to automatic",
    close: "Cancel",
  },
  da: {
    title: "Hus batteri styring",
    manual: "Automatik og batterilås slået fra - kun manuel ladning",
    charging: (level) => `Batteri lader nu med ${level}`,
    autoControls: "Nattens ladning styres af automatikken",
    manualCharging: (level) => `Manuel ladning med ${level}`,
    manualRuns: (target) => `Kører til ${target} % SoC, eller til den afbrydes`,
    reducedByFuse: (level) => `Sænket fra ${level} pga. hovedsikring - går op igen, når der er plads`,
    pausedByFuse: (level) => `Manuel ladning med ${level} sat på pause pga. hovedsikring`,
    kw: (value) => `${pwmKwText(value, ",")} kW`,
    pctPower: (pct) => `${pct} % effekt`,
    status: {
      yes_today: "Batteri lades i dag i disse timer",
      yes_tomorrow: "Batteri lades i morgen i disse timer",
      no_price: "Batteri lades ikke i nat, ingen time i morgen er dyr nok",
      no_surplus: "Batteri lades ikke i nat, PV-overskud i morgen",
      no_charge_needed: "Batteri lades ikke i nat, intet ladebehov",
      no_deferred: "Ladning udskudt 1 dag",
      no_manual: "Batteri lades ikke i nat - valgt manuelt",
      not_calculated: "Afventer elpriser (efter 14)",
      not_calculated_recheck: "Ikke beregnet endnu - beregnes ved næste hele time",
    },
    skippedHours: "Rød = sprunget over af automatikken - de senere timer er nok til at nå target",
    extendedHours: "Stiplet = ekstra time uden for planen, fordi target ikke kunne nås i de planlagte timer",
    todayHours: "Orange = lader i aften (i dag)",
    unusedHours: "Grå = ikke brugt, target var allerede nået",
    chargeNotResponding: "Batteriet reagerer ikke på ladekommandoen - tjek inverteren",
    balancing: "Batteriet er på 100 % - lader roligt videre, mens cellerne balanceres",
    chargeRetry: (n, max) => `Batteriet ladede ikke - kommandoen sendt igen (forsøg ${n} af ${max})`,
    lastChargeDone: (time, target) =>
      `Nattens ladning færdig kl. ${time}${target !== null ? ` - target ${target} % nået` : ""}`,
    lastChargeStopped: (time) => `Nattens ladning stoppet kl. ${time} - target blev ikke nået`,
    planEnded: (time, target, soc) =>
      `Ladeplanen sluttede kl. ${time}${soc !== null ? ` ved ${soc} %` : ""} - target ${target} % blev ikke nået`,
    kwh: (value) => `${value.toFixed(1).replace(".", ",")} kWh`,
    partialCharge: (pct, target, kwh) =>
      `Lades til ${pct} % fra nettet - solen i morgen (forventet ${kwh} overskud) fylder op til target ${target} %`,
    fullCharge: (pct, kwh) =>
      `Lades helt til ${pct} % fra nettet - forventet sol-overskud i morgen kun ${kwh}`,
    fullChargeNoSurplus: (pct) => `Lades helt til ${pct} % fra nettet - intet sol-overskud forventet i morgen`,
    chargeTo: (pct) => `Lades til ${pct} % fra nettet`,
    surplusCovers: (target, kwh) =>
      `Forventet sol-overskud i morgen (${kwh}, forsigtigt skøn) dækker target ${target} %`,
    chargeCovers: (pct, hours) => `Lades til ${pct} % fra nettet - nok til kl. ${hours}`,
    chargeWithPvCovers: (pct, kwh, hours) =>
      `Lades til ${pct} % fra nettet - sammen med solen i morgen (forventet ${kwh} overskud) rækker det til kl. ${hours}`,
    eveningExtra: (pct) => `Heraf ${pct} % ekstra, hvis aftenen bruger mere end normalt`,
    dayHours: (kwh, hours, reserve, floor, after) =>
      floor < reserve
        ? `Heraf ca. ${kwh} til dagtimerne kl. ${hours} - ned til ${floor} %, før solen fylder op til ${reserve} % til aftenen` +
          (after ? `, kl. ${after} ned til ${reserve} %` : "")
        : `Heraf ca. ${kwh} til dagtimerne kl. ${hours} - batteriet gemmer ${reserve} % til aftenen`,
    dayPlanToday: (hours, reserve) =>
      `I dag dækker batteriet huset kl. ${hours} - ned til ${reserve} %, resten gemmes til aftenen`,
    dayPlanFromToday: "Beregnet ud fra dagens priser og hvad netstrømmen i batteriet kostede",
    saleTonight: (kwh, hours, profit, pvKwh) =>
      `Plus ca. ${kwh} til salg kl. ${hours}` +
      (pvKwh ? ` (heraf ${pvKwh} fra solen i morgen)` : "") +
      ` - forventet gevinst ca. ${profit} kr`,
    saleToday: (hours) => `I dag sælger batteriet kl. ${hours}`,
    saleKept: (kwh, hours) => `Salget kl. ${hours} i dag beholder ca. ${kwh} i batteriet`,
    saleKeptNote: (sale, charge) =>
      `Salget giver ${sale} kr/kWh, men strømmen sparer nattens ladning til ${charge} kr/kWh - med tabet er forskellen under salgstærsklen`,
    pvDirect: (kwh, hours, price) =>
      `Solen i morgen kl. ${hours} (ca. ${kwh}) sælges direkte til nettet - den sælges for mindst ${price} kr, mere end nattens ladning koster`,
    pvRelease: (hours, floor) => `I dag bruger batteriet solstrøm kl. ${hours} - ned til ${floor} %`,
    pvReleaseNote: (kwh, instead) => `Ca. ${kwh}, der ellers skulle bruges kl. ${instead}`,
    gridRelease: (hours, floor) => `I dag bruger batteriet strøm, det har til overs, kl. ${hours} - ned til ${floor} %`,
    gridKept: (kwh) =>
      `Batteriet har ca. ${kwh} til overs, som gemmes til senere - dagens resterende timer er ikke dyrere`,
    pvKept: (kwh) =>
      `Solstrøm over aftenreserven (ca. ${kwh}) gemmes til senere - dagens resterende timer er ikke dyrere`,
    pvNight: (hours) => `${hours} i nat`,
    and: " og ",
    sellingNow: "Batteriet sælger til nettet nu",
    pvFills: (target) => `Solen i morgen forventes at fylde op til target ${target} %`,
    decimal: ",",
    notHigher: (price) =>
      `Lades ikke højere - kun timer med pris over ${price} kr/kWh (ladepris + prisforskel) er værd at lade til`,
    priceDifferenceLink: "prisforskel",
    adviceSaveTitle: "Du kan spare mere med batteriet",
    adviceSpareTitle: "Du kan skåne batteriet",
    adviceSet: (value, current) => `Sæt prisforskellen til ${value} kr i stedet for ${current} kr.`,
    adviceSaves: (kr) => `Det havde givet ca. ${kr} kr mere om måneden.`,
    adviceMoreKwh: (kwh, cycles) =>
      `Der kommer ca. ${kwh} kWh mere gennem batteriet om måneden - svarende til ${cycles} ekstra fulde opladninger.`,
    adviceLessKwh: (kwh, cycles) =>
      `Der kommer ca. ${kwh} kWh mindre gennem batteriet om måneden - svarende til ${cycles} færre fulde opladninger.`,
    adviceCosts: (kr) => `Det koster ca. ${kr} kr om måneden.`,
    adviceCostsNothing: "Det koster ikke noget i besparelse.",
    adviceChange: "Ret prisforskel",
    adviceIgnore: "Ignorér",
    surplusCoversWorth: (hours, kwh) =>
      `Forventet sol-overskud i morgen (${kwh}, forsigtigt skøn) dækker kl. ${hours}, de timer natladningen skulle dække`,
    manualTitle: "Manuel betjening af batteri",
    // Issue #112: overskriften, mens de manuelle knapper er låst op.
    manualActiveTitle: "Manuel betjening aktiv",
    // Issue #110: overskriften, mens de manuelle knapper er låst og
    // automatikken kører.
    autoTitle: "Automatisk drift aktiv",
    stop: "Afbryd ladning",
    postpone: "Udskyd ladning 1 dag",
    cancelPostpone: "Annuller udskydning",
    disableAuto: "Deaktiver automatisk ladning",
    enableAuto: "Aktiver automatisk ladning",
    unlockHold: "🔒 Lås op for manuel betjening - hold 2 sek.",
    holdHint: "Hold knappen inde i 2 sekunder",
    // Issue #117: de altid synlige knapper holdes også i 2 sek.
    holdLabel: (text) => `${text} - hold 2 sek.`,
    relock: "🔓 Lås",
    relockToAuto: "🔒 Lås og gå tilbage til automatisk drift",
    // Issue #112: én "Lad nu" med effekt og target-SoC.
    chargeNowButton: "Lad nu",
    chargePower: (level) => `Effekt: ${level}`,
    chargeUntil: (pct) => `Lad til: ${pct} %`,
    startCharge: "Start ladning",
    soc: "Batteri SoC",
    missing: "PwMngt's batteri-entities blev ikke fundet - er Solar PV Plant sat op?",
    // Issue #105: nattens ladeprocent, valgt manuelt.
    manualChosen: (pct) => `Valgt manuelt: lades til ${pct} % i nat`,
    manualNone: "Valgt manuelt: ingen netladning i nat",
    autoWould: (pct) =>
      pct > 0
        ? `Automatikken ville lade til ${pct} % - den tager over igen i morgen`
        : "Automatikken ville ikke lade - den tager over igen i morgen",
    editTonight: "Vælg nattens ladning",
    // I morgen er en mørk dag: automatikken lader op til 100 %.
    darkDay: "Meget lidt sol i morgen - derfor op til 100 % i stedet for 95 %",
    tenants: (pct, kwh, expected, source) =>
      `Heraf til lejerne: ${pct} % (${kwh}) - de forventes at bruge ${expected} i morgen (${source})`,
    tenantsSource: {
      profile: "efter deres ugeprofil",
      preliminary: "foreløbigt, ud fra det, der er målt indtil nu",
      fallback: "en reserve på 10 point, til de er målt",
    },
    tenantsLeftOut: "Lejerne er ikke med i nattens plan - deres forbrug ser for stort ud; tjek Main meter power",
    fullChargeCheap: (soc, price) =>
      soc >= 100
        ? `Ladetimerne koster i snit kun ${price} kr/kWh - derfor lades batteriet helt op`
        : `Ladetimerne koster i snit kun ${price} kr/kWh - derfor lades til ${soc} %, med plads til morgendagens sol op til 100 %`,
    editorNone: "Ingen netladning",
    editorAuto: (label) => `Automatik: ${label}`,
    // Issue #160: en egen ladeprocent planlægges uden automatikkens salg.
    editorNoSale: (kwh, hours, profit) =>
      `Automatikkens plan sælger ${kwh} kl. ${hours} (ca. ${profit} kr) - med din egen ladeprocent sælges der ikke`,
    noSaleTitle: "Salget forsvinder",
    noSaleText: (kwh, hours, profit, chosen) =>
      `Automatikkens plan sælger ${kwh} kl. ${hours} for ca. ${profit} kr. Med din egen ladeprocent (${chosen}) sælges der ikke. Vil du bruge den alligevel?`,
    noSaleConfirm: (chosen) => `Ja, brug ${chosen}`,
    noSaleBack: "Tilbage",
    quickNone: "Ingen ladning",
    quickAuto: (label) => `Automatik (${label})`,
    quickFull: (pct) => `Fuld (${pct} %)`,
    useTonight: "Gem og brug i nat",
    resetAuto: "Nulstil til automatik",
    close: "Afbryd",
  },
};

// True 14:00-22:59: "not_calculated" then only waits for the hourly
// recheck (data/battery_charge_decision.py, on the hour 14:00-23:30), not
// for tomorrow's prices.
function pwmBatteryRecheckHours() {
  const hour = new Date().getHours();
  return hour >= 14 && hour < 23;
}

// Banner colour per battery_charge_status (data/battery_charge_decision.py).
const PWM_BATTERY_STATUS_TONE = {
  yes_today: "ok",
  yes_tomorrow: "ok",
  no_price: "bad",
  no_surplus: "bad",
  no_charge_needed: "info",
  no_deferred: "warn",
  no_manual: "warn",
  not_calculated: "bad",
};

// Issue #105: the statuses of a decided coming night -- its charge target
// can be chosen by hand.
const PWM_BATTERY_COMING_NIGHT_STATUSES = [
  "yes_tomorrow",
  "no_price",
  "no_surplus",
  "no_charge_needed",
  "no_deferred",
  "no_manual",
];

/** The local date as YYYY-MM-DD (as battery_charge_decision.py writes it). */
function pwmLocalDate(date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(
    date.getDate()
  ).padStart(2, "0")}`;
}

// Issue #110: how long "Manual control" is held, and how long the
// guarded buttons stay visible.
const PWM_MANUAL_HOLD_MS = 2000;
const PWM_MANUAL_UNLOCK_MS = 60000;

/** Issue #92: kW with one decimal (none when whole), e.g. 11.3 / 15. */
function pwmKwText(kw, separator) {
  const rounded = Math.round(kw * 10) / 10;
  const text = Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
  return text.replace(".", separator);
}

const PWM_BATTERY_CARD_STYLE = `
  ha-card {
    padding: 16px;
  }
  .pwm-group {
    background: var(--secondary-background-color);
    border: 1px solid var(--divider-color);
    border-radius: 12px;
    padding: 10px;
    margin-bottom: 10px;
  }
  .pwm-group:last-child,
  .pwm-group > :last-child {
    margin-bottom: 0;
  }
  .pwm-group .pwm-section-title {
    margin-top: 0;
  }
  /* The buttons sit on the group's own background -- set them apart. */
  .pwm-group .pwm-buttons button {
    background: color-mix(in srgb, var(--primary-text-color) 6%, var(--secondary-background-color));
  }
  .pwm-banner {
    padding: 12px;
    border-radius: 8px;
    margin-bottom: 8px;
    color: var(--text-primary-color, #fff);
    font-size: 17px;
    font-weight: 500;
    text-align: center;
  }
  .pwm-banner.ok { background: var(--success-color, #43a047); }
  .pwm-banner.bad { background: var(--error-color, #db4437); }
  .pwm-banner.warn { background: var(--warning-color, #ffa600); }
  .pwm-banner.info { background: var(--info-color, #039be5); }
  /* A banner's own explanation sits inside it, so it can't be read as
     belonging to the next banner (Claus, 2026-11-20). */
  .pwm-banner-note {
    margin-top: 8px;
    padding-top: 8px;
    border-top: 1px solid color-mix(in srgb, currentColor 35%, transparent);
    font-size: 14px;
    font-weight: 400;
    opacity: 0.9;
  }
  .pwm-note {
    font-size: 15px;
    color: var(--secondary-text-color);
    margin: -2px 0 8px;
    text-align: center;
  }
  /* Issue #242: another price difference suits the installation better. */
  .pwm-advice-box {
    border: 1px solid var(--info-color, #039be5);
    border-radius: 8px;
    padding: 12px;
    font-size: 14px;
    color: var(--primary-text-color);
  }
  .pwm-advice-title {
    font-size: 16px;
    font-weight: 500;
    margin-bottom: 4px;
  }
  .pwm-advice-box .pwm-buttons {
    margin-top: 10px;
  }
  /* Issue #160: what a manual target gives up must be seen. */
  .pwm-note.pwm-note-warn {
    color: var(--warning-color, #ffa600);
    font-weight: 600;
  }
  .pwm-hours {
    display: grid;
    grid-template-columns: repeat(6, 1fr);
    gap: 6px;
    margin-bottom: 12px;
  }
  .pwm-hour {
    padding: 10px 0;
    border-radius: 8px;
    text-align: center;
    font-size: 13px;
    background: var(--success-color, #43a047);
    color: var(--text-primary-color, #fff);
  }
  .pwm-hour.skipped {
    background: var(--error-color, #db4437);
  }
  .pwm-hour.unused {
    background: var(--disabled-color, #9e9e9e);
  }
  /* Issue #168: today's charge hours, before tonight's plan. */
  .pwm-hour.today {
    background: var(--warning-color, #ffa600);
  }
  .pwm-hour.extended {
    outline: 2px dashed var(--text-primary-color, #fff);
    outline-offset: -4px;
  }
  .pwm-section-title {
    font-size: 16px;
    font-weight: 500;
    margin: 12px 0 8px;
    color: var(--primary-text-color);
  }
  .pwm-buttons {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 8px;
  }
  .pwm-buttons button {
    font: inherit;
    font-size: 14px;
    padding: 12px 8px;
    border-radius: 8px;
    border: 1px solid var(--divider-color);
    background: var(--secondary-background-color);
    color: var(--primary-text-color);
    cursor: pointer;
  }
  .pwm-buttons button:hover {
    border-color: var(--primary-color);
  }
  .pwm-soc {
    margin-top: 12px;
  }
  .pwm-soc-label {
    display: flex;
    justify-content: space-between;
    font-size: 14px;
    margin-bottom: 4px;
    color: var(--primary-text-color);
  }
  .pwm-soc-bar {
    height: 10px;
    border-radius: 5px;
    background: var(--divider-color);
    overflow: hidden;
  }
  .pwm-soc-fill {
    height: 100%;
    background: var(--success-color, #43a047);
  }
  .pwm-warning {
    color: var(--error-color);
    font-size: 13px;
  }
  /* Percentages in banners and notes stand out (Claus, 2026-11-15). */
  .pwm-pct {
    font-weight: 700;
    font-size: 1.12em;
    /* "47 %" must not break between the number and the sign. */
    white-space: nowrap;
  }
  .pwm-note .pwm-pct {
    color: var(--primary-text-color);
  }
  /* Issue #105: the night's charge target opens its editor. */
  .pwm-pct-edit {
    cursor: pointer;
    text-decoration: underline dotted;
    text-underline-offset: 3px;
    white-space: nowrap;
  }
  .pwm-pct-edit ha-icon,
  .pwm-edit-line ha-icon {
    --mdc-icon-size: 16px;
    margin-left: 3px;
    vertical-align: -2px;
  }
  .pwm-edit-line {
    cursor: pointer;
  }
  .pwm-text-link {
    color: var(--primary-color);
    text-decoration: underline dotted;
    text-underline-offset: 3px;
    cursor: pointer;
  }
  .pwm-edit-line:hover {
    filter: brightness(1.08);
  }
  .pwm-edit-link {
    display: block;
    margin: 0 auto 8px;
    font: inherit;
    font-size: 14px;
    padding: 6px 12px;
    border-radius: 8px;
    border: 1px solid var(--divider-color);
    background: transparent;
    color: var(--primary-color);
    cursor: pointer;
  }
  .pwm-editor {
    border-top: 1px solid var(--divider-color);
    margin-top: 8px;
    padding-top: 10px;
  }
  .pwm-editor + .pwm-buttons {
    margin-top: 8px;
  }
  .pwm-editor-row {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 8px;
  }
  .pwm-editor-row input[type="range"] {
    flex: 1;
    min-width: 0;
    accent-color: var(--primary-color);
  }
  .pwm-editor-row button {
    font: inherit;
    font-size: 18px;
    width: 40px;
    height: 40px;
    border-radius: 8px;
    border: 1px solid var(--divider-color);
    background: color-mix(in srgb, var(--primary-text-color) 6%, var(--secondary-background-color));
    color: var(--primary-text-color);
    cursor: pointer;
  }
  .pwm-editor-value.pwm-editor-label {
    min-width: 140px;
    font-size: 16px;
  }
  .pwm-group .pwm-buttons button.active {
    border-color: var(--primary-color);
  }
  .pwm-editor-value {
    min-width: 76px;
    text-align: right;
    font-size: 20px;
    font-weight: 500;
    color: var(--primary-text-color);
  }
  .pwm-editor-quick {
    grid-template-columns: repeat(3, 1fr);
    margin-bottom: 8px;
  }
  .pwm-editor-actions {
    display: flex;
  }
  .pwm-editor-actions button {
    flex: 2;
  }
  .pwm-editor-actions button:last-child {
    flex: 1;
  }
  .pwm-group .pwm-buttons button.primary {
    background: var(--primary-color);
    color: var(--text-primary-color, #fff);
    border-color: var(--primary-color);
  }
  /* Issue #110: "Manual control" is held for 2 s to show the buttons. */
  .pwm-buttons .pwm-wide {
    grid-column: 1 / -1;
  }
  .pwm-buttons button.pwm-hold {
    position: relative;
    overflow: hidden;
    touch-action: pan-y;
    user-select: none;
    -webkit-user-select: none;
    -webkit-touch-callout: none;
  }
  .pwm-hold-fill {
    position: absolute;
    inset: 0 auto 0 0;
    width: 0;
    background: var(--primary-color);
    opacity: 0.3;
    pointer-events: none;
  }
  .pwm-hold.holding .pwm-hold-fill {
    width: 100%;
    transition: width ${PWM_MANUAL_HOLD_MS}ms linear;
  }
  .pwm-hold-label {
    position: relative;
  }
`;

/**
 * House battery control -- a port of Claus's Node-RED dashboard card "Hus
 * batteri styring" / "Manuel betjening af batteri" (issue #16):
 *
 * | Node-RED                                  | PwMngt (device "pv")            |
 * |-------------------------------------------|---------------------------------|
 * | select.pv_batteri_styring                 | select battery_command          |
 * | select.pv_battery_mode (Auto/Manuel)      | select battery_mode             |
 * | sensor.pv_battery_charge (+ hour0..23)    | sensor battery_charge_status (+ hour_0..23) |
 * | button.pv_battery_udskyd                  | button postpone_battery_charge  |
 * | sensor.batteri_soc                        | sensor battery_soc              |
 *
 * Differences from the Node-RED card, agreed with Claus 2026-11-01:
 * - "Stop charging" is only offered while a charge_now_* command is
 *   active. Under hold_min_soc/block_charging the hold or the sell decision
 *   would just set its own command again.
 * - battery_mode "manual" also pauses the battery hold in PwMngt (Node-RED
 *   never read pv_battery_mode), so the banner says so.
 * - Issue #110: "Charge now", "Postpone" and "Disable automatic charging"
 *   are hidden until "Manual control" has been held for 2 s, and lock
 *   again after one use or 60 s. Stop / cancel postponement / enable
 *   automatic are always shown -- they lead back to normal operation.
 * - A "Charge now" from the card is a manual charge (issue #17): the
 *   automation can't override it, only the main fuse can lower or pause it
 *   (battery_command's manual_charge attribute holds the chosen level), and
 *   the card says so. It runs until 100 % SoC or "Stop charging".
 * - Shows the two statuses the Node-RED card had no banner for
 *   (no_charge_needed, no_deferred).
 */
class PwMBatteryCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._signature = undefined;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
    }
    this._resolveEntityIds();
    // Issue #105: leave the night editor alone while it is open -- a
    // re-render would reset the slider under the user's finger. Same for
    // the "Manual control" button while it is being held (#110).
    if (this._editing() || this._holding) return;
    const signature = this._stateSignature();
    if (signature === this._signature) return;
    this._signature = signature;
    this._render();
  }

  getCardSize() {
    return 8;
  }

  _texts() {
    const language = (this._hass.locale && this._hass.locale.language) || this._hass.language || "en";
    return PWM_BATTERY_TEXTS[String(language).split("-")[0]] || PWM_BATTERY_TEXTS.en;
  }

  /** Same registry-change caching as PwMngtBaseCard._resolveEntityIds(). */
  _resolveEntityIds() {
    if (
      this._resolvedEntities === this._hass.entities &&
      this._resolvedDevices === this._hass.devices
    ) {
      return;
    }
    this._resolvedEntities = this._hass.entities;
    this._resolvedDevices = this._hass.devices;
    this._ids = {
      command: pwmFindEntityId(this._hass, "pv", "select", "battery_command"),
      mode: pwmFindEntityId(this._hass, "pv", "select", "battery_mode"),
      status: pwmFindEntityId(this._hass, "pv", "sensor", "battery_charge_status"),
      postpone: pwmFindEntityId(this._hass, "pv", "button", "postpone_battery_charge"),
      soc: pwmFindEntityId(this._hass, "pv", "sensor", "battery_soc"),
      target: pwmFindEntityId(this._hass, "pv", "sensor", "battery_nightly_target"),
      size: pwmFindEntityId(this._hass, "pv", "select", "battery_size"),
      // Issue #92: what the charge_now_* percentages are a share of.
      maxCharge: pwmFindEntityId(this._hass, "pv", "select", "battery_max_charge_effect"),
      // Issues #59/#61: today's day plan (day_plan_* attributes).
      data: pwmFindEntityId(this._hass, "pv", "sensor", "battery_data"),
      // Issue #105: the night editor's lowest value (= no grid charge).
      minSoc: pwmFindEntityId(this._hass, "pv", "select", "battery_min_soc"),
      // The price difference the night charge is weighed with -- opened
      // from the "not charged higher" line.
      priceDifference: pwmFindEntityId(this._hass, "pv", "select", "pv_battery_price_difference"),
      // Issue #242: what the price difference is advised to be.
      advice: pwmFindEntityId(this._hass, "pv", "sensor", "price_difference_advice"),
    };
    this._signature = undefined;
  }

  _state(name) {
    const entityId = this._ids[name];
    return entityId ? this._hass.states[entityId] : undefined;
  }

  /**
   * Issue #92: a charge_now_* level as power -- pct of Battery max charge
   * effect (W) in kW, as battery_charge_level.py reads it; "75 % effekt"
   * while that isn't known. A percentage read as a SoC to charge to.
   */
  _chargeLevel(t, pct) {
    const state = this._state("maxCharge");
    const maxW = state ? Number(state.state) : NaN;
    if (!Number.isFinite(maxW) || maxW <= 0) return t.pctPower(pct);
    return t.kw((maxW * pct) / 100 / 1000);
  }

  /** Only re-render when something the card shows has changed. */
  _stateSignature() {
    const parts = ["command", "mode", "status", "soc", "target", "maxCharge", "minSoc"].map((name) => {
      const state = this._state(name);
      return state ? `${state.state}|${JSON.stringify(state.attributes)}` : "-";
    });
    // Only the day plan from battery_data -- its other attributes change
    // with every SoC point.
    const data = this._state("data");
    parts.push(
      data
        ? JSON.stringify([
            data.attributes.day_plan_hours,
            data.attributes.day_plan_reserve,
            data.attributes.day_plan_floors,
            data.attributes.day_plan_source,
            data.attributes.sale_hours,
            data.attributes.selling,
            // Issue #71.
            data.attributes.pv_release_hours,
            data.attributes.pv_release_floor,
            data.attributes.pv_release_extra_kwh,
            data.attributes.pv_release_grid_extra_kwh,
            data.attributes.pv_release_grid_kwh,
            data.attributes.pv_release_with_tomorrow,
          ])
        : "-"
    );
    const advice = this._state("advice");
    parts.push(
      advice
        ? JSON.stringify([
            advice.attributes.status,
            advice.attributes.ignored,
            advice.attributes.current,
            advice.attributes.recommended,
            advice.attributes.extra_saved_month,
            advice.attributes.extra_kwh_month,
          ])
        : "-"
    );
    parts.push(this._texts().title, pwmBatteryRecheckHours(), new Date().getHours());
    return parts.join("#");
  }

  _render() {
    const t = this._texts();
    const command = this._state("command");
    const mode = this._state("mode");
    const status = this._state("status");

    const root = this.shadowRoot;
    root.innerHTML = "";
    const style = document.createElement("style");
    style.textContent = PWM_BATTERY_CARD_STYLE;
    const card = document.createElement("ha-card");
    card.header = this._config.title || t.title;
    const content = document.createElement("div");
    content.className = "card-content";
    card.appendChild(content);
    root.append(style, card);

    if (!command || !mode || !status) {
      const warning = document.createElement("div");
      warning.className = "pwm-warning";
      warning.textContent = t.missing;
      content.appendChild(warning);
      return;
    }

    const isAuto = mode.state === "auto";
    const chargeMatch = /^charge_now_(\d+)$/.exec(command.state);
    const chargingPct = chargeMatch ? Number(chargeMatch[1]) : null;
    const manualMatch = /^charge_now_(\d+)$/.exec(command.attributes.manual_charge || "");
    const manualPct = manualMatch ? Number(manualMatch[1]) : null;
    const planned = status.state === "yes_today" || status.state === "yes_tomorrow";

    // The card's four parts, each in its own rounded group: the status, the
    // night charge, today's plan and the manual control. Empty groups are
    // left out.
    const statusGroup = this._group();
    const nightGroup = this._group();
    const todayGroup = this._group();
    const manualGroup = this._group();

    // Issue #37: the charge watchdog -- the battery didn't follow a charge
    // command.
    const watchdog = status.attributes.charge_watchdog;
    if (watchdog && watchdog.failed) {
      statusGroup.appendChild(this._banner("bad", t.chargeNotResponding));
    } else if (watchdog && watchdog.retries > 0) {
      statusGroup.appendChild(this._note(t.chargeRetry(watchdog.retries, watchdog.max_retries)));
    }
    // Issue #218: the charge to 100 % isn't done when SoC shows 100.
    if (watchdog && watchdog.balancing) statusGroup.appendChild(this._note(t.balancing));

    // Banners -- same order and conditions as the Node-RED card.
    let statusBanner = null;
    if (!isAuto) {
      statusGroup.appendChild(this._banner("bad", t.manual));
    } else if (chargingPct === null && this._planEnded(status) !== null) {
      // Issue #103: today's planned hours are over but the target wasn't
      // reached -- the plan stays "yes_today" until 16:55 (battery_data
      // still uses it for the day), so say it has ended.
      const end = this._planEnded(status);
      const target = Math.round(Number(status.attributes.charge_target));
      // Issue #139: the SoC when the plan ended (Battery charge status keeps
      // it on the hour) -- not now's, after the day plan has used of it.
      const endSoc = status.attributes.plan_end_soc;
      const soc = Number.isFinite(Number(endSoc)) && endSoc !== null ? Math.round(Number(endSoc)) : null;
      statusGroup.appendChild(
        this._banner("warn", t.planEnded(`${String(end).padStart(2, "0")}:00`, target, soc))
      );
    } else if ((chargingPct === null || !planned) && !this._manualNight(status)) {
      // Issue #105: a manual choice has its own banner below.
      const key =
        status.state === "not_calculated" && pwmBatteryRecheckHours()
          ? "not_calculated_recheck"
          : status.state;
      const text = t.status[key];
      if (text) {
        statusBanner = this._banner(PWM_BATTERY_STATUS_TONE[status.state], text);
        statusGroup.appendChild(statusBanner);
      }
    }
    // Issue #43: what the decision is based on, and how far tonight's
    // charge goes (a partial charge leaves the rest to tomorrow's PV).
    if (isAuto) {
      // Issue #105: the night's charge target can be chosen by hand --
      // tapping its percentage opens the editor, or, when the night isn't
      // charged, tapping the "not charged tonight" line.
      const editable = this._nightEditable(status);
      const manual = this._manualNight(status);
      let editAttached = false;
      if (manual) {
        const banner = this._banner(
          "warn",
          manual.target > manual.minSoc ? t.manualChosen(Math.round(manual.target)) : t.manualNone
        );
        if (editable) editAttached = this._attachEditChip(banner) || this._attachEditLine(banner);
        statusGroup.appendChild(banner);
        statusGroup.appendChild(this._note(t.autoWould(Math.round(manual.auto))));
      } else {
        this._decisionText(t, status).forEach((decision, index) => {
          const note = this._note(decision);
          // Only a planned charge's first line starts with the charge
          // target -- a "not charged" reason can name the nightly target.
          if (editable && planned && index === 0) editAttached = this._attachEditChip(note);
          this._linkText(note, t.priceDifferenceLink, this._ids.priceDifference);
          statusGroup.appendChild(note);
        });
        // Issue #141: charged full (room left for tomorrow's sun) -- cheap.
        if (planned && status.attributes.full_charge) {
          const price = Number(status.attributes.full_charge_price);
          const soc = Math.round(Number(status.attributes.full_charge_soc));
          statusGroup.appendChild(this._note(t.fullChargeCheap(soc, price.toFixed(2).replace(".", t.decimal))));
        } else if (planned && Number(status.attributes.charge_ceiling) === 100 && Number(status.attributes.charge_target) > 95) {
          statusGroup.appendChild(this._note(t.darkDay));
        }
        // Issue #187: how much of tonight's charge is for the tenants.
        const tenantsNote = this._tenantsNote(t, status, planned);
        if (tenantsNote) statusGroup.appendChild(tenantsNote);
      }
      if (editable && !editAttached && statusBanner) {
        editAttached = this._attachEditLine(statusBanner);
      }
      if (editable && !editAttached && !(this._editor && this._editor.open)) {
        const link = this._button(t.editTonight, () => this._openEditor(status));
        link.className = "pwm-edit-link";
        statusGroup.appendChild(link);
      }
      if (editable && this._editor && this._editor.open) {
        statusGroup.appendChild(this._nightEditor(t, status, manual));
      }
    }
    const advice = this._priceAdvice(t);
    if (advice) statusGroup.appendChild(advice);

    if (manualPct !== null) {
      if (chargingPct === null) {
        statusGroup.appendChild(this._banner("warn", t.pausedByFuse(this._chargeLevel(t, manualPct))));
      } else {
        statusGroup.appendChild(this._banner("ok", t.manualCharging(this._chargeLevel(t, chargingPct))));
      }
      statusGroup.appendChild(
        this._note(chargingPct !== null && chargingPct < manualPct ? t.reducedByFuse(this._chargeLevel(t, manualPct)) : t.manualRuns(Math.round(this._manualChargeTarget())))
      );
    } else if (chargingPct !== null) {
      statusGroup.appendChild(this._banner("ok", t.charging(this._chargeLevel(t, chargingPct))));
      if (isAuto && status.state === "yes_today") {
        statusGroup.appendChild(this._note(t.autoControls));
      }
    }

    // Tonight's cheap hours (battery_charge_status' hour_N attributes),
    // plus the night plan's marks (issue #24): a skipped planned hour is
    // red, an unplanned hour charged in after the plan is added.
    if (isAuto && planned) {
      const plannedHours = [];
      for (let hour = 0; hour < 24; hour++) {
        if (status.attributes[`hour_${hour}`] === true) plannedHours.push(hour);
      }
      this._hourTiles(
        nightGroup,
        t,
        plannedHours,
        status.attributes.skipped_hours || [],
        status.attributes.extended_hours || [],
        null,
        this._todayChargeHours(status),
        status.attributes.today_skipped_hours || []
      );
    }

    // How tonight's plan ended, until a new decision is made (issue #24).
    const lastCharge = status.attributes.last_charge;
    if (isAuto && !planned && lastCharge && lastCharge.finished) {
      const finished = new Date(lastCharge.finished);
      const time = `${String(finished.getHours()).padStart(2, "0")}:${String(
        finished.getMinutes()).padStart(2, "0")}`;
      const target = Number.isFinite(Number(lastCharge.target)) && lastCharge.target !== null
        ? Math.round(Number(lastCharge.target)) : null;
      nightGroup.appendChild(
        lastCharge.target_reached
          ? this._banner("ok", t.lastChargeDone(time, target))
          : this._banner("warn", t.lastChargeStopped(time))
      );
      this._hourTiles(
        nightGroup,
        t,
        lastCharge.hours || [],
        lastCharge.skipped_hours || [],
        lastCharge.extended_hours || [],
        lastCharge.target_reached ? finished.getHours() : null
      );
    }

    // Issues #59/#61: today's day plan, while hours of it are still ahead.
    const dayPlan = this._dayPlanToday();
    if (isAuto && dayPlan) {
      todayGroup.appendChild(
        this._banner(
          "ok",
          t.dayPlanToday(pwmHourRanges(dayPlan.hours), dayPlan.reserve),
          dayPlan.source === "today" ? t.dayPlanFromToday : null
        )
      );
    }
    // Issue #71: the PV energy above the evening reserve -- used in
    // today's dearest hours, or why it is kept.
    if (isAuto) {
      for (const node of this._pvReleaseToday(t)) todayGroup.appendChild(node);
    }
    // Issue #64: selling now, or today's sale hours while some are left.
    const sale = this._saleToday();
    if (isAuto && sale) {
      todayGroup.appendChild(
        this._banner("ok", sale.selling ? t.sellingNow : t.saleToday(pwmHourRanges(sale.hours)))
      );
    }
    // Issue #183: what today's sale keeps, once tomorrow's prices showed
    // the night charge it saves costs more than the sale earns.
    const kept = this._saleKeptToday(status);
    if (isAuto && kept) {
      todayGroup.appendChild(
        this._banner(
          "ok",
          t.saleKept(t.kwh(kept.kwh), pwmHourRanges(kept.hours)),
          t.saleKeptNote(
            kept.salePrice.toFixed(2).replace(".", t.decimal),
            kept.chargePrice.toFixed(2).replace(".", t.decimal)
          )
        )
      );
    }

    // Manual control.
    const title = document.createElement("div");
    title.className = "pwm-section-title";
    // Issue #110: while locked with the automation running, say so.
    // Issue #112: unlocked, the manual control is active.
    title.textContent = this._isUnlocked() ? t.manualActiveTitle : isAuto ? t.autoTitle : t.manualTitle;
    manualGroup.appendChild(title);

    // Issue #110: the buttons that take over from the automation sit
    // behind a 2 s hold on "Manual control", so they can't be hit by
    // accident (e.g. while scrolling on a phone). The ones that lead back
    // to normal operation are always shown.
    const buttons = document.createElement("div");
    buttons.className = "pwm-buttons";
    const postponeButton = () =>
      this._hass.callService("button", "press", { entity_id: this._ids.postpone });
    const deferred = status.state === "no_deferred";
    // Issue #117: they are held for 2 s too, so a stray tap can't stop a
    // charge -- a short tap shows the hint, as on "Manual control".
    const held = (text, action) => this._holdButton(t.holdLabel(text), t.holdHint, action, false);
    if (chargingPct !== null || manualPct !== null) {
      buttons.appendChild(held(t.stop, () => this._setCommand("internal")));
    }
    if (this._ids.postpone && deferred) {
      buttons.appendChild(held(t.cancelPostpone, postponeButton));
    }
    if (!isAuto) {
      buttons.appendChild(held(t.enableAuto, () => this._setMode("auto")));
    }

    let relock = null;
    if (this._isUnlocked()) {
      // A button that locks again also closes the "Charge now" sliders --
      // the card doesn't redraw while they are open, so the lock would
      // otherwise not show until "Close".
      const guarded = (text, action) =>
        this._button(text, () => {
          action();
          this._chargeEditor = { open: false };
          this._lockManual();
        });
      // Issue #112: one "Charge now" -- it opens the power and target SoC
      // sliders below.
      const chargeNow = this._button(t.chargeNowButton, () => this._toggleChargeEditor(manualPct));
      if (this._chargeEditor && this._chargeEditor.open) chargeNow.classList.add("active");
      buttons.appendChild(chargeNow);
      if (this._ids.postpone && !deferred) {
        buttons.appendChild(guarded(t.postpone, postponeButton));
      }
      if (isAuto) {
        buttons.appendChild(guarded(t.disableAuto, () => this._setMode("manual")));
      }
      relock = guarded(isAuto ? t.relockToAuto : t.relock, () => {});
      relock.className = "pwm-wide";
    } else {
      buttons.appendChild(this._holdButton(t.unlockHold, t.holdHint, () => this._unlockManual()));
    }
    manualGroup.appendChild(buttons);
    // Issue #112: the "Charge now" sliders right under its button, above
    // the lock.
    if (relock && this._chargeEditor && this._chargeEditor.open) {
      manualGroup.appendChild(this._chargeNowEditor(t));
      const lockRow = document.createElement("div");
      lockRow.className = "pwm-buttons";
      lockRow.appendChild(relock);
      manualGroup.appendChild(lockRow);
    } else if (relock) {
      buttons.appendChild(relock);
    }

    // SoC while charging (Node-RED: the gauge under "Lad nu").
    const soc = this._state("soc");
    const socValue = soc ? parseFloat(soc.state) : NaN;
    if ((chargingPct !== null || manualPct !== null) && Number.isFinite(socValue)) {
      const wrap = document.createElement("div");
      wrap.className = "pwm-soc";
      const label = document.createElement("div");
      label.className = "pwm-soc-label";
      const name = document.createElement("span");
      name.textContent = t.soc;
      const value = document.createElement("span");
      value.textContent = `${Math.round(socValue)} %`;
      label.append(name, value);
      const bar = document.createElement("div");
      bar.className = "pwm-soc-bar";
      const fill = document.createElement("div");
      fill.className = "pwm-soc-fill";
      fill.style.width = `${Math.min(Math.max(socValue, 0), 100)}%`;
      bar.appendChild(fill);
      wrap.append(label, bar);
      manualGroup.appendChild(wrap);
    }

    for (const group of [statusGroup, nightGroup, todayGroup, manualGroup]) {
      if (group.childElementCount) content.appendChild(group);
    }
  }

  /**
   * Issue #105: whether the night's charge target can be chosen now --
   * mirrors manual_night() in data/battery_charge_decision.py: the running
   * night (before 06) while its plan stands or was chosen by hand, or the
   * coming night once it has been decided (tomorrow's prices are out after
   * ~13). The action itself refuses anything else.
   */
  _nightEditable(status) {
    const now = new Date();
    const hour = now.getHours();
    if (hour < 6) {
      return status.state === "yes_today" || status.attributes.manual_night === pwmLocalDate(now);
    }
    if (hour < 12) return false;
    return PWM_BATTERY_COMING_NIGHT_STATUSES.includes(status.state);
  }

  /**
   * Issue #105: {target, auto, minSoc} while the night's charge target is
   * chosen by hand, else null.
   */
  _manualNight(status) {
    const a = status.attributes;
    const target = Number(a.manual_target);
    if (a.manual_target === null || a.manual_target === undefined || !Number.isFinite(target) || !a.manual_night) {
      return null;
    }
    return { target, auto: Number(a.auto_charge_target) || 0, minSoc: this._minSoc() };
  }

  _minSoc() {
    const state = this._state("minSoc");
    const value = state ? Number(state.state) : NaN;
    return Number.isFinite(value) ? value : 0;
  }

  /**
   * Issue #160: the sale the automation's plan makes -- {hours, kwh,
   * profit} -- or null when it sells nothing.
   */
  _autoSale(status) {
    const a = status.attributes;
    const manual = this._manualNight(status);
    const hours = manual ? a.auto_sale_hours : a.sale_hours;
    const kwh = Number(manual ? a.auto_sale_kwh : a.sale_kwh);
    const profit = Number(manual ? a.auto_sale_profit : a.sale_profit);
    if (!Array.isArray(hours) || !hours.length || !(kwh > 0) || !Number.isFinite(profit)) return null;
    return { hours, kwh, profit };
  }

  /** What the automation charges to tonight (%), 0 when it doesn't. */
  _autoTarget(status) {
    const manual = this._manualNight(status);
    if (manual) return manual.auto;
    const planned = status.state === "yes_today" || status.state === "yes_tomorrow";
    const target = Number(status.attributes.charge_target);
    return planned && Number.isFinite(target) ? target : 0;
  }

  /** Make the first percentage in el open the editor; false when it has none. */
  _attachEditChip(el) {
    const pct = el.querySelector(".pwm-pct");
    if (!pct) return false;
    pct.classList.add("pwm-pct-edit");
    pct.setAttribute("role", "button");
    pct.tabIndex = 0;
    const icon = document.createElement("ha-icon");
    icon.setAttribute("icon", "mdi:pencil");
    pct.appendChild(icon);
    this._makeEditTrigger(pct);
    return true;
  }

  /** Make the whole line el open the editor, with a pencil after its text. */
  _attachEditLine(el) {
    el.classList.add("pwm-edit-line");
    el.setAttribute("role", "button");
    el.tabIndex = 0;
    const icon = document.createElement("ha-icon");
    icon.setAttribute("icon", "mdi:pencil");
    el.appendChild(icon);
    this._makeEditTrigger(el);
    return true;
  }

  _makeEditTrigger(el) {
    const open = () => this._openEditor(this._state("status"));
    el.addEventListener("click", open);
    el.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        open();
      }
    });
  }

  _openEditor(status) {
    if (this._editor && this._editor.open) {
      this._closeEditor();
      return;
    }
    const manual = this._manualNight(status);
    this._editor = { open: true, value: manual ? manual.target : this._autoTarget(status) };
    this._signature = undefined;
    this._render();
  }

  _closeEditor() {
    this._editor = { open: false, value: null };
    this._signature = undefined;
    this._render();
  }

  /**
   * Issue #105: slider and -/+ (5 % steps, min SoC to 100 %), shortcuts,
   * "Use tonight" and -- while chosen by hand -- "Reset to automatic".
   * At the min SoC (the slider's bottom) it means no grid charge.
   */
  _nightEditor(t, status, manual) {
    const minSoc = this._minSoc();
    const sliderMin = Math.floor(minSoc / 5) * 5;
    // A manual target may always go to 100 % (Claus 2026-11-20).
    const max = 100;
    const auto = this._autoTarget(status);
    // The automation's own value stays exact (54 %); the slider and -/+
    // move in whole 5 % steps from it.
    const clamp = (value) => Math.min(max, Math.max(sliderMin, Math.round(value)));
    const label = (value) => (value <= minSoc ? t.editorNone : `${value} %`);
    let value = clamp(this._editor.value ?? auto);

    const panel = document.createElement("div");
    panel.className = "pwm-editor";

    const row = document.createElement("div");
    row.className = "pwm-editor-row";
    const minus = this._button("−", () => update(Math.ceil(value / 5) * 5 - 5));
    minus.setAttribute("aria-label", "-5 %");
    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = String(sliderMin);
    slider.max = String(max);
    slider.step = "5";
    slider.value = String(value);
    slider.addEventListener("input", () => update(Number(slider.value)));
    const plus = this._button("+", () => update(Math.floor(value / 5) * 5 + 5));
    plus.setAttribute("aria-label", "+5 %");
    const shown = document.createElement("div");
    shown.className = "pwm-editor-value";
    row.append(minus, slider, plus, shown);

    const autoNote = document.createElement("div");
    autoNote.className = "pwm-note";
    autoNote.textContent = auto > minSoc ? t.editorAuto(`${Math.round(auto)} %`) : t.editorAuto(t.editorNone);

    const update = (next) => {
      value = clamp(next);
      this._editor.value = value;
      slider.value = String(value);
      shown.textContent = label(value);
    };
    update(value);

    const quick = document.createElement("div");
    quick.className = "pwm-buttons pwm-editor-quick";
    quick.append(
      this._button(t.quickNone, () => update(sliderMin)),
      this._button(t.quickAuto(auto > minSoc ? `${Math.round(auto)} %` : t.editorNone), () =>
        update(auto > minSoc ? auto : sliderMin)
      ),
      this._button(t.quickFull(max), () => update(max))
    );

    const actions = document.createElement("div");
    actions.className = "pwm-buttons pwm-editor-actions";
    const sale = this._autoSale(status);
    const save = () => this._callNightService("set_night_charge_target", { target: value <= minSoc ? 0 : value });
    // Issue #160: the note alone was overlooked -- a manual target that
    // gives up the automation's sale must be confirmed.
    const use = this._button(t.useTonight, () => (sale ? this._confirmNoSale(t, sale, label(value), save) : save()));
    use.className = "primary";
    actions.appendChild(use);
    if (manual) {
      actions.appendChild(this._button(t.resetAuto, () => this._callNightService("reset_night_charge_target", {})));
    }
    actions.appendChild(this._button(t.close, () => this._closeEditor()));

    panel.append(row, autoNote);
    if (sale) {
      const saleNote = document.createElement("div");
      saleNote.className = "pwm-note pwm-note-warn";
      saleNote.textContent = t.editorNoSale(t.kwh(sale.kwh), pwmHourRanges(sale.hours), Math.round(sale.profit));
      panel.appendChild(saleNote);
    }
    panel.append(quick, actions);
    return panel;
  }

  /** Issue #105/#112: whether one of the card's editors is open. */
  _editing() {
    return Boolean((this._editor && this._editor.open) || (this._chargeEditor && this._chargeEditor.open));
  }

  /** Issue #112: the SoC (%) the running manual charge stops at. */
  _manualChargeTarget() {
    const command = this._state("command");
    const target = command ? Number(command.attributes.manual_charge_target) : NaN;
    return Number.isFinite(target) ? target : 100;
  }

  _toggleChargeEditor(manualPct) {
    if (this._chargeEditor && this._chargeEditor.open) {
      this._closeChargeEditor();
      return;
    }
    this._chargeEditor = {
      open: true,
      // Claus 2026-11-26: 75 % by default, not 100 %.
      power: manualPct !== null ? manualPct : 75,
      soc: manualPct !== null ? this._manualChargeTarget() : 100,
    };
    this._signature = undefined;
    this._render();
  }

  _closeChargeEditor() {
    this._chargeEditor = { open: false };
    this._rerender();
  }

  /**
   * Issue #112: "Charge now" -- power in 25 % steps of Battery max charge
   * effect (shown in kW) and the SoC it stops at, 1 % steps from the min
   * SoC to 100 % (default 100 %).
   */
  _chargeNowEditor(t) {
    const editor = this._chargeEditor;
    const minSoc = Math.max(1, Math.round(this._minSoc()));
    const panel = document.createElement("div");
    panel.className = "pwm-editor";

    const sliderRow = (min, max, step, value, onInput) => {
      const row = document.createElement("div");
      row.className = "pwm-editor-row";
      const slider = document.createElement("input");
      slider.type = "range";
      slider.min = String(min);
      slider.max = String(max);
      slider.step = String(step);
      slider.value = String(value);
      const shown = document.createElement("div");
      shown.className = "pwm-editor-value pwm-editor-label";
      slider.addEventListener("input", () => onInput(Number(slider.value), shown));
      row.append(slider, shown);
      onInput(value, shown);
      return row;
    };

    const power = sliderRow(25, 100, 25, editor.power, (value, shown) => {
      editor.power = value;
      shown.textContent = t.chargePower(this._chargeLevel(t, value));
    });
    editor.soc = Math.min(100, Math.max(minSoc, Math.round(editor.soc)));
    const soc = sliderRow(minSoc, 100, 1, editor.soc, (value, shown) => {
      editor.soc = value;
      shown.textContent = t.chargeUntil(value);
    });

    const actions = document.createElement("div");
    actions.className = "pwm-buttons pwm-editor-actions";
    const start = this._button(t.startCharge, () => {
      this._chargeEditor = { open: false };
      Promise.resolve(
        this._hass.callService("pwmngt", "charge_now", { power: editor.power, target_soc: editor.soc })
      ).catch((err) => window.alert((err && err.message) || String(err)));
      this._lockManual();
    });
    start.className = "primary";
    actions.append(start, this._button(t.close, () => this._closeChargeEditor()));

    panel.append(power, soc, actions);
    return panel;
  }

  /**
   * Issue #160: a modal dialog (on document.body, so a re-render of the
   * card can't remove it) -- "save" runs only on the confirming button.
   */
  _confirmNoSale(t, sale, chosen, save) {
    pwmConfirmDialog(
      t.noSaleTitle,
      t.noSaleText(t.kwh(sale.kwh), pwmHourRanges(sale.hours), Math.round(sale.profit), chosen),
      t.noSaleBack,
      t.noSaleConfirm(chosen),
      save
    );
  }

  _callNightService(service, data) {
    this._editor = { open: false, value: null };
    Promise.resolve(this._hass.callService("pwmngt", service, data)).catch((err) =>
      window.alert((err && err.message) || String(err))
    );
    this._signature = undefined;
    this._render();
  }

  _group() {
    const group = document.createElement("div");
    group.className = "pwm-group";
    return group;
  }

  _banner(tone, text, noteText = null) {
    const banner = document.createElement("div");
    banner.className = `pwm-banner ${tone || "info"}`;
    this._fillWithPercentages(banner, text);
    if (noteText) {
      const note = document.createElement("div");
      note.className = "pwm-banner-note";
      this._fillWithPercentages(note, noteText);
      banner.appendChild(note);
    }
    return banner;
  }

  /**
   * The plan's hour tiles: green planned, red skipped by the night plan
   * (issue #22), dashed for an extra hour outside the plan (#22, #157), grey when the target
   * was already reached before the hour (unusedAfter = the hour it was).
   * todayHours (issues #75/#168) are today's charge hours before tonight's
   * plan, shown first and orange so the tiles read in time order -- red
   * when skipped (todaySkipped, issue #168).
   */
  _hourTiles(content, t, plannedHours, skipped, extended, unusedAfter, todayHours = [], todaySkipped = []) {
    const hours = document.createElement("div");
    hours.className = "pwm-hours";
    for (const hour of todayHours) {
      const tile = document.createElement("div");
      tile.className = `pwm-hour ${todaySkipped.includes(hour) ? "skipped" : "today"}`;
      tile.textContent = `${hour}-${hour + 1}`;
      hours.appendChild(tile);
    }
    let anyUnused = false;
    for (let hour = 0; hour < 24; hour++) {
      const isPlanned = plannedHours.includes(hour);
      if (!isPlanned && !extended.includes(hour)) continue;
      const unused =
        isPlanned && unusedAfter !== null && hour > unusedAfter && hour < 17 && !skipped.includes(hour);
      anyUnused = anyUnused || unused;
      const tile = document.createElement("div");
      tile.className = `pwm-hour${skipped.includes(hour) ? " skipped" : ""}${
        !isPlanned ? " extended" : ""}${unused ? " unused" : ""}`;
      tile.textContent = `${hour}-${hour + 1}`;
      hours.appendChild(tile);
    }
    if (!hours.childElementCount) return;
    content.appendChild(hours);
    if (skipped.length || todaySkipped.some((hour) => todayHours.includes(hour))) {
      content.appendChild(this._note(t.skippedHours));
    }
    if (extended.length) content.appendChild(this._note(t.extendedHours));
    if (todayHours.length) {
      const note = this._note(t.todayHours);
      note.classList.add("pwm-note-warn");
      content.appendChild(note);
    }
    if (anyUnused) content.appendChild(this._note(t.unusedHours));
  }

  /**
   * Issue #43: the charge decision in words -- the charge target tonight
   * (partial or full) against the nightly target, and tomorrow's cautious
   * PV surplus it is based on. Issue #50: and the evening hours worth
   * charging for. Empty when there is nothing to say.
   */
  _decisionText(t, status) {
    const number = (value) =>
      value === null || value === undefined || !Number.isFinite(Number(value)) ? null : Number(value);
    const surplus = number(status.attributes.expected_pv_surplus);
    const chargeTarget = number(status.attributes.charge_target);
    const covered = Array.isArray(status.attributes.covered_hours) ? status.attributes.covered_hours : null;
    const hours = covered && covered.length ? pwmHourRanges(covered) : null;
    const targetState = this._state("target");
    const target = targetState ? number(targetState.state) : null;
    const kwh = surplus === null ? null : t.kwh(Math.max(surplus, 0));
    if (status.state === "yes_today" || status.state === "yes_tomorrow") {
      if (chargeTarget === null) return [];
      const pct = Math.round(chargeTarget);
      const lines = [];
      const dayHours = Array.isArray(status.attributes.day_hours) ? status.attributes.day_hours : [];
      // Issue #181: dearer daytime hours can take the whole battery, so the
      // charge may cover no evening hour at all.
      const coverHours = hours ?? (dayHours.length ? pwmHourRanges(dayHours) : null);
      if (coverHours) {
        // Issue #50: the grid charge covers these hours -- together with
        // tomorrow's expected PV surplus when there is one (#43 takes the
        // surplus off the charge, so the grid share alone is not enough).
        const withPv = surplus !== null && surplus >= 0.05;
        lines.push(withPv ? t.chargeWithPvCovers(pct, kwh, coverHours) : t.chargeCovers(pct, coverHours));
        // Issue #59: and the expensive daytime hours, down to the evening
        // reserve less what the PV surplus refills before it (#70).
        const dayKwh = number(status.attributes.day_kwh);
        const reserve = number(status.attributes.evening_reserve_soc);
        const floor = number(status.attributes.day_floor_soc) ?? reserve;
        if (dayHours.length && dayKwh !== null && reserve !== null) {
          // Issue #163: the hours after the sun keep the whole reserve.
          const floors = Array.isArray(status.attributes.day_floors) ? status.attributes.day_floors : [];
          const after =
            floor < reserve && floors.length === dayHours.length
              ? dayHours.filter((_hour, index) => Number(floors[index]) >= reserve)
              : [];
          lines.push(
            t.dayHours(
              t.kwh(dayKwh),
              pwmHourRanges(dayHours),
              Math.round(reserve),
              Math.round(floor),
              after.length ? pwmHourRanges(after) : null
            )
          );
        }
        // Issue #214: not for a target the user picked (#105), nor when the
        // low price decides it (#141) -- the extra isn't why it charges more.
        const extra = number(status.attributes.evening_extra_soc);
        if (extra && number(status.attributes.manual_target) === null && !status.attributes.full_charge) lines.push(t.eveningExtra(extra));
        // Only when the grid charge plus the PV surplus actually reaches the
        // target -- the evening-only charge usually stops well below it.
        const sizeState = this._state("size");
        const size = sizeState ? number(sizeState.state) : null;
        if (target !== null && chargeTarget < target) {
          const pvPct = withPv && size ? (surplus / size) * 100 : 0;
          const breakEven = number(status.attributes.break_even_price);
          if (chargeTarget + pvPct >= target) {
            lines.push(t.pvFills(Math.round(target)));
          } else if (breakEven !== null) {
            // Why the battery is not charged further: only hours priced at
            // or above the break-even pay the charge price plus the price
            // difference (#50).
            lines.push(t.notHigher(breakEven.toFixed(2).replace(".", t.decimal)));
          }
        }
        this._pushSaleLine(t, status, lines);
        this._pushPvDirectLine(t, status, lines);
        return lines;
      }
      if (target !== null && chargeTarget < target && kwh !== null) {
        lines.push(t.partialCharge(pct, Math.round(target), kwh));
      } else {
        // Below 0.05 kWh the surplus reads "0.0 kWh" -- say "none" instead.
        if (kwh === null) lines.push(t.chargeTo(pct));
        else if (surplus < 0.05 && this._pvDirectKwh(status) === null) lines.push(t.fullChargeNoSurplus(pct));
        else if (surplus < 0.05) lines.push(t.chargeTo(pct));
        else lines.push(t.fullCharge(pct, kwh));
      }
      this._pushSaleLine(t, status, lines);
      this._pushPvDirectLine(t, status, lines);
      return lines;
    }
    if (status.state === "no_surplus" && kwh !== null) {
      if (hours) return [t.surplusCoversWorth(hours, kwh)];
      if (target !== null) return [t.surplusCovers(Math.round(target), kwh)];
    }
    return [];
  }

  /**
   * Issue #103: the hour (0-23) today's charge plan ended at, while it is
   * still "yes_today" with a target -- or null while a planned hour is
   * still ahead or running. A night plan (hours 0-5) can be extended into
   * the night's unplanned hours (#22), so it counts as over only from 06.
   */
  _planEnded(status) {
    if (status.state !== "yes_today") return null;
    if (!Number.isFinite(Number(status.attributes.charge_target))) return null;
    const hours = (status.attributes.extended_hours || []).slice();
    for (let hour = 0; hour < 24; hour++) {
      if (status.attributes[`hour_${hour}`] === true) hours.push(hour);
    }
    if (!hours.length) return null;
    const end = Math.max(...hours) + 1;
    const now = new Date().getHours();
    if (now < end || (end <= 6 && now < 6)) return null;
    return end;
  }

  /**
   * Issue #75: planned hours moved to today's cheaper hours, sorted --
   * all of them while one is still ahead (or running), else [].
   */
  _todayChargeHours(status) {
    const a = status.attributes;
    const today = (Array.isArray(a.today_charge_hours) ? a.today_charge_hours : []).map(Number);
    const now = new Date();
    const date = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(
      now.getDate()).padStart(2, "0")}`;
    if (status.state !== "yes_tomorrow" || a.today_charge_date !== date) return [];
    if (!today.some((hour) => hour >= now.getHours())) return [];
    return today.sort((x, y) => x - y);
  }

  /** Issue #64: the night charge's sale hours, kWh and expected profit. */
  _pushSaleLine(t, status, lines) {
    const hours = Array.isArray(status.attributes.sale_hours) ? status.attributes.sale_hours : [];
    const kwh = Number(status.attributes.sale_kwh);
    const profit = Number(status.attributes.sale_profit);
    if (!hours.length || !Number.isFinite(kwh) || !Number.isFinite(profit)) return;
    // Issue #163: the part of it that is tomorrow's PV.
    const pvKwh = Number(status.attributes.sale_pv_kwh);
    lines.push(
      t.saleTonight(
        t.kwh(kwh),
        pwmHourRanges(hours),
        Math.round(profit),
        Number.isFinite(pvKwh) && pvKwh >= 0.05 ? t.kwh(pvKwh) : null
      )
    );
  }

  /** Issue #174: tomorrow's PV sold straight to the grid (kWh), or null. */
  _pvDirectKwh(status) {
    const kwh = Number(status.attributes.pv_direct_kwh);
    return Number.isFinite(kwh) && kwh >= 0.05 ? kwh : null;
  }

  /**
   * Issue #174: tomorrow's PV in hours that sell dearer than the night
   * charge is sold straight to the grid -- the charge fills its room.
   */
  _pushPvDirectLine(t, status, lines) {
    const kwh = this._pvDirectKwh(status);
    const hours = Array.isArray(status.attributes.pv_direct_hours) ? status.attributes.pv_direct_hours : [];
    const price = Number(status.attributes.pv_direct_price);
    if (kwh === null || !hours.length || !Number.isFinite(price)) return;
    lines.push(t.pvDirect(t.kwh(kwh), pwmHourRanges(hours), price.toFixed(2).replace(".", t.decimal)));
  }

  /**
   * Issue #64: battery_data's sales today -- {hours (all of today's --
   * issue #81: only the remaining ones read as if it starts later),
   * selling} -- or null once they are over.
   */
  _saleToday() {
    const data = this._state("data");
    if (!data) return null;
    const hours = Array.isArray(data.attributes.sale_hours) ? data.attributes.sale_hours : [];
    const now = new Date().getHours();
    const all = hours.map(Number);
    const selling = data.attributes.selling === true;
    if (!all.some((hour) => hour >= now) && !selling) return null;
    return { hours: all, selling };
  }

  /**
   * Issue #187: the share of tonight's charge for the tenants
   * ("Cover tenants from battery"), from Battery charge status's tenants_*
   * -- or null while the switch is off or nothing is planned.
   */
  _tenantsNote(t, status, planned) {
    const a = status.attributes;
    const source = a.tenants_source;
    if (!source) return null;
    if (source === "left_out") return this._note(t.tenantsLeftOut);
    if (!planned || !Number.isFinite(Number(a.tenants_soc)) || a.tenants_soc === null) return null;
    return this._note(
      t.tenants(
        Math.round(Number(a.tenants_soc)),
        t.kwh(Number(a.tenants_kwh) || 0),
        t.kwh(Number(a.tenants_expected_kwh) || 0),
        t.tenantsSource[source] || source
      )
    );
  }

  /**
   * Issue #183: what today's sale keeps in the battery ({kwh, hours,
   * salePrice, chargePrice} -- the prices weighted by kWh), from Battery
   * charge status's sale_kept -- or null when nothing is kept today or the
   * hours are over.
   */
  _saleKeptToday(status) {
    const a = status ? status.attributes : null;
    if (!a || !Array.isArray(a.sale_kept)) return null;
    const now = new Date();
    const date = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(
      now.getDate()).padStart(2, "0")}`;
    if (a.sale_kept_date !== date) return null;
    const entries = a.sale_kept.filter((entry) => entry && Number(entry.kwh) > 0);
    const hours = entries.map((entry) => Number(entry.hour));
    if (!hours.some((hour) => hour >= now.getHours())) return null;
    const kwh = entries.reduce((sum, entry) => sum + Number(entry.kwh), 0);
    const weighted = (key) => entries.reduce((sum, entry) => sum + Number(entry[key]) * Number(entry.kwh), 0) / kwh;
    return { kwh, hours, salePrice: weighted("sale_price"), chargePrice: weighted("charge_price") };
  }

  /**
   * Issue #71: battery_data's plan for the PV energy above the evening
   * reserve -- issue #239: and the grid energy above its own reserve -- as banner/notes -- empty when there is nothing to say.
   */
  _pvReleaseToday(t) {
    const data = this._state("data");
    if (!data) return [];
    const a = data.attributes;
    const now = new Date().getHours();
    if (now >= 17) return [];
    const hours = (Array.isArray(a.pv_release_hours) ? a.pv_release_hours : []).map(Number);
    const nodes = [];
    // Issue #81: all of today's hours while some are left.
    if (hours.some((hour) => hour >= now)) {
      const instead = (Array.isArray(a.pv_release_instead_hours) ? a.pv_release_instead_hours : []).map(Number);
      const evening = instead.filter((hour) => hour >= 12);
      const night = instead.filter((hour) => hour < 12);
      const parts = [];
      if (evening.length) parts.push(pwmHourRanges(evening));
      if (night.length) parts.push(t.pvNight(pwmHourRanges(night)));
      nodes.push(
        this._banner(
          "ok",
          (Number(a.pv_release_grid_kwh) > 0 ? t.gridRelease : t.pvRelease)(pwmHourRanges(hours), Math.round(Number(a.pv_release_floor))),
          t.pvReleaseNote(t.kwh(Number(a.pv_release_kwh) || 0), parts.join(t.and))
        )
      );
    } else if (Number(a.pv_release_extra_kwh) >= 1) {
      nodes.push(this._note(t.pvKept(t.kwh(Number(a.pv_release_extra_kwh)))));
    } else if (!hours.length && Number(a.pv_release_grid_extra_kwh) >= 1) {
      nodes.push(this._note(t.gridKept(t.kwh(Number(a.pv_release_grid_extra_kwh)))));
    } else {
      return [];
    }
    return nodes;
  }

  /**
   * Issues #59/#61: battery_data's plan for today -- {hours (all of
   * today's -- issue #81: only the remaining ones read as if it starts
   * later), reserve, source} -- or null once they are over.
   */
  _dayPlanToday() {
    const data = this._state("data");
    if (!data) return null;
    const hours = Array.isArray(data.attributes.day_plan_hours) ? data.attributes.day_plan_hours : [];
    const now = new Date().getHours();
    const all = hours.map(Number);
    // Issue #163: the floor of the next hour of the plan -- higher once the
    // PV has nothing more to refill before the evening.
    const next = all.filter((hour) => hour >= now).sort((a, b) => a - b)[0];
    const floors = data.attributes.day_plan_floors || {};
    const reserve = Number(floors[next] ?? data.attributes.day_plan_reserve);
    if (next === undefined || !Number.isFinite(reserve)) return null;
    // Issue #155: nothing above the floor to use -- hidden until PV lifts
    // the SoC above it again.
    const socState = this._state("soc");
    const soc = socState ? Number(socState.state) : NaN;
    if (Number.isFinite(soc) && Math.round(soc) <= Math.round(reserve)) return null;
    return { hours: all, reserve: Math.round(reserve), source: data.attributes.day_plan_source };
  }

  _note(text) {
    const note = document.createElement("div");
    note.className = "pwm-note";
    this._fillWithPercentages(note, text);
    return note;
  }

  /**
   * Put text into el with every percentage ("17 %", "59%") in its own
   * .pwm-pct span -- built from text nodes, never innerHTML, as the texts
   * carry values from Home Assistant states.
   */
  _fillWithPercentages(el, text) {
    el.textContent = "";
    String(text)
      .split(/(\d+(?:[.,]\d+)?\s?%)/)
      .forEach((part, index) => {
        if (!part) return;
        if (index % 2) {
          const pct = document.createElement("span");
          pct.className = "pwm-pct";
          pct.textContent = part;
          el.appendChild(pct);
        } else {
          el.appendChild(document.createTextNode(part));
        }
      });
  }

  /**
   * Make the first phrase in el's text nodes a link that opens entityId's
   * more-info dialog (where the setting is changed) -- nothing when the
   * entity isn't found or the phrase isn't there.
   */
  /**
   * Issue #242: the message that another price difference suits the
   * installation better. "Ignore" is kept by PwMngt, so it is gone on every
   * device until the price difference is changed. Null when there is none.
   */
  _priceAdvice(t) {
    const state = this._state("advice");
    const a = state ? state.attributes : {};
    if (a.status !== "change" || a.ignored) return null;
    const price = (value) => Number(value).toFixed(2).replace(".", t.decimal);
    const saved = Math.round(Number(a.extra_saved_month));
    const kwh = Math.round(Math.abs(Number(a.extra_kwh_month)));
    const cycles = Math.abs(Number(a.extra_cycles_month)).toFixed(1).replace(".", t.decimal);
    const more = Number(a.extra_kwh_month) > 0;
    const lines = [t.adviceSet(price(a.recommended), price(a.current))];
    if (more) {
      lines.push(t.adviceSaves(saved), t.adviceMoreKwh(kwh, cycles));
    } else {
      lines.push(t.adviceLessKwh(kwh, cycles));
      lines.push(saved < 0 ? t.adviceCosts(-saved) : t.adviceCostsNothing);
    }
    const box = document.createElement("div");
    box.className = "pwm-advice-box";
    const title = document.createElement("div");
    title.className = "pwm-advice-title";
    title.textContent = more ? t.adviceSaveTitle : t.adviceSpareTitle;
    const text = document.createElement("div");
    text.textContent = lines.join(" ");
    const buttons = document.createElement("div");
    buttons.className = "pwm-buttons";
    buttons.append(
      this._button(t.adviceChange, () =>
        this.dispatchEvent(
          new CustomEvent("hass-more-info", {
            detail: { entityId: this._ids.priceDifference },
            bubbles: true,
            composed: true,
          })
        )
      ),
      this._button(t.adviceIgnore, () =>
        this._hass.callService("pwmngt", "ignore_price_difference_advice", {})
      )
    );
    box.append(title, text, buttons);
    return box;
  }

  _linkText(el, phrase, entityId) {
    pwmLinkText(this, el, phrase, entityId, "pwm-text-link");
  }

  _button(text, onClick) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = text;
    button.addEventListener("click", onClick);
    return button;
  }

  /**
   * Issue #110: a button that only fires after being held for
   * PWM_MANUAL_HOLD_MS. Letting go, moving the finger (the browser then
   * scrolls and cancels the pointer) or leaving the button aborts it.
   */
  _holdButton(text, hint, onHeld, wide = true) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = wide ? "pwm-hold pwm-wide" : "pwm-hold";
    const fill = document.createElement("span");
    fill.className = "pwm-hold-fill";
    const label = document.createElement("span");
    label.className = "pwm-hold-label";
    label.textContent = text;
    button.append(fill, label);

    let timer = null;
    let hintTimer = null;
    let startX = 0;
    let startY = 0;
    const cancel = () => {
      if (timer === null) return;
      clearTimeout(timer);
      timer = null;
      this._holding = false;
      button.classList.remove("holding");
    };
    // A short tap explains how the button works, then shows its label again.
    const release = () => {
      if (timer === null) return;
      cancel();
      label.textContent = hint;
      clearTimeout(hintTimer);
      hintTimer = setTimeout(() => (label.textContent = text), 3000);
    };
    const start = () => {
      if (timer !== null) return;
      // Keep HA's state updates from re-rendering the button mid-hold.
      this._holding = true;
      button.classList.add("holding");
      timer = setTimeout(() => {
        timer = null;
        this._holding = false;
        button.classList.remove("holding");
        onHeld();
      }, PWM_MANUAL_HOLD_MS);
    };
    button.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0) return;
      startX = ev.clientX;
      startY = ev.clientY;
      start();
    });
    button.addEventListener("pointermove", (ev) => {
      if (Math.hypot(ev.clientX - startX, ev.clientY - startY) > 10) cancel();
    });
    button.addEventListener("pointerup", release);
    for (const name of ["pointercancel", "pointerleave"]) {
      button.addEventListener(name, cancel);
    }
    // A long press would otherwise open the phone's context menu.
    button.addEventListener("contextmenu", (ev) => ev.preventDefault());
    button.addEventListener("keydown", (ev) => {
      if ((ev.key === "Enter" || ev.key === " ") && !ev.repeat) {
        ev.preventDefault();
        start();
      }
    });
    button.addEventListener("keyup", release);
    button.addEventListener("blur", cancel);
    return button;
  }

  _isUnlocked() {
    return (this._unlockedUntil || 0) > Date.now();
  }

  /** Issue #110: show the guarded buttons; they lock again by themselves. */
  _unlockManual() {
    clearTimeout(this._relockTimer);
    this._unlockedUntil = Date.now() + PWM_MANUAL_UNLOCK_MS;
    this._relockTimer = setTimeout(() => this._lockManual(), PWM_MANUAL_UNLOCK_MS);
    this._rerender();
  }

  _lockManual() {
    clearTimeout(this._relockTimer);
    this._relockTimer = null;
    this._unlockedUntil = 0;
    this._rerender();
  }

  /** Render now, unless the night editor is open (it renders when closed). */
  _rerender() {
    this._signature = undefined;
    if (!this._hass || this._editing()) return;
    this._signature = this._stateSignature();
    this._render();
  }

  disconnectedCallback() {
    clearTimeout(this._relockTimer);
    this._relockTimer = null;
    this._unlockedUntil = 0;
  }

  _setCommand(option) {
    this._hass.callService("select", "select_option", { entity_id: this._ids.command, option });
  }

  _setMode(option) {
    this._hass.callService("select", "select_option", { entity_id: this._ids.mode, option });
  }
}
pwmDefine("pwm-battery-card", PwMBatteryCard);

/** A warning that asks before going on: Back, or confirmText runs onConfirm. */
function pwmConfirmDialog(titleText, bodyText, backText, confirmText, onConfirm) {
  const dialog = document.createElement("dialog");
  dialog.style.cssText =
    "max-width:min(420px,90vw);padding:20px;border:none;border-radius:12px;" +
    "background:var(--card-background-color,#fff);color:var(--primary-text-color,#000);" +
    "font-family:var(--paper-font-body1_-_font-family,inherit);box-shadow:0 8px 32px rgba(0,0,0,.4)";
  const title = document.createElement("div");
  title.style.cssText = "font-size:18px;font-weight:600;margin-bottom:10px;color:var(--warning-color,#ffa600)";
  title.textContent = titleText;
  const text = document.createElement("div");
  text.style.cssText = "font-size:15px;line-height:1.4;margin-bottom:18px";
  text.textContent = bodyText;
  const buttons = document.createElement("div");
  buttons.style.cssText = "display:grid;grid-template-columns:1fr 1fr;gap:8px";
  const button = (labelText, primary, onClick) => {
    const b = document.createElement("button");
    b.textContent = labelText;
    b.style.cssText =
      "font:inherit;font-size:14px;padding:12px 8px;border-radius:8px;cursor:pointer;" +
      (primary
        ? "border:none;background:var(--warning-color,#ffa600);color:var(--text-primary-color,#fff)"
        : "border:1px solid var(--divider-color,#ccc);background:var(--secondary-background-color,#eee);" +
          "color:var(--primary-text-color,#000)");
    b.addEventListener("click", onClick);
    return b;
  };
  const close = () => {
    dialog.close();
    dialog.remove();
  };
  buttons.append(
    button(backText, false, close),
    button(confirmText, true, () => {
      close();
      onConfirm();
    })
  );
  dialog.addEventListener("cancel", () => dialog.remove());
  dialog.append(title, text, buttons);
  document.body.appendChild(dialog);
  dialog.showModal();
}

/**
 * Issue #50: hours as clock ranges -- [17, 18, 19, 20, 22] -> "17-21, 22-23".
 */
function pwmHourRanges(hours) {
  const sorted = [...hours].map(Number).sort((a, b) => a - b);
  const ranges = [];
  for (const hour of sorted) {
    const last = ranges[ranges.length - 1];
    if (last && last[1] === hour) last[1] = hour + 1;
    else ranges.push([hour, hour + 1]);
  }
  return ranges.map(([from, to]) => `${from}-${to}`).join(", ");
}

/** Battery ring card texts -- same language pick as PWM_BATTERY_TEXTS. */
const PWM_RING_TEXTS = {
  en: {
    title: "Battery",
    charging: (kw) => `▲ ${kw} kW charging`,
    discharging: (kw) => `▼ ${kw} kW discharging`,
    idle: "idle",
    pv: (pct) => `☀ PV ${pct}%`,
    grid: (pct) => `⚡ Grid ${pct}%`,
    min: (pct) => `🔒 Min ${pct}%`,
    target: (pct) => `🎯 Target ${pct}%`,
    toFull: (time) => `⏱ full in ${time}`,
    toMin: (time) => `⏱ min in ${time}`,
    command: {
      internal: "Internal control",
      block_charging: "Charging blocked",
      hold_min_soc: "Battery hold active",
      charge: (pct) => `Charging ${pct}%`,
      manual: " (manual)",
      manualPaused: "Manual charge - paused (main fuse)",
      discharge: (pct) => `Discharging ${pct}%`,
    },
    hold: {
      holding_at_limit: "held at min",
      hard_hold_low_pv: "held (low PV)",
      above_limit: "above the limit",
      waiting_discharge: "waiting",
      at_limit: "at the limit",
      catching_up: "below the limit",
      normal_operation: "normal operation",
      blocking_charge: "charging blocked",
      blocking_charge_at_limit: "blocked at min",
      paused_other_command: "paused",
      released_no_limit: "released",
      covering_house_car_charging: "covers the house, the car from the grid",
      car_charging_pv_to_car: "PV to the house and car, battery idle",
      car_charging_pv_to_battery: "PV to the battery, the car from the grid",
    },
    tips: {
      target: {
        title: "Target – tonight's goal",
        desc: "What the battery should hold at 17:00 to cover the evening and the night until 06:00 without buying power.",
        night: "Average use 17–06",
        pv: "Solar forecast 17–21 today",
        factor: "Battery factor (losses)",
        needed: "Needed from the battery",
        minimum: "Battery minimum SoC",
        result: "Target",
        ceiling: (pct) => `Capped at ${pct} %.`,
      },
      min: {
        title: "Min SoC – the lowest right now",
        desc: (pct) => `Right now the battery may discharge to ${pct} % at most. The limit moves hour by hour with the rule that wins.`,
        rule: "Rule now",
        held: (points, price) => `${points} % of the battery is grid power bought at ${price}.`,
      },
      pv: { title: "Charged from solar", desc: "The share of the battery (yellow in the ring) charged with solar power. Grey is what is below the counted share and has no known source." },
      grid: { title: "Charged from the grid", desc: "The share of the battery (blue in the ring) charged with bought grid power." },
      kwh: {
        title: "Usable energy",
        desc: (pct, size) => `What is in the battery above its minimum SoC of ${pct} % (battery ${size} kWh).`,
      },
      toFull: { title: "Time to full", desc: "When the battery is full at the current charging power." },
      toMin: { title: "Time to min SoC", desc: "When the battery reaches the min SoC at the current discharging power." },
      status: {
        title: "What PwMngt does",
        desc: "The command PwMngt gives the inverter right now (Battery command).",
        commands: {
          internal: "The inverter runs the battery itself – PwMngt does not step in.",
          block_charging: "Charging is blocked, e.g. while the battery sells to the grid.",
          hold_min_soc: "The battery is held at the min SoC and does not discharge further.",
          charge_now: "The battery charges from the grid at this % of its max charging power.",
          discharge_now: "The battery discharges to the grid at this % of its max power.",
        },
        hold: "After the dot: what the battery hold (Growatt) does, and its power in W.",
      },
      kr: (value) => `${value} kr.`,
    },
    missing: "PwMngt battery entities not found - is the Solar PV Plant set up?",
  },
  da: {
    title: "Batteri",
    charging: (kw) => `▲ ${kw} kW lader`,
    discharging: (kw) => `▼ ${kw} kW aflader`,
    idle: "hviler",
    pv: (pct) => `☀ PV ${pct} %`,
    grid: (pct) => `⚡ Net ${pct} %`,
    min: (pct) => `🔒 Min ${pct} %`,
    target: (pct) => `🎯 Target ${pct} %`,
    toFull: (time) => `⏱ fuld om ${time}`,
    toMin: (time) => `⏱ min om ${time}`,
    command: {
      internal: "Intern styring",
      block_charging: "Ladning blokeret",
      hold_min_soc: "Batterilås aktiv",
      charge: (pct) => `Lader ${pct} %`,
      manual: " (manuel)",
      manualPaused: "Manuel ladning - pause (hovedsikring)",
      discharge: (pct) => `Aflader ${pct} %`,
    },
    hold: {
      holding_at_limit: "låst ved min",
      hard_hold_low_pv: "låst (lav PV)",
      above_limit: "over grænsen",
      waiting_discharge: "afventer",
      at_limit: "ved grænsen",
      catching_up: "under grænsen",
      normal_operation: "normal drift",
      blocking_charge: "ladning blokeret",
      blocking_charge_at_limit: "blokeret ved min",
      paused_other_command: "pause",
      released_no_limit: "frigivet",
      covering_house_car_charging: "dækker huset, bilen fra nettet",
      car_charging_pv_to_car: "PV til hus og bil, batteriet hviler",
      car_charging_pv_to_battery: "PV til batteriet, bilen fra nettet",
    },
    tips: {
      target: {
        title: "Target – nattens mål",
        desc: "Det, batteriet skal have kl. 17 for at dække aftenen og natten til kl. 06 uden at købe strøm.",
        night: "Gennemsnitsforbrug 17–06",
        pv: "Solprognose 17–21 i dag",
        factor: "Batterifaktor (tab)",
        needed: "Skal komme fra batteriet",
        minimum: "Batteriets minimum-SoC",
        result: "Target",
        ceiling: (pct) => `Begrænset til ${pct} %.`,
      },
      min: {
        title: "Min-SoC – det laveste lige nu",
        desc: (pct) => `Batteriet må lige nu højst aflade til ${pct} %. Grænsen flytter sig time for time efter den regel, der vinder.`,
        rule: "Regel nu",
        held: (points, price) => `${points} % af batteriet er netstrøm købt til ${price}.`,
      },
      pv: { title: "Ladet fra solceller", desc: "Den del af batteriet (gul i ringen), der er ladet med solstrøm. Gråt er den del under de talte andele, som der ikke kendes en kilde til." },
      grid: { title: "Ladet fra nettet", desc: "Den del af batteriet (blå i ringen), der er ladet med købt netstrøm." },
      kwh: {
        title: "Brugbar energi",
        desc: (pct, size) => `Det, der er i batteriet over dets minimum-SoC på ${pct} % (batteri på ${size} kWh).`,
      },
      toFull: { title: "Tid til fuldt", desc: "Hvornår batteriet er fuldt ved den nuværende ladeeffekt." },
      toMin: { title: "Tid til min-SoC", desc: "Hvornår batteriet når min-SoC ved den nuværende afladeeffekt." },
      status: {
        title: "Hvad PwMngt gør",
        desc: "Den kommando, PwMngt giver inverteren lige nu (Battery command).",
        commands: {
          internal: "Inverteren styrer selv batteriet – PwMngt griber ikke ind.",
          block_charging: "Ladning er blokeret, fx mens batteriet sælger til nettet.",
          hold_min_soc: "Batteriet holdes på min-SoC og aflader ikke længere ned.",
          charge_now: "Batteriet lades fra nettet med den % af sin max ladeeffekt.",
          discharge_now: "Batteriet aflader til nettet med den % af sin max effekt.",
        },
        hold: "Efter prikken: hvad batterilåsen (Growatt) gør, og dens effekt i W.",
      },
      kr: (value) => `${value} kr.`,
    },
    missing: "PwMngt's batteri-entities blev ikke fundet - er Solar PV Plant sat op?",
  },
};

const PWM_RING_CARD_STYLE = `
  ha-card {
    padding: 12px 12px 16px;
    border-radius: var(--ha-card-border-radius, 18px);
    background:
      radial-gradient(circle at 50% 35%, rgba(255, 180, 0, 0.10), transparent 60%),
      var(--ha-card-background, var(--card-background-color));
  }
  svg { width: 100%; max-width: 260px; display: block; margin: auto; }
  .live { animation: pwm-pulse 1.8s ease-in-out infinite; }
  @keyframes pwm-pulse {
    0%, 100% { opacity: 0.35; filter: none; }
    50% { opacity: 1; filter: drop-shadow(0 0 4px currentColor) brightness(1.15); }
  }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; justify-content: center; margin-top: 4px; }
  .chip { padding: 4px 10px; border-radius: 999px; font-size: 12px; white-space: nowrap;
    color: var(--primary-text-color); background: var(--secondary-background-color); }
  .chip.pv { background: rgba(255, 179, 0, 0.18); }
  .chip.grid { background: rgba(30, 136, 229, 0.18); }
  .chip.min { background: rgba(229, 57, 53, 0.15); }
  .chip.target { background: rgba(102, 187, 106, 0.18); }
  .status { margin-top: 8px; text-align: center; font-size: 12px; color: var(--secondary-text-color); }
  .pwm-warning { color: var(--error-color); font-size: 13px; }
  ha-card { position: relative; }
  .tip-target { cursor: help; }
  .tip { position: absolute; z-index: 5; box-sizing: border-box; width: max-content; max-width: min(280px, 92%);
    padding: 8px 10px; border-radius: 10px; font-size: 12px; line-height: 1.4; pointer-events: none;
    color: var(--primary-text-color); background: var(--card-background-color, #fff);
    border: 1px solid var(--divider-color); box-shadow: 0 4px 14px rgba(0, 0, 0, 0.25); }
  .tip-title { font-weight: 600; margin-bottom: 2px; }
  .tip-desc { color: var(--secondary-text-color); margin-top: 2px; }
  .tip-rule { margin-top: 6px; }
  .tip table { border-collapse: collapse; margin-top: 6px; width: 100%; }
  .tip td { padding: 1px 0; }
  .tip td:last-child { text-align: right; padding-left: 12px; white-space: nowrap; }
`;

// The ring is 270 degrees, open at the bottom.
const PWM_RING_RADIUS = 80;
const PWM_RING_CIRCUMFERENCE = 2 * Math.PI * PWM_RING_RADIUS;
const PWM_RING_ARC = PWM_RING_CIRCUMFERENCE * 0.75;
// Below this (W) the battery counts as idle.
const PWM_RING_IDLE_W = 50;
// select.<pv>_battery_min_soc's default (const.DEFAULT_BATTERY_MIN_SOC).
const PWM_RING_DEFAULT_EMPTY_SOC = 5;

/**
 * Battery ring (issue #32): SoC split into the share charged from PV and
 * from the grid (battery_data's soc_pv/soc_grid), the minimum SoC and
 * tonight's target as marks, the battery's power, and what PwMngt is
 * doing with the battery. Finds its entities itself on the PwM PV device,
 * like the other PwM cards -- no configuration needed.
 */
class PwMBatteryRingCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._signature = undefined;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
      this._listenForTips();
    }
    this._resolveEntityIds();
    const signature = this._stateSignature();
    if (signature === this._signature) return;
    this._signature = signature;
    this._render();
  }

  getCardSize() {
    return 5;
  }

  // Issue #145: a sensor that stands still sends no update, so look again now and then.
  connectedCallback() {
    pwmStartStaleRecheck(this);
  }

  disconnectedCallback() {
    this._hideTip();
    clearInterval(this._staleTimer);
  }

  /** Issue #145: the battery's power, when it stands still. Not while the
   * card shows the battery as idle: it then draws only the inverter's few
   * watts, which can read the same for a long time (Claus 2027-01-01). */
  _staleLines() {
    if (this._idle(this._shownPower())) return [];
    return pwmStaleLinesFor(this._hass, [this._ids.power], pwmStaleMinutes(this._config));
  }

  _language() {
    const language = (this._hass.locale && this._hass.locale.language) || this._hass.language || "en";
    return String(language).split("-")[0];
  }

  _texts() {
    return PWM_RING_TEXTS[this._language()] || PWM_RING_TEXTS.en;
  }

  /**
   * Issue #136: an explanation of what is hovered (mouse) or tapped
   * (finger). Hover shows it while the pointer is there; a tap or click
   * pins it until the next tap, also outside the card.
   */
  _listenForTips() {
    const root = this.shadowRoot;
    const targetOf = (event) => event.target.closest && event.target.closest("[data-tip]");
    root.addEventListener("pointerover", (event) => {
      if (event.pointerType !== "mouse" || this._tipPinned) return;
      const target = targetOf(event);
      if (target) this._showTipFor(target, false);
    });
    root.addEventListener("pointerout", (event) => {
      if (event.pointerType !== "mouse" || this._tipPinned) return;
      const target = targetOf(event);
      if (target && !target.contains(event.relatedTarget)) this._hideTip();
    });
    root.addEventListener("click", (event) => {
      const target = targetOf(event);
      if (!target) {
        this._hideTip();
        return;
      }
      if (this._tipPinned && this._tipKey === target.dataset.tip) this._hideTip();
      else this._showTipFor(target, true);
    });
    this._outsideClick = (event) => {
      if (!event.composedPath().includes(this)) this._hideTip();
    };
  }

  /** The target's own place: the min and target marks have a chip too. */
  _showTipFor(target, pinned) {
    const key = target.dataset.tip;
    const index = [...this.shadowRoot.querySelectorAll(`[data-tip="${key}"]`)].indexOf(target);
    this._showTip(key, pinned, Math.max(index, 0));
  }

  _showTip(key, pinned, index = 0) {
    const card = this._card;
    const anchor = card && this.shadowRoot.querySelectorAll(`[data-tip="${key}"]`)[index];
    const html = anchor && this._tipHtml(key);
    if (!html) {
      this._hideTip();
      return;
    }
    this._tipKey = key;
    this._tipIndex = index;
    this._tipPinned = pinned;
    if (pinned) window.addEventListener("click", this._outsideClick, true);
    let tip = card.querySelector(".tip");
    if (!tip) {
      tip = document.createElement("div");
      tip.className = "tip";
      card.appendChild(tip);
    }
    tip.innerHTML = html;
    // Below the hovered element, kept inside the card's width; above it
    // when there is no room below.
    const cardRect = card.getBoundingClientRect();
    const rect = anchor.getBoundingClientRect();
    const width = tip.offsetWidth;
    const height = tip.offsetHeight;
    const left = rect.left + rect.width / 2 - cardRect.left - width / 2;
    tip.style.left = `${Math.max(4, Math.min(left, cardRect.width - width - 4))}px`;
    let top = rect.bottom - cardRect.top + 6;
    if (top + height > cardRect.height && rect.top - cardRect.top - height - 6 >= 0) {
      top = rect.top - cardRect.top - height - 6;
    }
    tip.style.top = `${top}px`;
  }

  _hideTip() {
    this._tipKey = undefined;
    this._tipPinned = false;
    if (this._outsideClick) window.removeEventListener("click", this._outsideClick, true);
    const tip = this._card && this._card.querySelector(".tip");
    if (tip) tip.remove();
  }

  /** The explanation's HTML -- only numbers and the card's own texts go in. */
  _tipHtml(key) {
    const t = this._texts().tips;
    const v = this._values || {};
    const head = (title, desc) => `<div class="tip-title">${title}</div><div class="tip-desc">${desc}</div>`;
    const row = (label, value) => `<tr><td>${label}</td><td>${value}</td></tr>`;
    const pct = (value) => `${Math.round(value)} %`;
    const kwh = (value) => `${pwmFormatDecimal(Number(value))} kWh`;
    switch (key) {
      case "target": {
        const basis = (this._state("target") || {}).attributes || {};
        let html = head(t.target.title, t.target.desc);
        if (Number.isFinite(Number(basis.night_consumption)) && Number(basis.battery_size) > 0) {
          const share = (Number(basis.target_kwh) / Number(basis.battery_size)) * 100;
          html +=
            `<table>` +
            row(t.target.night, kwh(basis.night_consumption)) +
            row(t.target.pv, `− ${kwh(basis.pv_17_21_today)}`) +
            row(t.target.factor, `× ${Number(basis.battery_factor).toFixed(2).replace(".", ",")}`) +
            row(t.target.needed, `${kwh(basis.target_kwh)} = ${pct(share)}`) +
            row(t.target.minimum, `+ ${pct(basis.battery_min_soc)}`) +
            row(`<b>${t.target.result}</b>`, `<b>${Number.isFinite(v.target) ? pct(v.target) : "–"}</b>`) +
            `</table>`;
          if (Number.isFinite(v.target) && v.target >= basis.target_ceiling) {
            html += `<div class="tip-desc">${t.target.ceiling(basis.target_ceiling)}</div>`;
          }
        }
        return html;
      }
      case "min": {
        if (!Number.isFinite(v.minSoc)) return "";
        let html = head(t.min.title, t.min.desc(Math.round(v.minSoc)));
        const entry = this._currentPlanEntry();
        if (entry) {
          const rules = (PWM_PLAN_TEXTS[this._language()] || PWM_PLAN_TEXTS.en).rules;
          const [name, desc] = rules[entry.rule] || [entry.rule, ""];
          html += `<div class="tip-rule">${t.min.rule}: <b>${name}</b></div><div class="tip-desc">${desc}</div>`;
          if (entry.rule === "night_protection" && entry.held_points !== undefined) {
            html += `<div class="tip-desc">${t.min.held(entry.held_points, this._kr(entry.cell_price_min))}</div>`;
          }
        }
        return html;
      }
      case "pv":
        return head(t.pv.title, t.pv.desc);
      case "grid":
        return head(t.grid.title, t.grid.desc);
      case "kwh":
        return Number.isFinite(v.size) ? head(t.kwh.title, t.kwh.desc(Math.round(v.empty), pwmFormatDecimal(v.size))) : "";
      case "toFull":
        return head(t.toFull.title, t.toFull.desc);
      case "toMin":
        return head(t.toMin.title, t.toMin.desc);
      case "status": {
        const command = this._state("command");
        if (!command) return "";
        const state = command.state.replace(/_\d+$/, "");
        let html = head(t.status.title, t.status.desc);
        const meaning = t.status.commands[state];
        if (meaning) html += `<div class="tip-desc">${meaning}</div>`;
        if (this._state("hold")) html += `<div class="tip-desc">${t.status.hold}</div>`;
        return html;
      }
      default:
        return "";
    }
  }

  /** The hour of Battery data's min_soc_plan (issue #122) that is now. */
  _currentPlanEntry() {
    const data = this._state("data");
    const plan = data && data.attributes.min_soc_plan;
    if (!Array.isArray(plan)) return null;
    const now = Date.now();
    return plan.find((entry) => {
      const start = new Date(entry.start).getTime();
      return start <= now && now < start + 3600000;
    }) || null;
  }

  _kr(value) {
    const text = Number(value).toLocaleString(this._language(), { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return this._texts().tips.kr(text);
  }

  /** Same registry-change caching as PwMngtBaseCard._resolveEntityIds(). */
  _resolveEntityIds() {
    if (
      this._resolvedEntities === this._hass.entities &&
      this._resolvedDevices === this._hass.devices
    ) {
      return;
    }
    this._resolvedEntities = this._hass.entities;
    this._resolvedDevices = this._hass.devices;
    this._ids = {
      soc: pwmFindEntityId(this._hass, "pv", "sensor", "battery_soc"),
      power: pwmFindEntityId(this._hass, "pv", "sensor", "battery_power"),
      // Issue #154: where a charge comes from (both normalized: grid + = buying).
      pvPower: pwmFindEntityId(this._hass, "pv", "sensor", "pv_total"),
      gridPower: pwmFindEntityId(this._hass, "pv", "sensor", "grid_power"),
      data: pwmFindEntityId(this._hass, "pv", "sensor", "battery_data"),
      target: pwmFindEntityId(this._hass, "pv", "sensor", "battery_nightly_target"),
      size: pwmFindEntityId(this._hass, "pv", "select", "battery_size"),
      empty: pwmFindEntityId(this._hass, "pv", "select", "battery_min_soc"),
      command: pwmFindEntityId(this._hass, "pv", "select", "battery_command"),
      hold: pwmFindEntityId(this._hass, "pv", "sensor", "battery_hold_power"),
    };
    this._signature = undefined;
  }

  _state(name) {
    const entityId = this._ids[name];
    return entityId ? this._hass.states[entityId] : undefined;
  }

  /** A state (or one attribute of it) as a number, NaN when missing. */
  _number(name, attribute) {
    const state = this._state(name);
    if (!state) return NaN;
    const raw = attribute ? state.attributes[attribute] : state.state;
    return raw === null || raw === undefined || raw === "" ? NaN : Number(raw);
  }

  _stateSignature() {
    // PV total and Grid power change every few seconds but only decide what
    // pulses (issue #154) -- a rebuild would restart the pulse each time.
    const parts = Object.keys(this._ids)
      .filter((name) => name !== "pvPower" && name !== "gridPower")
      .map((name) => {
        const state = this._state(name);
        return state ? `${state.state}|${JSON.stringify(state.attributes)}` : "-";
      });
    const pulse = this._pulse(this._shownPower());
    parts.push(this._texts().title, pulse.gridLive, pulse.pvLive, ...this._staleLines());
    return parts.join("#");
  }

  _render() {
    const t = this._texts();
    const root = this.shadowRoot;
    root.innerHTML = "";
    const style = document.createElement("style");
    style.textContent = PWM_RING_CARD_STYLE + PWM_STALE_STYLE;
    const card = document.createElement("ha-card");
    if (this._config.title) card.header = this._config.title;
    root.append(style, card);

    const socState = this._state("soc");
    if (!socState) {
      const warning = document.createElement("div");
      warning.className = "pwm-warning";
      warning.textContent = t.missing;
      card.appendChild(warning);
      return;
    }

    const soc = Math.max(0, Math.min(100, Number(socState.state) || 0));
    const pv = this._number("data", "soc_pv");
    const grid = this._number("data", "soc_grid");
    const minSoc = this._number("data");
    const target = this._number("target");
    const size = this._number("size");
    // The SoC the battery can't be discharged below -- the kWh shown is
    // what's usable above it (same default as const.DEFAULT_BATTERY_MIN_SOC).
    const emptyRaw = this._number("empty");
    const empty = Number.isFinite(emptyRaw) ? emptyRaw : PWM_RING_DEFAULT_EMPTY_SOC;
    // Normalized by PwMngt (pv_properties.power_sign()): + = discharging.
    const power = this._shownPower();

    card.appendChild(this._ring(t, soc, pv, grid, minSoc, target, size, power, empty));
    card.appendChild(this._chips(t, soc, pv, grid, minSoc, target, size, power));
    const status = this._statusText(t);
    if (status) {
      const line = document.createElement("div");
      line.className = "status tip-target";
      line.dataset.tip = "status";
      line.textContent = status;
      card.appendChild(line);
    }
    const stale = pwmStaleBox(this._staleLines());
    if (stale) card.appendChild(stale);
    this._card = card;
    this._values = { soc, minSoc, target, size, empty };
    // A rebuild (new states) keeps an open explanation open.
    if (this._tipKey) this._showTip(this._tipKey, this._tipPinned, this._tipIndex);
  }

  /** Whether the card shows this power (W) as idle. */
  _idle(power) {
    return Math.abs(power) <= PWM_RING_IDLE_W;
  }

  /**
   * Battery power as the card shows it (W, positive = discharging). Issue
   * #189 (Claus 2026-12-15): while the hold keeps the battery at its limit
   * (hold_min_soc, "held at min"/"held (low PV)") the battery only moves
   * the 0-1 step the inverter's remote power allows -- shown as idle, so
   * the ring doesn't pulse "charging" at the grid's ~100 W standby import.
   */
  _shownPower() {
    const power = this._number("power") || 0;
    const command = this._state("command");
    const hold = this._state("hold");
    const atLimit = ["holding_at_limit", "hard_hold_low_pv"];
    if (command && command.state === "hold_min_soc" && hold && atLimit.includes(hold.attributes.status)) return 0;
    return power;
  }

  /**
   * Which part of the ring pulses ("live" or ""): only while charging, and
   * only the part being filled. Issue #154: from where the power actually
   * comes (PV first, then the grid -- as the power flow card), so a charge
   * the inverter starts itself (e.g. an equalization charge under
   * "internal") shows as grid. Without PV total or Grid power: grid while
   * PwMngt's command is charge_now_X, else solar.
   */
  _pulse(power) {
    if (!(power < -PWM_RING_IDLE_W)) return { gridLive: "", pvLive: "" };
    const pvPower = this._number("pvPower");
    const gridPower = this._number("gridPower");
    if (Number.isFinite(pvPower) && Number.isFinite(gridPower)) {
      const split = pwmFlowSplit(pvPower, gridPower, power);
      return {
        gridLive: split.gridToBattery > PWM_RING_IDLE_W ? "live" : "",
        pvLive: split.pvToBattery > PWM_RING_IDLE_W ? "live" : "",
      };
    }
    const command = this._state("command");
    const gridCharging = Boolean(command && /^charge_now_/.test(command.state));
    return { gridLive: gridCharging ? "live" : "", pvLive: gridCharging ? "" : "live" };
  }

  _ring(t, soc, pv, grid, minSoc, target, size, power, empty) {
    const charging = power < -PWM_RING_IDLE_W;
    const discharging = power > PWM_RING_IDLE_W;
    const pvShare = Number.isFinite(pv) ? pv : 0;
    const gridShare = Number.isFinite(grid) ? grid : 0;
    // battery_data's floor below its counted cells has no source.
    const reserve = Math.max(0, soc - pvShare - gridShare);
    const { gridLive, pvLive } = this._pulse(power);
    const kw = pwmFormatKw(Math.abs(power));
    const powerColor = charging ? "#43a047" : discharging ? "#fb8c00" : "var(--secondary-text-color)";
    const powerText = charging ? t.charging(kw) : discharging ? t.discharging(kw) : t.idle;
    const usable = (Math.max(0, soc - empty) * size) / 100;
    const kwh = Number.isFinite(size) ? `${pwmFormatDecimal(usable)} kWh` : "";

    const wrap = document.createElement("div");
    wrap.innerHTML = `
      <svg viewBox="0 0 200 175">
        ${pwmRingSegment(0, 100, "var(--divider-color)", "", "round")}
        ${pwmRingSegment(0, reserve, "#78909c")}
        ${pwmRingSegment(reserve, reserve + gridShare, "#1e88e5", gridLive)}
        ${pwmRingSegment(reserve + gridShare, soc, "#ffb300", pvLive)}
        ${pwmRingTick(minSoc, "#e53935", false, "min")}
        ${pwmRingTick(target, "#66bb6a", true, "target")}
        <text x="100" y="92" text-anchor="middle" font-size="40" font-weight="600"
          fill="var(--primary-text-color)">${Math.round(soc)}<tspan font-size="20">%</tspan></text>
        <text x="100" y="114" text-anchor="middle" font-size="12" fill="var(--secondary-text-color)"
          class="tip-target" data-tip="kwh">${kwh}</text>
        <text x="100" y="138" text-anchor="middle" font-size="14" font-weight="500" fill="${powerColor}">${powerText}</text>
        <text x="100" y="170" text-anchor="middle" font-size="13" fill="var(--secondary-text-color)">${this._config.name || t.title}</text>
      </svg>`;
    return wrap;
  }

  _chips(t, soc, pv, grid, minSoc, target, size, power) {
    const chips = document.createElement("div");
    chips.className = "chips";
    const add = (cls, text, tip) => {
      const chip = document.createElement("span");
      chip.className = `chip tip-target ${cls}`;
      chip.dataset.tip = tip;
      chip.textContent = text;
      chips.appendChild(chip);
    };
    if (Number.isFinite(pv)) add("pv", t.pv(pv), "pv");
    if (Number.isFinite(grid)) add("grid", t.grid(grid), "grid");
    if (Number.isFinite(minSoc)) add("min", t.min(minSoc), "min");
    if (Number.isFinite(target)) add("target", t.target(target), "target");
    if (Number.isFinite(size) && size > 0) {
      if (power < -PWM_RING_IDLE_W) {
        const time = pwmFormatHours((((100 - soc) / 100) * size * 1000) / -power);
        if (time) add("", t.toFull(time), "toFull");
      } else if (power > PWM_RING_IDLE_W && Number.isFinite(minSoc)) {
        const time = pwmFormatHours((((soc - minSoc) / 100) * size * 1000) / power);
        if (time) add("", t.toMin(time), "toMin");
      }
    }
    return chips;
  }

  _statusText(t) {
    const command = this._state("command");
    if (!command) return "";
    const manual = command.attributes.manual_charge;
    const charge = /^charge_now_(\d+)$/.exec(command.state);
    const discharge = /^discharge_now_(\d+)$/.exec(command.state);
    let text;
    if (charge) text = t.command.charge(charge[1]) + (manual ? t.command.manual : "");
    else if (manual) text = t.command.manualPaused;
    else if (discharge) text = t.command.discharge(discharge[1]);
    else text = t.command[command.state] || command.state;

    // Battery hold power exists on a Growatt only (data/battery_hold.py).
    const hold = this._state("hold");
    if (hold) {
      const holdText = t.hold[hold.attributes.status];
      if (holdText) text += ` · ${holdText}`;
      const watts = Number(hold.state);
      if (Number.isFinite(watts) && watts > 0) text += ` · ${Math.round(watts)} W`;
    }
    return text;
  }
}
pwmDefine("pwm-battery-ring-card", PwMBatteryRingCard);

/** One coloured stretch of the battery ring, from..to in % of SoC. Butt
 * ends by default, so neighbouring stretches meet without overlapping. */
function pwmRingSegment(from, to, color, cls, linecap = "butt", width = 14) {
  from = Math.max(0, from);
  to = Math.min(100, to);
  if (to <= from) return "";
  const length = (PWM_RING_ARC * (to - from)) / 100;
  const start = (PWM_RING_ARC * from) / 100;
  return `<circle cx="100" cy="100" r="${PWM_RING_RADIUS}" fill="none" stroke="${color}"
    stroke-width="${width}" stroke-linecap="${linecap}" class="${cls || ""}" style="color: ${color}"
    stroke-dasharray="${length} ${PWM_RING_CIRCUMFERENCE}" stroke-dashoffset="${-start}"
    transform="rotate(135 100 100)"/>`;
}

/** A mark across the ring at value % (min SoC, target). With `tip`, a wider
 * invisible line on top makes it easy to hit with a finger (issue #136). */
function pwmRingTick(value, color, dashed, tip) {
  if (!Number.isFinite(value)) return "";
  const angle = ((135 + (270 * Math.min(Math.max(value, 0), 100)) / 100) * Math.PI) / 180;
  const point = (radius) => [100 + radius * Math.cos(angle), 100 + radius * Math.sin(angle)];
  const [x1, y1] = point(66);
  const [x2, y2] = point(94);
  const mark = `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${color}"
    stroke-width="3" stroke-linecap="round"${dashed ? ' stroke-dasharray="3 3"' : ""}/>`;
  if (!tip) return mark;
  return `${mark}<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="transparent"
    stroke-width="16" pointer-events="stroke" class="tip-target" data-tip="${tip}"/>`;
}

/** 1 decimal with a decimal comma, as the rest of the cards' Danish texts. */
function pwmFormatDecimal(value) {
  return value.toFixed(1).replace(".", ",");
}

/** Keeps e.g. "approx. 4 kr" on one line. */
function pwmNoBreak(text) {
  return text.replace(/ /g, "\u00a0");
}

function pwmFormatKw(watts) {
  return pwmFormatDecimal(watts / 1000);
}

/** Hours as h:mm, or null when it isn't a useful estimate (0 or > 48 h). */
function pwmFormatHours(hours) {
  if (!Number.isFinite(hours) || hours <= 0 || hours > 48) return null;
  const minutes = Math.round(hours * 60);
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

/** Phase-load card texts (issue #99) -- same language pick as the ring. */
const PWM_PHASE_TEXTS = {
  en: {
    title: "Phase load",
    missing: "No phase loads picked in PwMngt's options (Solar PV Plant -> main fuse load L1-L3).",
    summary: (phase, amps) => `${phase} · ${amps} A`,
    over: (phase) => `${phase} over the limit`,
    ok: "Room on all phases",
    fuse: (amps) => `Fuse ${amps} A`,
    free: (amps) => `Free: ${amps} A`,
    charging: (kw) => `Battery charging at ${kw} kW`,
  },
  da: {
    title: "Fasebelastning",
    missing: "Ingen fasebelastning valgt i PwMngt's indstillinger (Solar PV Plant -> main fuse load L1-L3).",
    summary: (phase, amps) => `${phase} · ${amps} A`,
    over: (phase) => `${phase} over grænsen`,
    ok: "Plads på alle faser",
    fuse: (amps) => `Sikring ${amps} A`,
    free: (amps) => `Ledig: ${amps} A`,
    charging: (kw) => `Batteriet lader med ${kw} kW`,
  },
};

// Issue #99: one colour per phase -- red is kept for warnings.
const PWM_PHASES = [
  { key: "main_fuse_load_l1", name: "L1", color: "#ab47bc", text: "#ce93d8" },
  { key: "main_fuse_load_l2", name: "L2", color: "#43a047", text: "#81c784" },
  { key: "main_fuse_load_l3", name: "L3", color: "#1e88e5", text: "#64b5f6" },
];
// data/battery_charge_level.py's _TARIFF_FUSE_MARGIN: PwMngt's own limit.
const PWM_FUSE_MARGIN = 0.85;
// Each phase's share of the ring, and the gap between them (% of the arc).
const PWM_PHASE_SHARE = 100 / 3;
const PWM_PHASE_GAP = 1.6;

const PWM_PHASE_CARD_STYLE = `
  ha-card {
    padding: 12px 12px 16px;
    border-radius: var(--ha-card-border-radius, 18px);
  }
  svg { width: 100%; max-width: 260px; display: block; margin: auto; overflow: visible; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; justify-content: center; margin-top: 4px; }
  .chip { padding: 4px 10px; border-radius: 999px; font-size: 12px; white-space: nowrap;
    color: var(--primary-text-color); background: var(--secondary-background-color); }
  .chip.warn { background: rgba(229, 57, 53, 0.18); color: var(--error-color, #e53935); }
  .status { margin-top: 8px; text-align: center; font-size: 12px; color: var(--secondary-text-color); }
  .pwm-warning { color: var(--secondary-text-color); font-size: 13px; padding: 8px; }
`;

/**
 * Phase load (issue #99): the main fuse's three phases on one ring, a third
 * each -- filled by the phase's current in % of the fuse, the most loaded
 * phase in the middle. A phase over PwMngt's own limit (fuse x
 * PWM_FUSE_MARGIN) gets a red stripe. Shown when the wizard's phase
 * fields are filled in (sensor.py's PwM_PV_PHASE_LOAD_SENSORS).
 */
class PwMPhaseLoadCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._signature = undefined;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
    }
    this._resolveEntityIds();
    const signature = this._stateSignature();
    if (signature === this._signature) return;
    this._signature = signature;
    this._render();
  }

  getCardSize() {
    return 5;
  }

  // Issue #145: a sensor that stands still sends no update, so look again now and then.
  connectedCallback() {
    pwmStartStaleRecheck(this);
  }

  disconnectedCallback() {
    clearInterval(this._staleTimer);
  }

  /** Issue #145: the phases that stand still. */
  _staleLines() {
    const ids = PWM_PHASES.map((phase) => this._ids[phase.key]);
    return pwmStaleLinesFor(this._hass, ids, pwmStaleMinutes(this._config));
  }

  _texts() {
    const language = (this._hass.locale && this._hass.locale.language) || this._hass.language || "en";
    return PWM_PHASE_TEXTS[String(language).split("-")[0]] || PWM_PHASE_TEXTS.en;
  }

  /** Same registry-change caching as PwMngtBaseCard._resolveEntityIds(). */
  _resolveEntityIds() {
    if (
      this._resolvedEntities === this._hass.entities &&
      this._resolvedDevices === this._hass.devices
    ) {
      return;
    }
    this._resolvedEntities = this._hass.entities;
    this._resolvedDevices = this._hass.devices;
    this._ids = {
      fuse: pwmFindEntityId(this._hass, "hub", "select", "tariff_fuse_size"),
      command: pwmFindEntityId(this._hass, "pv", "select", "battery_command"),
      maxCharge: pwmFindEntityId(this._hass, "pv", "select", "battery_max_charge_effect"),
    };
    for (const phase of PWM_PHASES) {
      this._ids[phase.key] = pwmFindEntityId(this._hass, "pv", "sensor", phase.key);
    }
    this._signature = undefined;
  }

  _state(name) {
    const entityId = this._ids[name];
    return entityId ? this._hass.states[entityId] : undefined;
  }

  _number(name) {
    const state = this._state(name);
    if (!state) return NaN;
    return state.state === "" ? NaN : Number(state.state);
  }

  _stateSignature() {
    const parts = Object.keys(this._ids).map((name) => {
      const state = this._state(name);
      return state ? state.state : "-";
    });
    parts.push(this._texts().title, ...this._staleLines());
    return parts.join("#");
  }

  _render() {
    const t = this._texts();
    const root = this.shadowRoot;
    root.innerHTML = "";
    const style = document.createElement("style");
    style.textContent = PWM_PHASE_CARD_STYLE + PWM_STALE_STYLE;
    const card = document.createElement("ha-card");
    if (this._config.title) card.header = this._config.title;
    root.append(style, card);

    const phases = PWM_PHASES.map((phase) => ({ ...phase, amps: this._number(phase.key) })).filter(
      (phase) => this._ids[phase.key]
    );
    if (!phases.length) {
      const warning = document.createElement("div");
      warning.className = "pwm-warning";
      warning.textContent = t.missing;
      card.appendChild(warning);
      return;
    }
    const fuse = this._number("fuse");
    const limit = Number.isFinite(fuse) ? fuse * PWM_FUSE_MARGIN : NaN;

    card.appendChild(this._ring(t, phases, fuse, limit));
    card.appendChild(this._chips(t, phases, fuse, limit));
    const status = this._chargingText(t);
    if (status) {
      const line = document.createElement("div");
      line.className = "status";
      line.textContent = status;
      card.appendChild(line);
    }
    const stale = pwmStaleBox(this._staleLines());
    if (stale) card.appendChild(stale);
  }

  _ring(t, phases, fuse, limit) {
    const known = phases.filter((phase) => Number.isFinite(phase.amps));
    const top = known.reduce((best, phase) => (!best || phase.amps > best.amps ? phase : best), null);
    const pct = top && fuse > 0 ? Math.round((top.amps / fuse) * 100) : null;
    const over = known.filter((phase) => Number.isFinite(limit) && phase.amps > limit);
    // Label positions: the middle of each third of the ring.
    const labels = [
      { x: -6, y: 98, anchor: "end" },
      { x: 100, y: -22, anchor: "middle" },
      { x: 206, y: 98, anchor: "start" },
    ];

    let arcs = "";
    let texts = "";
    PWM_PHASES.forEach((phase, index) => {
      const shown = phases.find((p) => p.key === phase.key);
      const from = index * PWM_PHASE_SHARE;
      const width = PWM_PHASE_SHARE - PWM_PHASE_GAP;
      arcs += pwmRingSegment(from, from + width, "var(--divider-color)");
      if (!shown) return;
      const amps = shown.amps;
      const share = Number.isFinite(amps) && fuse > 0 ? Math.min(Math.max(amps / fuse, 0), 1) : 0;
      arcs += pwmRingSegment(from, from + width * share, phase.color);
      if (Number.isFinite(limit) && amps > limit) {
        arcs += pwmRingSegment(from, from + width * share, "#e53935", "", "butt", 5);
      }
      const label = labels[index];
      const value = Number.isFinite(amps) ? `${pwmFormatDecimal(amps)} A` : "–";
      texts += `<text x="${label.x}" y="${label.y}" text-anchor="${label.anchor}" font-size="13" font-weight="500" fill="${phase.text}">${value}</text>
        <text x="${label.x}" y="${label.y + 14}" text-anchor="${label.anchor}" font-size="11" fill="${phase.text}">${phase.name}</text>`;
    });

    const centre = top
      ? `<text x="100" y="96" text-anchor="middle" font-size="36" font-weight="600" fill="${top.text}">${pct ?? "–"}<tspan font-size="18">%</tspan></text>
         <text x="100" y="118" text-anchor="middle" font-size="12" fill="var(--secondary-text-color)">${t.summary(
           top.name,
           Math.round(top.amps)
         )}</text>
         <text x="100" y="142" text-anchor="middle" font-size="13" font-weight="500"
           fill="${over.length ? "var(--error-color, #e53935)" : "var(--primary-text-color)"}">${
           over.length ? t.over(over.map((phase) => phase.name).join(", ")) : t.ok
         }</text>`
      : "";
    const wrap = document.createElement("div");
    wrap.innerHTML = `
      <svg viewBox="-24 -36 248 226">
        ${arcs}
        ${texts}
        ${centre}
        <text x="100" y="182" text-anchor="middle" font-size="13" fill="var(--secondary-text-color)">${this._config.name || t.title}</text>
      </svg>`;
    return wrap;
  }

  _chips(t, phases, fuse, limit) {
    const chips = document.createElement("div");
    chips.className = "chips";
    const add = (cls, text) => {
      const chip = document.createElement("span");
      chip.className = `chip ${cls}`;
      chip.textContent = text;
      chips.appendChild(chip);
    };
    if (Number.isFinite(fuse)) add("", t.fuse(Math.round(fuse)));
    const known = phases.filter((phase) => Number.isFinite(phase.amps));
    if (Number.isFinite(fuse) && known.length) {
      // Free current = the fuse minus the most loaded phase (not PwMngt's
      // 85 % limit) -- what is actually left before the fuse blows. Warns
      // once a phase is above PwMngt's limit.
      const highest = Math.max(...known.map((phase) => phase.amps));
      const free = Math.max(0, Math.floor(fuse - highest));
      const overLimit = Number.isFinite(limit) && highest > limit;
      add(free > 0 && !overLimit ? "" : "warn", t.free(free));
    }
    return chips;
  }

  /** "Battery charging at N kW" while a charge_now_* command runs. */
  _chargingText(t) {
    const command = this._state("command");
    const match = command ? /^charge_now_(\d+)$/.exec(command.state) : null;
    const maxW = this._number("maxCharge");
    if (!match || !Number.isFinite(maxW)) return "";
    return t.charging(pwmFormatKw((maxW * Number(match[1])) / 100));
  }
}
pwmDefine("pwm-phase-load-card", PwMPhaseLoadCard);

/* ---------------------------------------------------------------------------
 * PwM Power flow card (issue #109): the house in the middle, any number of
 * power entities around it (a ring, plus an optional left column for
 * PV/grid/battery) and animated flow dots on the lines between them.
 * Started as Claus's standalone "radial-power-card"; the type is new, so a
 * dashboard still using the old card keeps working side by side.
 * ------------------------------------------------------------------------- */

/** Power flow card texts -- same language pick as PWM_BATTERY_TEXTS. */
const PWM_FLOW_TEXTS = {
  en: {
    invalidConfig: "Invalid configuration",
    general: "General",
    center: "The house (middle)",
    devices: "Devices around the house",
    add: "+ Add device",
    newDevice: "New device",
    moveUp: "Move up",
    moveDown: "Move down",
    remove: "Remove",
    secondaryHint:
      'Extra lines can get a label in front (e.g. "in", "SoC") and a number of decimals in YAML: secondary: [{entity: ..., label: SoC, decimals: 0}]',
    placementRing: "Ring around the house",
    placementSide: "Column on the left (PV/grid/battery)",
    placementGrid: "By the grid, outside the house (e.g. a tenant)",
    flowOut: "Out of the house when positive (consumption, battery charging)",
    flowIn: "Into the house when positive (solar, grid import, battery discharging)",
    roleAuto: "Automatic (PwMngt's own sensors)",
    rolePv: "Solar (top)",
    roleGrid: "Grid (middle)",
    roleBattery: "Battery (bottom)",
    layoutColumn: "Column (solar/grid/battery on the left, others around the house)",
    layoutCross: "Cross (solar top, grid left, battery bottom, house right)",
    secondarySmall: "Small (as today)",
    directionSign: "Sign (-17 W)",
    directionArrow: "Arrow (← 17 W)",
    directionCard: "As the card",
    secondaryValue: "Like the power value",
    houseNone: "Not included",
    houseAdd: "Add to the house's value",
    houseSubtract: "Subtract from the house's value",
    centerSensor: "The house's sensor (+/- devices marked add/subtract)",
    centerBalance: "Balance: solar + grid + battery (- devices marked subtract)",
    labels: {
      title: "Title",
      background: "Background (#000, theme, transparent)",
      show_date: "Show date",
      min_power: "Min. power for flow (W)",
      stale_minutes: "Warn when a sensor stands still (min, 0 = off)",
      entity: "Power entity (W/kW)",
      name: "Name",
      icon: "Icon",
      color: "Colour (e.g. #ff5252)",
      flow: "Direction when positive",
      invert: "Invert sign",
      hide_name: "Hide name",
      secondary: "Extra lines (entities)",
      house_value: "The house's value",
      mode: "The house's value is",
      hide: "Only in the house's value (no circle)",
      placement: "Placement",
      hide_below: "Hide below (W)",
      role: "Role in the left column",
      center_size: "House size",
      node_size: "Circle size",
      text_size: "Text size (%)",
      name_on_arc: "Name on an arc above the circle",
      layout: "Layout",
      icon_size: "Icon size (%)",
      secondary_above: "Extra lines above the icon",
      flow_time: "Animation time (%) - higher is slower",
      grid_counted: "The grid circle also measures this device",
      header_size: "Header size (px) - like the other cards",
      secondary_size: "Extra lines' style",
      scale: "Scale (%)",
      direction_display: "Direction (sale/charging)",
    },
  },
  da: {
    invalidConfig: "Ugyldig konfiguration",
    general: "Generelt",
    center: "Huset (midten)",
    devices: "Enheder rundt om huset",
    add: "+ Tilføj enhed",
    newDevice: "Ny enhed",
    moveUp: "Flyt op",
    moveDown: "Flyt ned",
    remove: "Fjern",
    secondaryHint:
      'Ekstra linjer kan få en tekst foran (fx "in", "SoC") og et antal decimaler via YAML: secondary: [{entity: ..., label: SoC, decimals: 0}]',
    placementRing: "Ring om huset",
    placementSide: "Kolonne til venstre (PV/net/batteri)",
    placementGrid: "Ved nettet, uden om huset (fx lejemål)",
    flowOut: "Ud fra huset ved positiv værdi (forbrug, batteri der lader)",
    flowIn: "Ind i huset ved positiv værdi (sol, net-import, batteri der aflader)",
    roleAuto: "Automatisk (PwMngt's egne sensorer)",
    rolePv: "Solceller (øverst)",
    roleGrid: "Net (midten)",
    roleBattery: "Batteri (nederst)",
    layoutColumn: "Kolonne (sol/net/batteri til venstre, øvrige rundt om huset)",
    layoutCross: "Kryds (sol øverst, net til venstre, batteri nederst, huset til højre)",
    secondarySmall: "Lille (som i dag)",
    directionSign: "Fortegn (-17 W)",
    directionArrow: "Pil (← 17 W)",
    directionCard: "Som kortet",
    secondaryValue: "Som watt-tallet",
    houseNone: "Ikke med",
    houseAdd: "Læg til husets visning",
    houseSubtract: "Træk fra husets visning",
    centerSensor: "Husets sensor (+/- enheder lagt til/trukket fra)",
    centerBalance: "Balance: sol + net + batteri (- enheder trukket fra)",
    labels: {
      title: "Titel",
      background: "Baggrund (#000, theme, transparent)",
      show_date: "Vis dato",
      min_power: "Min. effekt for flow (W)",
      stale_minutes: "Advar når en sensor står stille (min, 0 = fra)",
      entity: "Effekt-entitet (W/kW)",
      name: "Navn",
      icon: "Ikon",
      color: "Farve (fx #ff5252)",
      flow: "Retning ved positiv værdi",
      invert: "Vend fortegn",
      hide_name: "Skjul navn",
      secondary: "Ekstra linjer (entiteter)",
      house_value: "Husets visning",
      mode: "Husets tal er",
      hide: "Kun i husets tal (ingen cirkel)",
      placement: "Placering",
      hide_below: "Skjul under (W)",
      role: "Rolle i venstre kolonne",
      center_size: "Husets størrelse",
      node_size: "Cirkelstørrelse",
      text_size: "Tekststørrelse (%)",
      name_on_arc: "Navn på en bue over cirklen",
      layout: "Layout",
      icon_size: "Ikonstørrelse (%)",
      secondary_above: "Ekstra linjer over ikonet",
      flow_time: "Animationstid (%) - højere er langsommere",
      grid_counted: "Net-cirklen måler også denne enhed",
      header_size: "Overskriftens størrelse (px) - som de andre kort",
      secondary_size: "Ekstra linjers stil",
      scale: "Skala (%)",
      direction_display: "Retning (salg/ladning)",
    },
  },
};

/** setConfig() runs before hass is set, so fall back to the page language. */
function pwmFlowTexts(hass) {
  const language =
    (hass && ((hass.locale && hass.locale.language) || hass.language)) ||
    document.documentElement.lang ||
    "en";
  return PWM_FLOW_TEXTS[String(language).split("-")[0]] || PWM_FLOW_TEXTS.en;
}

const PWM_FLOW_COLORS = ["#29b6f6", "#ff5252", "#ffd600", "#8c9eff", "#4f8cff", "#00e5ff",
  "#ffab00", "#00b8d4", "#7c83ff", "#9ccc65", "#ff7043", "#f06292"];

function pwmFlowToWatt(state) {
  if (!state) return null;
  const value = parseFloat(state.state);
  if (isNaN(value)) return null;
  const unit = String(state.attributes.unit_of_measurement || "W").trim();
  if (unit === "kW") return value * 1000;
  if (unit === "MW") return value * 1e6;
  return value;
}

function pwmFlowFormatPower(watts, language) {
  if (watts === null) return "—";
  // A non-breaking space keeps number and unit together (issue #106).
  if (Math.abs(watts) >= 1000) {
    return (watts / 1000).toLocaleString(language, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " kW";
  }
  return (Math.round(watts) || 0).toLocaleString(language) + " W";
}

function pwmFlowFormatState(hass, entityId, decimals) {
  const state = hass.states[entityId];
  if (!state) return "—";
  // Issue #118: a fixed number of decimals (e.g. SoC "97 %") -- only for a
  // numeric state; anything else (unavailable, text) is shown as HA does.
  const digits = decimals === undefined || decimals === null || decimals === "" ? NaN : Number(decimals);
  const value = Number(state.state);
  if (Number.isInteger(digits) && digits >= 0 && state.state !== "" && Number.isFinite(value)) {
    const language = (hass.locale && hass.locale.language) || hass.language || "en";
    const unit = state.attributes.unit_of_measurement;
    const text = value.toLocaleString(language, { minimumFractionDigits: digits, maximumFractionDigits: digits });
    return text + (unit ? " " + unit : "");
  }
  if (typeof hass.formatEntityState === "function") return hass.formatEntityState(state);
  const unit = state.attributes.unit_of_measurement;
  return state.state + (unit ? " " + unit : "");
}

/** `secondary` may be one entity_id, a list of them, or {entity, label} objects. */
function pwmFlowSecondaryList(secondary) {
  if (!secondary) return [];
  return (Array.isArray(secondary) ? secondary : [secondary])
    .map((s) => (typeof s === "string" ? { entity: s } : s))
    .filter((s) => s && s.entity);
}

function pwmFlowSecondaryText(hass, secondary) {
  return pwmFlowSecondaryList(secondary)
    .map((s) => (s.label ? s.label + " " : "") + pwmFlowFormatState(hass, s.entity, s.decimals))
    .join("\n");
}

/** Drop empty values so the saved YAML only holds what the user chose. */
function pwmFlowClean(object) {
  const result = {};
  Object.keys(object || {}).forEach((key) => {
    const value = object[key];
    if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) return;
    result[key] = value;
  });
  return result;
}

/** JSON with sorted keys, to recognise the editor's own config-changed echo. */
function pwmFlowStableJson(object) {
  return JSON.stringify(object, (key, value) => (value && typeof value === "object" && !Array.isArray(value)
    ? Object.keys(value).sort().reduce((r, k) => { r[k] = value[k]; return r; }, {}) : value));
}

/** The entity picker only returns ids -- keep labels and decimals set in YAML. */
function pwmFlowMergeSecondary(ids, old) {
  const previous = pwmFlowSecondaryList(old);
  return (ids || []).map((id) => {
    const found = previous.find((x) => x.entity === id);
    if (!found || (!found.label && found.decimals === undefined)) return id;
    return { ...found, entity: id };
  });
}

// Issue #113: the left column's fixed roles -- solar on top, grid in the
// middle, battery at the bottom -- recognised by PwMngt's own sensors when
// the device has no "role" of its own.
const PWM_FLOW_ROLES = ["pv", "grid", "battery"];
const PWM_FLOW_ROLE_KEYS = { pv_total: "pv", grid_power: "grid", battery_power: "battery" };

/**
 * Issue #113: dot speed (seconds per dot spacing) -- a lot faster with more
 * power, so the biggest flow stands out: 100 W ~3.6 s, 1 kW 2 s, 4.5 kW
 * ~0.7 s, 10 kW ~0.35 s.
 */
function pwmFlowDuration(watts) {
  return Math.max(0.3, Math.min(4, 4 / (1 + Math.abs(watts) / 1000)));
}

/**
 * Issue #113: how PV, grid and battery power split between each other and
 * the house (all W, >= 0). pv = production; grid > 0 buying, < 0 selling;
 * battery > 0 discharging, < 0 charging. Selling comes from the PV first,
 * then the battery; charging from the PV first, then the grid; the rest
 * goes to the house.
 */
function pwmFlowSplit(pv, grid, battery) {
  const p = Math.max(pv || 0, 0);
  const gridIn = Math.max(grid || 0, 0);
  const gridOut = Math.max(-(grid || 0), 0);
  const batteryOut = Math.max(battery || 0, 0);
  const batteryIn = Math.max(-(battery || 0), 0);
  const pvToGrid = Math.min(p, gridOut);
  const batteryToGrid = Math.min(batteryOut, gridOut - pvToGrid);
  const pvToBattery = Math.min(p - pvToGrid, batteryIn);
  const gridToBattery = Math.min(gridIn, batteryIn - pvToBattery);
  return {
    pvToGrid,
    batteryToGrid,
    pvToBattery,
    gridToBattery,
    pvToHouse: Math.max(p - pvToGrid - pvToBattery, 0),
    gridToHouse: Math.max(gridIn - gridToBattery, 0),
    batteryToHouse: Math.max(batteryOut - batteryToGrid, 0),
  };
}

class PwMPowerFlowCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    // Issue #115: the shadow root's children are created once and never
    // replaced -- card-mod puts its own <card-mod> element in here, and a
    // rebuild only redraws the .stage, so outside styling survives it.
    this.shadowRoot.innerHTML = `
      <style>${PWM_FLOW_CARD_STYLE}${PWM_STALE_STYLE}${PWM_HEADER_STATES_STYLE}</style>
      <ha-card>
        <div class="header"><span class="title"></span><span class="date"></span><div class="pwm-hs"></div></div>
        <div class="stage"></div>
        <div class="pwm-stale" style="display:none"></div>
      </ha-card>`;
  }

  // Issue #145: a sensor that stands still sends no update, so look again now and then.
  connectedCallback() {
    clearInterval(this._staleTimer);
    this._staleTimer = setInterval(() => this._update(), PWM_STALE_RECHECK_MS);
  }

  disconnectedCallback() {
    clearInterval(this._staleTimer);
  }

  static getConfigElement() {
    return document.createElement("pwm-power-flow-card-editor");
  }

  /**
   * Pre-filled from PwMngt's own sensors, which are already normalised
   * (pv_properties.power_sign()): Grid power + = buying and Battery power
   * + = discharging, i.e. both flow into the house when positive -- the
   * left column's default direction. House power includes the chargers,
   * so they are subtracted from the middle to make the picture add up.
   */
  static getStubConfig(hass) {
    const find = (device, key) => pwmFindEntityId(hass, device, "sensor", key);
    const side = [
      { key: "pv_total", icon: "mdi:solar-power-variant", color: "#ffd600" },
      { key: "grid_power", icon: "mdi:transmission-tower", color: "#29b6f6" },
      { key: "battery_power", icon: "mdi:home-battery", color: "#9ccc65" },
    ]
      .map((d) => ({
        entity: find("pv", d.key),
        placement: "side",
        role: PWM_FLOW_ROLE_KEYS[d.key],
        icon: d.icon,
        color: d.color,
      }))
      .filter((d) => d.entity);
    const chargers = pwmChargerIds(hass)
      .map((charger) => find(charger, "power"))
      .filter(Boolean)
      .map((entity) => ({ entity, icon: "mdi:ev-station", subtract: true }));
    const house = find("pv", "house_power");
    // Issue #178: with solar, grid and battery the middle is their balance,
    // which holds the inverter's own use too and always adds up with them.
    if (side.length === 3) {
      return { show_date: true, center: { entity: house || "", mode: "balance" }, devices: [...side, ...chargers] };
    }
    // Issue #176: House power leaves out the inverter's own use, so it is
    // added to the middle without a circle of its own.
    const ownUse = find("pv", "inverter_own_consumption");
    const extra = ownUse ? [{ entity: ownUse, icon: "mdi:solar-power", add: true, hide: true }] : [];
    if (house || side.length) {
      return { show_date: true, center: { entity: house || "" }, devices: [...side, ...chargers, ...extra] };
    }
    // PwMngt's PV device is not set up: suggest any power sensors instead.
    const power = Object.keys(hass.states).filter(
      (e) => e.startsWith("sensor.") && hass.states[e].attributes.device_class === "power"
    );
    return {
      show_date: true,
      center: { entity: power[0] || "" },
      devices: power.slice(1, 7).map((entity) => ({ entity })),
    };
  }

  setConfig(config) {
    if (!config) throw new Error(pwmFlowTexts(this._hass).invalidConfig);
    this._config = {
      min_power: 5,
      ...config,
      center: { ...(config.center || {}) },
      devices: Array.isArray(config.devices) ? config.devices : [],
    };
    // Issue #115: the left column's roles are looked up in hass.entities, so
    // building before hass arrives would only mean a second build right after.
    if (this._hass) {
      this._build();
      this._update();
    }
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._nodes) this._build();
    this._update();
  }

  getCardSize() {
    return 9;
  }

  /** Lays out the SVG lines and circles; `visible` hides devices below hide_below. */
  _build(visible) {
    const c = this._config;
    if (!c) return;
    visible = visible || c.devices.map(() => true);
    const roles = this._sideRoles();
    this._visibleKey = this._layoutKey(visible, roles);
    const side = [];
    const ring = [];
    const beside = [];
    c.devices.forEach((d, i) => {
      if (!visible[i]) return;
      if (d.placement === "side") side.push(i);
      else if (d.placement === "grid") beside.push(i);
      else ring.push(i);
    });
    const hasSide = side.length > 0;
    const NS = Math.max(12, Math.min(40, Number(c.node_size) || 26)); // wanted circle size
    const CD = Math.max(16, Math.min(40, Number(c.center_size) || 32)); // house diameter
    const CR = CD / 2;
    const TS = Math.max(50, Math.min(200, Number(c.text_size) || 100)) / 100; // text scale
    const IS = Math.max(50, Math.min(200, Number(c.icon_size) || 100)) / 100; // icon scale
    // Issue #114: a factor on the time a dot takes -- higher is slower.
    this._flowTime = Math.max(25, Math.min(400, Number(c.flow_time) || 100)) / 100;
    // A name on an arc above the circle needs room above the top circles (LH).
    const ARC = !!c.name_on_arc;
    const LH = ARC ? NS * 0.11 * TS + 1.5 : 0;
    const centerColor = c.center.color || "#29b6f6";

    // Issue #113: with solar, grid and battery recognised (each side device
    // has its own role) they keep fixed places and get lines between each other.
    const sideRoles = side.map((i) => roles[i]);
    const fixed = side.length > 0 && sideRoles.every(Boolean) && new Set(sideRoles).size === sideRoles.length;
    // Issue #119: one device by the grid, outside the house (e.g. a tenant),
    // sits to the right of the solar and hangs off the grid circle -- without
    // their fixed places (or for a second one) it joins the ring instead.
    const besideIndex = fixed && sideRoles.includes("grid") && sideRoles.includes("pv") ? beside[0] : undefined;
    beside.forEach((i) => { if (i !== besideIndex) ring.push(i); });
    ring.sort((a, b) => a - b);
    this._besideIndex = besideIndex;
    // Issue #114: the "cross" layout needs the fixed roles and room for at
    // most four other devices.
    const cross = c.layout === "cross" && fixed && ring.length <= 4;
    this._roleIndex = {};
    const geometry = [];
    const links = {};
    let VW, HX, HY;

    if (cross) {
      // Like the classic power flow card: grid to the left, solar above and
      // the battery below the next column, the house in the third, two
      // devices in the corners to its right and two more above/below it.
      side.forEach((i) => (this._roleIndex[roles[i]] = i));
      const D = Math.min(NS, (82 - LH) / 2);
      const R = D / 2;
      HY = 50 + LH / 2;
      // The other devices: room for them (and their names) above and below
      // the house, so a little smaller when the house is big.
      const RC = Math.max(4, Math.min(R, (HY - CR - 4 - 2 * LH) / 2 + 1, (96 - HY - CR - LH) / 2 + 1));
      const GAP = 1.45 * Math.max(D, R + CR); // between the columns' centres
      const GX = R + 1;
      const MX = GX + GAP;
      HX = MX + GAP;
      const RX = HX + GAP;
      VW = (ring.length ? RX + R : HX + CR) + 1;
      const top = { x: MX, y: 1 + LH + R, d: D };
      const bottom = { x: MX, y: 99 - R, d: D };
      const left = { x: GX, y: HY, d: D };
      const places = { pv: top, grid: left, battery: bottom };
      // A point on the house's left (-1) or right (+1) side, dy above (-) or below (+) its centre.
      const houseSide = (dir, dy) => [HX + dir * Math.sqrt(Math.max(CR * CR - dy * dy, 0)), HY + dy];
      side.forEach((i) => {
        const g = places[roles[i]];
        let p;
        // Drawn from the house outwards, like the column's lines.
        if (roles[i] === "grid") {
          p = `M${HX - CR} ${HY} L${g.x + R} ${g.y}`;
        } else {
          const up = roles[i] === "pv" ? -1 : 1;
          const [ex, ey] = houseSide(-1, up * CR * 0.4);
          const sx = g.x + R * 0.5, sy = g.y - up * R * 0.87;
          p = `M${ex} ${ey} Q${sx} ${ey} ${sx} ${sy}`;
        }
        geometry[i] = { ...g, p };
      });
      // Top right and bottom right first, as big as the others with a line
      // long enough for the dots (#114), then right above and below the house.
      const extras = [1 + LH + R, 99 - R].map((y) => {
        const dx = RX - HX, dy = y - HY, len = Math.hypot(dx, dy) || 1;
        const ux = dx / len, uy = dy / len;
        return { x: RX, y, d: D, p: `M${HX + ux * CR} ${HY + uy * CR} L${RX - ux * R} ${y - uy * R}` };
      });
      const topY = 1 + LH + RC, bottomY = 99 - RC;
      extras.push(
        { x: HX, y: topY, d: 2 * RC, p: `M${HX} ${HY - CR} L${HX} ${topY + RC}` },
        { x: HX, y: bottomY, d: 2 * RC, p: `M${HX} ${HY + CR} L${HX} ${bottomY - RC}` },
      );
      ring.forEach((i, k) => (geometry[i] = extras[k]));
      // The lines between solar, grid and battery, drawn from the first to the second.
      const has = (role) => this._roleIndex[role] !== undefined;
      if (has("pv") && has("grid")) {
        const sx = top.x - R * 0.5, sy = top.y + R * 0.87;
        const ex = left.x + R * 0.94, ey = left.y - R * 0.35;
        links.pv_grid = `M${sx} ${sy} Q${sx} ${ey} ${ex} ${ey}`;
      }
      if (has("grid") && has("battery")) {
        const sx = left.x + R * 0.94, sy = left.y + R * 0.35;
        const ex = bottom.x - R * 0.5, ey = bottom.y - R * 0.87;
        links.grid_battery = `M${sx} ${sy} Q${ex} ${sy} ${ex} ${ey}`;
      }
      if (has("pv") && has("battery")) {
        links.pv_battery = `M${top.x} ${top.y + R} L${bottom.x} ${bottom.y - R}`;
      }
    } else {
      VW = hasSide ? 140 : 100; // viewBox width (the height is always 100)
      HX = hasSide ? 86 : 50; // the house's centre
      HY = 50 + LH / 2; // moved down so the top circle's name fits above it

      // Ring: a full circle -- or a 240° arc to the right when there is a left column.
      const nr = ring.length;
      const span = hasSide ? (240 * Math.PI) / 180 : 2 * Math.PI;
      const ringStep = nr ? span / nr : 0;
      // The circles must fit vertically (0..100) and not touch the house.
      let ORBIT = 39;
      let D = nr ? Math.min(NS, 2 * ORBIT * Math.sin(Math.min(ringStep, Math.PI) / 2) * 0.9) : NS;
      ORBIT = Math.min(ORBIT, 49 - D / 2 - LH / 2);
      ORBIT = Math.max(ORBIT, CR + D / 2 + 4);
      D = Math.min(D, 2 * (49 - ORBIT - LH / 2));
      const R = D / 2;

      // Left column: solar on top, grid in the middle moved a little right,
      // battery at the bottom (#113).
      const ns = side.length;
      const slots = fixed ? PWM_FLOW_ROLES.length : ns;
      let sideTop = 18 + LH / 2;
      let sideStep = slots > 1 ? (82 - sideTop) / (slots - 1) : 0;
      let DS = slots > 1 ? Math.min(NS, sideStep * 0.9 - LH) : NS;
      if (slots > 1 && NS > DS) {
        // Issue #114: bigger circles than that spacing allows -- use the full
        // height, with just room for the names between them.
        DS = Math.min(NS, (98 - slots * LH - 2 * (slots - 1)) / slots);
        sideTop = 1 + LH + DS / 2;
        sideStep = DS + LH + 2;
      }
      const RS = DS / 2;
      const SX = RS + 1;
      const GRID_SHIFT = fixed ? DS * 0.45 : 0;

      ring.forEach((i, k) => {
        const angle = hasSide ? -span / 2 + (k + 0.5) * ringStep : -Math.PI / 2 + k * ringStep;
        const cos = Math.cos(angle);
        const sin = Math.sin(angle);
        geometry[i] = {
          x: HX + ORBIT * cos, y: HY + ORBIT * sin, d: D,
          p: `M${HX + CR * cos} ${HY + CR * sin} L${HX + (ORBIT - R) * cos} ${HY + (ORBIT - R) * sin}`,
        };
      });
      side.forEach((i, k) => {
        const slot = fixed ? PWM_FLOW_ROLES.indexOf(roles[i]) : k;
        const y = fixed || ns > 1 ? sideTop + slot * sideStep : 50;
        const x = fixed && roles[i] === "grid" ? SX + GRID_SHIFT : SX;
        if (fixed) this._roleIndex[roles[i]] = i;
        // Where the line meets the house's left side, spread by height.
        const ea = Math.PI - ((y - HY) / 50) * 0.75;
        const ex = HX + CR * Math.cos(ea);
        const ey = HY + CR * Math.sin(ea);
        const sx = x + RS;
        const dx = ex - sx;
        geometry[i] = {
          x, y, d: DS,
          // Drawn from the house outwards, the same direction as the ring's lines.
          p: `M${ex} ${ey} C${ex - dx * 0.45} ${ey} ${sx + dx * 0.55} ${y} ${sx} ${y}`,
        };
      });

      // Issue #113: the lines between solar, grid and battery (drawn from the
      // first to the second; dots run backwards for the other way).
      const at = (role) => geometry[this._roleIndex[role]];
      const edge = (from, to) => {
        const dx = to.x - from.x, dy = to.y - from.y, len = Math.hypot(dx, dy) || 1;
        return [from.x + (dx / len) * RS, from.y + (dy / len) * RS];
      };
      if (at("pv") && at("grid")) {
        const [ax, ay] = edge(at("pv"), at("grid")), [bx, by] = edge(at("grid"), at("pv"));
        links.pv_grid = `M${ax} ${ay} L${bx} ${by}`;
      }
      if (at("grid") && at("battery")) {
        const [ax, ay] = edge(at("grid"), at("battery")), [bx, by] = edge(at("battery"), at("grid"));
        links.grid_battery = `M${ax} ${ay} L${bx} ${by}`;
      }
      if (at("pv") && at("battery")) {
        // Down the left side, outside the grid circle (moved right for room).
        const pv = at("pv"), bat = at("battery");
        const ax = pv.x - RS * 0.8, ay = pv.y + RS * 0.6;
        const bx = bat.x - RS * 0.8, by = bat.y - RS * 0.6;
        links.pv_battery = `M${ax} ${ay} C${ax - 2} ${ay + 12} ${bx - 2} ${by - 12} ${bx} ${by}`;
      }
    }
    // Issue #119: the device by the grid sits to the right of the solar, with
    // a line from the grid circle.
    if (besideIndex !== undefined) {
      const sun = geometry[this._roleIndex.pv];
      const g = geometry[this._roleIndex.grid];
      const r = g.d / 2;
      if (cross) {
        // Top left, above the grid and beside the solar -- smaller if needed
        // to leave room for the grid's name.
        const rt = Math.max(4, Math.min(r, (g.y - r - 2 * LH - 3) / 2));
        const y = 1 + LH + rt;
        geometry[besideIndex] = {
          x: g.x, y, d: 2 * rt,
          p: `M${g.x + r * 0.71} ${g.y - r * 0.71} L${g.x + rt * 0.71} ${y + rt * 0.71}`,
        };
      } else {
        // A little smaller and higher than the solar, so the solar's line to
        // the house can pass below it (and above the grid's name).
        const rs = sun.d / 2;
        const rt = rs * 0.75;
        const x = sun.x + rs + 2.5 + rt;
        const y = sun.y - rs + rt;
        const dx = x - g.x, dy = y - g.y, len = Math.hypot(dx, dy) || 1;
        geometry[besideIndex] = {
          x, y, d: 2 * rt,
          p: `M${g.x + (dx / len) * r} ${g.y + (dy / len) * r} L${x - (dx / len) * rt} ${y - (dy / len) * rt}`,
        };
        // The solar's line to the house leaves 30° below its right side.
        const ea = Math.PI - ((sun.y - HY) / 50) * 0.75;
        const ex = HX + CR * Math.cos(ea), ey = HY + CR * Math.sin(ea);
        const px = sun.x + rs * 0.87, py = sun.y + rs * 0.5;
        sun.p = `M${ex} ${ey} C${ex - (ex - px) * 0.45} ${ey} ${px + (ex - px) * 0.4} ${py} ${px} ${py}`;
      }
    }
    // Issue #121: the way to the house at each circle, along its own line --
    // the line is drawn from the house outwards, so it is the end's tangent
    // (the last point minus the one before it), rounded to an arrow.
    this._toHouse = [];
    geometry.forEach((g, i) => {
      if (!g) return;
      const n = g.p.match(/-?\d+(\.\d+)?(e-?\d+)?/g).map(Number);
      const dx = n[n.length - 4] - n[n.length - 2];
      const dy = n[n.length - 3] - n[n.length - 1];
      this._toHouse[i] = Math.abs(dx) >= Math.abs(dy) ? (dx > 0 ? "right" : "left") : (dy > 0 ? "down" : "up");
    });
    const pct = (x) => (x / VW) * 100;

    // The name follows the circle: a 270° arc from bottom-left over the top to
    // bottom-right, centred at the top, so long names still have room.
    const arcLabel = (id, x, y, d, scale) => {
      const size = d * scale * TS;
      const ra = d / 2 + 0.8;
      const a = (3 * Math.PI) / 4;
      const sx = x - ra * Math.sin(a), sy = y - ra * Math.cos(a);
      const ex = x + ra * Math.sin(a);
      return `<path id="arc-${id}" d="M${sx} ${sy} A${ra} ${ra} 0 1 1 ${ex} ${sy}" fill="none"/>
        <text class="arc-name" data-arc="${id}" font-size="${size}" text-anchor="middle"><textPath href="#arc-${id}" startOffset="50%"></textPath></text>`;
    };
    let labels = ARC ? arcLabel("c", HX, HY, CD, 0.10) : "";
    let svg = "";
    let nodes = "";
    c.devices.forEach((d, i) => {
      const g = geometry[i];
      if (!g) return; // hidden
      const color = d.color || PWM_FLOW_COLORS[i % PWM_FLOW_COLORS.length];
      svg += `<g class="line" data-i="${i}" style="--c:${color}"><path class="base" d="${g.p}"/><path class="dots" d="${g.p}"/></g>`;
      if (ARC) labels += arcLabel(i, g.x, g.y, g.d, 0.11);
      nodes += `<div class="node dev" data-i="${i}" style="left:${pct(g.x)}%;top:${g.y}%;width:${pct(g.d)}%;--c:${color}">
        <ha-icon></ha-icon><div class="val"><ha-icon class="dir"></ha-icon><span></span></div><div class="name"></div><div class="sec"></div></div>`;
    });

    // Faint in the first end's colour until power runs on it.
    const linkColor = (role) => {
      const i = this._roleIndex[role];
      return c.devices[i].color || PWM_FLOW_COLORS[i % PWM_FLOW_COLORS.length];
    };
    Object.keys(links).forEach((key) => {
      const color = linkColor(key.split("_")[0]);
      svg = `<g class="line link" data-link="${key}" style="--c:${color}"><path class="base" d="${links[key]}"/><path class="dots" d="${links[key]}"/></g>` + svg;
    });

    const stage = this.shadowRoot.querySelector(".stage");
    // Issue #120: a smaller drawing, centred -- the text follows its width.
    const SC = Math.max(50, Math.min(100, Number(c.scale) || 100));
    stage.style.cssText = `width:${SC}%;aspect-ratio:${VW}/100;max-width:${VW * 6.4}px;--k:${100 / VW};--ts:${TS};--is:${IS}`;
    // Issue #114: the extra lines (e.g. the SoC) above the icon instead of below the value.
    stage.classList.toggle("sec-above", !!c.secondary_above);
    // Issue #120: the extra lines in the same size and weight as the power value.
    stage.classList.toggle("sec-value", c.secondary_size === "value");
    // Issue #120: the header like the other cards' (normal weight) when a size is set.
    const header = this.shadowRoot.querySelector(".header");
    const headerSize = Number(c.header_size);
    header.style.fontSize = headerSize > 0 ? headerSize + "px" : "";
    header.style.fontWeight = headerSize > 0 ? "400" : "";
    stage.innerHTML = `
      <svg viewBox="0 0 ${VW} 100">${svg}<g class="labels">${labels}</g></svg>
      <div class="node center" style="left:${pct(HX)}%;top:${HY}%;width:${pct(CD)}%;--c:${centerColor}">
        <ha-icon></ha-icon><div class="val"><ha-icon class="dir"></ha-icon><span></span></div><div class="name"></div><div class="sec"></div>
      </div>
      ${nodes}`;

    const pick = (el, id) => ({
      el,
      arc: this.shadowRoot.querySelector(`.arc-name[data-arc="${id}"] textPath`),
      icon: el.querySelector("ha-icon"),
      val: el.querySelector(".val span"),
      dir: el.querySelector(".val .dir"),
      name: el.querySelector(".name"),
      sec: el.querySelector(".sec"),
    });
    const background = c.background || "#000";
    const card = this.shadowRoot.querySelector("ha-card");
    card.style.setProperty("--pwm-flow-card-bg",
      background === "theme" ? "var(--ha-card-background, var(--card-background-color))" : background);
    // On the theme's own (often light) background the white text would vanish
    // and the dark circles look heavy -- follow the theme's colours instead.
    card.classList.toggle("themed", background === "theme" || background === "transparent");
    this._nodes = [];
    this._lines = [];
    this.shadowRoot.querySelectorAll(".node.dev").forEach((el) => (this._nodes[+el.dataset.i] = pick(el, el.dataset.i)));
    this.shadowRoot.querySelectorAll(".line[data-i]").forEach((el) => (this._lines[+el.dataset.i] = el));
    this._links = {};
    this.shadowRoot.querySelectorAll(".line[data-link]").forEach((el) => (this._links[el.dataset.link] = el));
    this._linkDurations = {};
    this._center = pick(this.shadowRoot.querySelector(".node.center"), "c");
    this._durations = [];

    this._nodes.forEach((node, i) =>
      node && node.el.addEventListener("click", () => this._moreInfo(c.devices[i].entity))
    );
    this._center.el.addEventListener("click", () => this._moreInfo(c.center.entity));
  }

  /**
   * Issue #178: the house as solar + grid + battery (their share to the house,
   * so the device by the grid is already left out) minus the devices marked
   * "subtract". "add" devices are ignored -- the balance already holds them.
   * Null when the left column has no roles or one of them can't be read.
   */
  _balanceWatts(split, powers) {
    const roleIndexes = Object.values(this._roleIndex || {});
    if (!split || !roleIndexes.length || roleIndexes.some((i) => powers[i] === null)) return null;
    const subtracted = this._config.devices.reduce(
      (sum, d, i) => (d.subtract && powers[i] !== null && !roleIndexes.includes(i) ? sum + powers[i] : sum), 0);
    return Math.max(0, split.pvToHouse + split.gridToHouse + split.batteryToHouse - subtracted);
  }

  /** Issue #113: each device's left-column role (pv/grid/battery) or null. */
  _sideRoles() {
    const entities = (this._hass && this._hass.entities) || {};
    return this._config.devices.map((d) => {
      if (d.placement !== "side") return null;
      if (PWM_FLOW_ROLES.includes(d.role)) return d.role;
      const entry = entities[d.entity];
      return entry && entry.platform === PWM_DOMAIN ? PWM_FLOW_ROLE_KEYS[entry.translation_key] || null : null;
    });
  }

  _layoutKey(visible, roles) {
    return visible.join() + "|" + roles.join();
  }

  /** Issue #113: start or speed up a line's dots -- only on a real change,
   * since resetting --dur restarts the animation. */
  _animate(line, cache, key, watts, inward) {
    line.classList.add("active");
    line.classList.toggle("in", inward);
    const duration = pwmFlowDuration(watts) * (this._flowTime || 1);
    if (!cache[key] || Math.abs(cache[key] - duration) / cache[key] > 0.12) {
      cache[key] = duration;
      line.style.setProperty("--dur", duration.toFixed(2) + "s");
    }
  }

  /**
   * Issue #121: with direction_display "arrow" the grid and the battery (and
   * any other device below zero) show an arrow towards the house when power
   * flows into it, away from it otherwise -- never for the solar, the device
   * by the grid or anything without power flowing.
   */
  _arrow(d, i, watts, min) {
    const mode = d.direction_display || this._config.direction_display || "sign";
    if (mode !== "arrow" || watts === null || watts === 0 || Math.abs(watts) < min) return null;
    if (i === this._besideIndex || !this._toHouse || !this._toHouse[i]) return null;
    const role = Object.keys(this._roleIndex || {}).find((r) => this._roleIndex[r] === i);
    if (role === "pv" || (role !== "grid" && role !== "battery" && watts > 0)) return null;
    const positiveIn = d.flow ? d.flow === "in" : d.placement === "side";
    const intoHouse = positiveIn ? watts > 0 : watts < 0;
    const opposite = { up: "down", down: "up", left: "right", right: "left" };
    return intoHouse ? this._toHouse[i] : opposite[this._toHouse[i]];
  }

  _moreInfo(entityId) {
    if (!entityId) return;
    const event = new Event("hass-more-info", { bubbles: true, composed: true });
    event.detail = { entityId };
    this.dispatchEvent(event);
  }

  /** Issue #145: dims the circles whose sensor stands still and says so below the drawing. */
  _markStale() {
    const h = this._hass;
    const minutes = pwmStaleMinutes(this._config);
    const lines = [];
    const mark = (node, cfg) => {
      const since = cfg.entity ? pwmStaleSince(h.states[cfg.entity], minutes) : null;
      node.el.classList.toggle("stale", !!since);
      if (since) lines.push(pwmStaleLine(h, pwmEntityName(h, cfg.entity, cfg.name), since));
    };
    mark(this._center, this._config.center);
    this._config.devices.forEach((d, i) => this._nodes[i] && mark(this._nodes[i], d));
    pwmShowStaleLines(this.shadowRoot.querySelector(".pwm-stale"), lines);
  }

  /** `arrow` (#121): "up"/"down"/"left"/"right" shows the power without its sign behind that arrow. */
  _fill(node, cfg, watts, language, defaultIcon, arrow) {
    const state = this._hass.states[cfg.entity];
    node.icon.setAttribute("icon", cfg.icon || (state && state.attributes.icon) || defaultIcon);
    node.val.textContent = pwmFlowFormatPower(arrow && watts !== null ? Math.abs(watts) : watts, language);
    if (arrow) node.dir.setAttribute("icon", "mdi:arrow-" + arrow);
    node.dir.style.display = arrow ? "" : "none";
    const name = cfg.hide_name ? "" : cfg.name || (state && state.attributes.friendly_name) || "";
    // With name_on_arc the name sits on the arc above the circle instead of inside it.
    if (node.arc) node.arc.textContent = name;
    node.name.textContent = node.arc ? "" : name;
    node.name.style.display = name && !node.arc ? "" : "none";
    const secondary = pwmFlowSecondaryText(this._hass, cfg.secondary);
    node.sec.textContent = secondary;
    node.sec.style.display = secondary ? "" : "none";
  }

  _devicePower(device) {
    let watts = pwmFlowToWatt(this._hass.states[device.entity]);
    if (watts !== null && device.invert) watts = -watts;
    return watts;
  }

  _update() {
    const h = this._hass;
    const c = this._config;
    if (!h || !c || !this._nodes) return;
    const language = (h.locale && h.locale.language) || h.language || "en";
    const min = Number(c.min_power) || 0;

    // Hide devices below their hide_below limit -- rebuild when that changes.
    // Issue #176: a device with "hide" only counts in the house's value.
    const powers = c.devices.map((d) => this._devicePower(d));
    const visible = c.devices.map((d, i) => {
      if (d.hide) return false;
      const limit = Number(d.hide_below);
      if (!(limit > 0)) return true;
      return powers[i] !== null && Math.abs(powers[i]) >= limit;
    });
    if (this._layoutKey(visible, this._sideRoles()) !== this._visibleKey) this._build(visible);

    // Issue #113: with solar, grid and battery in fixed places, their power
    // is split between each other and the house (positive = into the house,
    // the left column's default direction).
    const role = (name) => (this._roleIndex ? this._roleIndex[name] : undefined);
    const inward = (i) => {
      if (i === undefined || powers[i] === null) return 0;
      return c.devices[i].flow === "out" ? -powers[i] : powers[i];
    };
    // Issue #119: the device by the grid (consumption > 0). When the grid
    // circle's meter counts it too, only the rest of the grid is the house's.
    const bi = this._besideIndex;
    const byGrid = bi !== undefined && powers[bi] !== null
      ? Math.max(0, c.devices[bi].flow === "in" ? -powers[bi] : powers[bi])
      : 0;
    const gridCounted = bi !== undefined && c.devices[bi].grid_counted !== false;
    const split = this._roleIndex && Object.keys(this._roleIndex).length
      ? pwmFlowSplit(inward(role("pv")), inward(role("grid")) - (gridCounted ? byGrid : 0), inward(role("battery")))
      : null;
    // What the house sells covers it first (solar, then battery); the rest comes from the grid.
    let byGridSource = "grid";
    if (split && bi !== undefined) {
      const fromPv = Math.min(split.pvToGrid, byGrid);
      const fromBattery = Math.min(split.batteryToGrid, byGrid - fromPv);
      const fromGrid = byGrid - fromPv - fromBattery;
      const most = Math.max(fromPv, fromBattery, fromGrid);
      byGridSource = most === fromPv ? "pv" : most === fromBattery ? "battery" : "grid";
    }
    const color = (i) => (i === undefined ? "#fff" : c.devices[i].color || PWM_FLOW_COLORS[i % PWM_FLOW_COLORS.length]);
    const houseShare = {};
    if (split) {
      if (role("pv") !== undefined) houseShare[role("pv")] = split.pvToHouse;
      if (role("grid") !== undefined) houseShare[role("grid")] = split.gridToHouse;
      if (role("battery") !== undefined) houseShare[role("battery")] = split.batteryToHouse;
    }

    const title = this.shadowRoot.querySelector(".title");
    const date = this.shadowRoot.querySelector(".date");
    title.textContent = c.title || "";
    let dateText = "";
    if (c.show_date) {
      dateText = new Date().toLocaleDateString(language, { weekday: "long", day: "numeric", month: "long" });
      dateText = dateText.charAt(0).toUpperCase() + dateText.slice(1);
    }
    date.textContent = dateText;
    title.style.display = c.title ? "" : "none";
    // Issue #180: numbers in the header, to the right of the title and date.
    const states = this.shadowRoot.querySelector(".pwm-hs");
    pwmRenderHeaderStates(states, h, c.header_entities, (entity) => {
      if (entity === c.center.entity) return c.center.color || "#29b6f6";
      const i = c.devices.findIndex((d) => d.entity === entity);
      return i < 0 ? "" : color(i);
    });
    const hasStates = states.childElementCount > 0;
    const header = this.shadowRoot.querySelector(".header");
    header.classList.toggle("has-states", hasStates);
    header.style.display = c.title || dateText || hasStates ? "" : "none";

    // The middle shows the house's power minus the devices marked "subtract"
    // and plus those marked "add" (#176, e.g. the inverter's own use, which
    // House power leaves out) -- display only. Issue #178: in "balance" mode
    // it is what solar, grid and battery send into the house, so it always
    // adds up with them; the sensor is the fallback when they can't be read.
    const balance = c.center.mode === "balance" ? this._balanceWatts(split, powers) : null;
    let centerWatts = balance !== null ? balance : pwmFlowToWatt(h.states[c.center.entity]);
    if (centerWatts !== null && balance === null) {
      const adjustment = c.devices.reduce((sum, d, i) => {
        if (powers[i] === null) return sum;
        if (d.add) return sum + powers[i];
        return d.subtract ? sum - powers[i] : sum;
      }, 0);
      if (adjustment) centerWatts = Math.max(0, centerWatts + adjustment);
    }
    this._fill(this._center, { ...c.center, hide_name: c.center.hide_name ?? !c.center.name }, centerWatts, language, "mdi:home");

    c.devices.forEach((d, i) => {
      if (!this._nodes[i]) return; // hidden
      const watts = powers[i];
      this._fill(this._nodes[i], d, watts, language, "mdi:flash", this._arrow(d, i, watts, min));

      const line = this._lines[i];
      const active = watts !== null && Math.abs(watts) >= min;
      this._nodes[i].el.classList.toggle("idle", !active);
      // Issue #113: solar/grid/battery's line to the house only carries the
      // house's share -- the rest runs on the lines between them.
      const share = houseShare[i];
      const amount = i === bi ? byGrid : share !== undefined ? share : watts;
      // Issue #119: the grid's line to the device by the grid takes the colour
      // of where most of its power comes from.
      if (i === bi) {
        const from = role(byGridSource);
        line.style.setProperty("--c", amount && from !== undefined ? color(from) : color(i));
      }
      if (amount === null || !(Math.abs(amount) >= min) || amount === 0) {
        line.classList.remove("active");
        return;
      }
      let towardsHouse = d.flow ? d.flow === "in" : d.placement === "side";
      if (share !== undefined) towardsHouse = true;
      else if (i === bi) towardsHouse = false; // drawn from the grid out to the device
      else if (watts < 0) towardsHouse = !towardsHouse;
      this._animate(line, this._durations, i, amount, towardsHouse);
    });
    this._markStale();

    // Issue #113: the lines between solar, grid and battery, in the colour
    // of where the power comes from.
    const flows = {
      pv_grid: split ? [split.pvToGrid, 0] : [0, 0],
      grid_battery: split ? [split.gridToBattery, split.batteryToGrid] : [0, 0],
      pv_battery: split ? [split.pvToBattery, 0] : [0, 0],
    };
    const ends = { pv_grid: ["pv", "grid"], grid_battery: ["grid", "battery"], pv_battery: ["pv", "battery"] };
    Object.keys(this._links || {}).forEach((key) => {
      const line = this._links[key];
      const [forward, backward] = flows[key];
      const watts = Math.max(forward, backward);
      if (!(watts >= min) || watts === 0) {
        line.classList.remove("active");
        return;
      }
      const reverse = backward > forward;
      line.style.setProperty("--c", color(role(ends[key][reverse ? 1 : 0])));
      this._animate(line, this._linkDurations, key, watts, reverse);
    });
  }
}

const PWM_FLOW_CARD_STYLE = `
  :host { --pwm-flow-bg: #000; --pwm-flow-fg: #fff; }
  ha-card { padding: 12px; overflow: hidden; background: var(--pwm-flow-card-bg, var(--pwm-flow-bg));
            font-family: var(--pwm-flow-font, Montserrat, var(--ha-font-family-body, Roboto), sans-serif); }
  .header { display:flex; flex-wrap:wrap; justify-content:space-between; gap:4px 12px; padding:0 4px 4px;
            font-size:1.25em; font-weight:500; color:var(--pwm-flow-fg); }
  .header.has-states { justify-content:flex-start; align-items:flex-start; }
  .stage { position:relative; width:100%; margin:0 auto; container-type:inline-size; }
  svg { position:absolute; inset:0; width:100%; height:100%; overflow:visible; }
  .line path { fill:none; stroke:var(--c); }
  .line .base { stroke-width:.3; opacity:.3; transition:opacity .4s; }
  .line.active .base { opacity:.9; stroke-width:.4; }
  .line .dots { stroke-width:1.8; stroke-linecap:round; stroke-dasharray:0 5; opacity:0; }
  .line.active .dots { opacity:1; animation:pwm-flow var(--dur,1.5s) linear infinite; }
  .line.active.in .dots { animation-direction:reverse; }
  ha-card.themed { --pwm-flow-fg: var(--primary-text-color);
                   --pwm-flow-node-base: var(--ha-card-background, var(--card-background-color, #fff)); }
  ha-card.themed .node {
    background: radial-gradient(circle at 50% 40%, color-mix(in srgb, var(--c) 14%, var(--pwm-flow-node-base)) 0%,
                color-mix(in srgb, var(--c) 6%, var(--pwm-flow-node-base)) 75%); }
  .arc-name { fill:var(--pwm-flow-fg); font-weight:500; letter-spacing:.03em; }
  @keyframes pwm-flow { from { stroke-dashoffset:0; } to { stroke-dashoffset:-5; } }
  .node { position:absolute; transform:translate(-50%,-50%); aspect-ratio:1/1; border-radius:50%;
          box-sizing:border-box; border:calc(.45cqw * var(--k,1)) solid var(--c);
          background: radial-gradient(circle at 50% 40%, color-mix(in srgb, var(--c) 12%, #07090c) 0%,
                      color-mix(in srgb, var(--c) 5%, #030405) 75%);
          box-shadow: 0 0 calc(.9cqw * var(--k,1)) color-mix(in srgb, var(--c) 45%, transparent);
          display:flex; flex-direction:column; align-items:center; justify-content:center;
          text-align:center; padding:calc(1.6cqw * var(--k,1)); overflow:hidden; cursor:pointer;
          color:var(--pwm-flow-fg); -webkit-font-smoothing:antialiased; }
  /* Text scales with the circle's own size. */
  .node { container-type:inline-size; }
  .node ha-icon { --mdc-icon-size:calc(24cqw * var(--is,1)); color:var(--pwm-flow-fg); margin-bottom:2cqw; }
  /* --ts is the card's text_size option (1 = 100 %). */
  .val { font-weight:600; font-size:calc(16cqw * var(--ts,1)); line-height:1.15; white-space:nowrap; letter-spacing:.02em; }
  .val .dir { --mdc-icon-size:1em; width:1em; height:1em; margin-right:.12em; vertical-align:-.12em; }
  .name, .sec { font-size:calc(11cqw * var(--ts,1)); line-height:1.2; white-space:pre-line; }
  .name { font-weight:500; max-width:100%; overflow-wrap:anywhere; }
  .sec { font-weight:500; opacity:.92; }
  .center ha-icon { --mdc-icon-size:calc(24cqw * var(--is,1)); }
  .sec-above .sec { order:-1; margin-bottom:1cqw; }
  .sec-value .sec { font-weight:600; opacity:1; font-size:calc(16cqw * var(--ts,1)); line-height:1.15;
                    letter-spacing:.02em; white-space:pre; }
  .sec-value .center .sec { font-size:calc(14cqw * var(--ts,1)); }
  .center .val { font-size:calc(14cqw * var(--ts,1)); }
  .center .name, .center .sec { font-size:calc(10cqw * var(--ts,1)); }
  /* Issue #145: the sensor behind this circle stands still. */
  .node.stale { border-style:dashed; opacity:.55; }
`;

pwmDefine("pwm-power-flow-card", PwMPowerFlowCard);

/** Built per render: the layout dropdown follows the user's language. */
function pwmFlowGeneralSchema(t) {
  return [
    { type: "grid", name: "", schema: [
      { name: "title", selector: { text: {} } },
      { name: "background", selector: { text: {} } },
    ] },
    { name: "layout", selector: { select: { mode: "dropdown", options: [
      { value: "column", label: t.layoutColumn },
      { value: "cross", label: t.layoutCross },
    ] } } },
    { type: "grid", name: "", schema: [
      { name: "show_date", selector: { boolean: {} } },
      { name: "min_power", selector: { number: { min: 0, max: 1000, mode: "box", unit_of_measurement: "W" } } },
      { name: "stale_minutes", selector: { number: { min: 0, max: 1440, mode: "box", unit_of_measurement: "min" } } },
      { name: "node_size", selector: { number: { min: 12, max: 40, step: 1, mode: "slider" } } },
      { name: "center_size", selector: { number: { min: 16, max: 40, step: 1, mode: "slider" } } },
      { name: "text_size", selector: { number: { min: 50, max: 200, step: 5, mode: "slider" } } },
      { name: "icon_size", selector: { number: { min: 50, max: 200, step: 5, mode: "slider" } } },
      { name: "flow_time", selector: { number: { min: 25, max: 400, step: 5, mode: "slider" } } },
      { name: "name_on_arc", selector: { boolean: {} } },
      { name: "secondary_above", selector: { boolean: {} } },
      { name: "header_size", selector: { number: { min: 10, max: 40, mode: "box", unit_of_measurement: "px" } } },
      { name: "scale", selector: { number: { min: 50, max: 100, step: 1, mode: "slider" } } },
    ] },
    { name: "secondary_size", selector: { select: { mode: "dropdown", options: [
      { value: "small", label: t.secondarySmall },
      { value: "value", label: t.secondaryValue },
    ] } } },
    { name: "direction_display", selector: { select: { mode: "dropdown", options: [
      { value: "sign", label: t.directionSign },
      { value: "arrow", label: t.directionArrow },
    ] } } },
  ];
}

/** Built per render: the dropdown labels follow the user's language. */
function pwmFlowCenterSchema(t) {
  return [
    { name: "entity", selector: { entity: {} } },
    // Issue #178: "balance" saves `mode: balance`; the sensor is the default and left out.
    { name: "mode", selector: { select: { mode: "dropdown", options: [
      { value: "sensor", label: t.centerSensor },
      { value: "balance", label: t.centerBalance },
    ] } } },
    { type: "grid", name: "", schema: [
      { name: "name", selector: { text: {} } },
      { name: "icon", selector: { icon: {} } },
      { name: "color", selector: { text: {} } },
    ] },
    { name: "secondary", selector: { entity: { multiple: true } } },
  ];
}

/** Built per render: the dropdown labels follow the user's language. */
function pwmFlowDeviceSchema(t) {
  return [
    { name: "entity", selector: { entity: {} } },
    { type: "grid", name: "", schema: [
      { name: "name", selector: { text: {} } },
      { name: "icon", selector: { icon: {} } },
      { name: "color", selector: { text: {} } },
      { name: "placement", selector: { select: { mode: "dropdown", options: [
        { value: "ring", label: t.placementRing },
        { value: "side", label: t.placementSide },
        { value: "grid", label: t.placementGrid },
      ] } } },
      { name: "flow", selector: { select: { mode: "dropdown", options: [
        { value: "out", label: t.flowOut },
        { value: "in", label: t.flowIn },
      ] } } },
      { name: "role", selector: { select: { mode: "dropdown", options: [
        { value: "auto", label: t.roleAuto },
        { value: "pv", label: t.rolePv },
        { value: "grid", label: t.roleGrid },
        { value: "battery", label: t.roleBattery },
      ] } } },
      { name: "invert", selector: { boolean: {} } },
      { name: "hide_name", selector: { boolean: {} } },
      // Issue #176: one choice, saved as `add: true` or `subtract: true`, so both can't be on.
      { name: "house_value", selector: { select: { mode: "dropdown", options: [
        { value: "none", label: t.houseNone },
        { value: "add", label: t.houseAdd },
        { value: "subtract", label: t.houseSubtract },
      ] } } },
      { name: "hide", selector: { boolean: {} } },
      { name: "grid_counted", selector: { boolean: {} } },
      { name: "direction_display", selector: { select: { mode: "dropdown", options: [
        { value: "card", label: t.directionCard },
        { value: "sign", label: t.directionSign },
        { value: "arrow", label: t.directionArrow },
      ] } } },
      { name: "hide_below", selector: { number: { min: 0, max: 100000, mode: "box", unit_of_measurement: "W" } } },
    ] },
    { name: "secondary", selector: { entity: { multiple: true } } },
  ];
}

class PwMPowerFlowCardEditor extends HTMLElement {
  setConfig(config) {
    const json = pwmFlowStableJson(config);
    if (json === this._lastJson) return; // our own change -- re-rendering would steal focus
    this._config = JSON.parse(JSON.stringify(config)); // our own, unfrozen copy
    this._config.center = this._config.center || {};
    this._config.devices = this._config.devices || [];
    this._lastJson = json;
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    this.querySelectorAll("ha-form").forEach((form) => (form.hass = hass));
    if (first) this._render(); // the texts follow hass's language
  }

  connectedCallback() {
    this._ensureComponents().then(() => this._render());
  }

  /** ha-form is lazy-loaded by HA; loading a built-in card's editor pulls it in. */
  async _ensureComponents() {
    if (customElements.get("ha-form") && customElements.get("ha-selector")) return;
    try {
      const helpers = await window.loadCardHelpers();
      const card = await helpers.createCardElement({ type: "entities", entities: [] });
      if (card.constructor.getConfigElement) await card.constructor.getConfigElement();
    } catch (e) {
      // The editor still renders; HA loads ha-form itself on most pages.
    }
  }

  _fire() {
    // Always send a copy -- Home Assistant freezes the object it receives.
    const out = JSON.parse(JSON.stringify(this._config));
    this._lastJson = pwmFlowStableJson(out);
    this.dispatchEvent(new CustomEvent("config-changed", {
      detail: { config: out }, bubbles: true, composed: true,
    }));
  }

  _form(container, schema, data, labels, onChange) {
    const form = document.createElement("ha-form");
    form.hass = this._hass;
    form.schema = schema;
    form.data = data;
    form.computeLabel = (s) => labels[s.name] || s.name;
    form.addEventListener("value-changed", (event) => {
      event.stopPropagation();
      form.data = event.detail.value;
      onChange(event.detail.value);
    });
    container.appendChild(form);
  }

  _render() {
    if (!this._config || !this.isConnected) return;
    const c = this._config;
    const t = pwmFlowTexts(this._hass);
    this.innerHTML = `
      <style>
        .pwm-flow-sect { margin-bottom: 18px; }
        .pwm-flow-sect h3 { margin: 0 0 8px; font-size: 1.05em; }
        .pwm-flow-dev { border: 1px solid var(--divider-color); border-radius: 10px; padding: 10px; margin-bottom: 10px; }
        .pwm-flow-dev-head { display:flex; align-items:center; gap:6px; margin-bottom:6px; font-weight:600; }
        .pwm-flow-dev-head span { flex:1; }
        .pwm-flow-btn { background:none; border:1px solid var(--divider-color); border-radius:6px;
                        color:var(--primary-text-color); cursor:pointer; padding:2px 8px; font-size:14px; }
        .pwm-flow-add { width:100%; padding:8px; background:var(--primary-color); color:var(--text-primary-color);
                        border:none; border-radius:8px; cursor:pointer; font-size:14px; }
        .pwm-flow-hint { font-size: 12px; opacity: .7; margin-top: 4px; }
      </style>
      <div class="pwm-flow-sect"><h3></h3><div id="g"></div></div>
      <div class="pwm-flow-sect" id="hs"></div>
      <div class="pwm-flow-sect"><h3></h3><div id="c"></div></div>
      <div class="pwm-flow-sect"><h3></h3><div id="d"></div>
        <button class="pwm-flow-add" id="add"></button>
        <div class="pwm-flow-hint"></div>
      </div>`;
    const headings = this.querySelectorAll("h3");
    headings[0].textContent = t.general;
    headings[1].textContent = t.center;
    headings[2].textContent = t.devices;
    this.querySelector("#add").textContent = t.add;
    this.querySelector(".pwm-flow-hint").textContent = t.secondaryHint;

    const generalKeys = ["title", "background", "layout", "show_date", "min_power", "stale_minutes", "node_size", "center_size",
      "text_size", "icon_size", "flow_time", "name_on_arc", "secondary_above", "header_size", "scale", "secondary_size", "direction_display"];
    this._form(this.querySelector("#g"), pwmFlowGeneralSchema(t),
      { title: c.title, background: c.background, layout: c.layout || "column",
        show_date: c.show_date, min_power: c.min_power, stale_minutes: pwmStaleMinutes(c),
        node_size: c.node_size || 26, center_size: c.center_size || 32,
        text_size: c.text_size || 100, icon_size: c.icon_size || 100, flow_time: c.flow_time || 100,
        name_on_arc: c.name_on_arc, secondary_above: c.secondary_above,
        header_size: c.header_size, scale: c.scale || 100, secondary_size: c.secondary_size || "small",
        direction_display: c.direction_display || "sign" },
      t.labels,
      (v) => {
        generalKeys.forEach((key) => {
          if (v[key] === undefined || v[key] === "") delete c[key]; else c[key] = v[key];
          // Leave the defaults out of the YAML.
          if (key === "scale" && Number(c.scale) >= 100) delete c.scale;
          if (key === "stale_minutes" && Number(c.stale_minutes) === PWM_STALE_DEFAULT_MINUTES) delete c.stale_minutes;
          if (key === "secondary_size" && c.secondary_size === "small") delete c.secondary_size;
          if (key === "direction_display" && c.direction_display === "sign") delete c.direction_display;
        });
        this._fire();
      });

    this._form(this.querySelector("#c"), pwmFlowCenterSchema(t),
      { ...c.center, mode: c.center.mode || "sensor",
        secondary: pwmFlowSecondaryList(c.center.secondary).map((s) => s.entity) },
      t.labels,
      (v) => {
        c.center = pwmFlowClean({ ...v, secondary: pwmFlowMergeSecondary(v.secondary, c.center.secondary) });
        if (c.center.mode === "sensor") delete c.center.mode;
        this._fire();
      });

    // Issue #180: the numbers in the header.
    pwmHeaderStatesEditor(this.querySelector("#hs"), this._hass, c.header_entities,
      (container, schema, data, labels, onChange) => this._form(container, schema, data, labels, onChange),
      (list) => {
        if (list.length) c.header_entities = list; else delete c.header_entities;
        this._fire();
      },
      () => this._render());

    const list = this.querySelector("#d");
    const deviceSchema = pwmFlowDeviceSchema(t);
    c.devices.forEach((d, i) => {
      const box = document.createElement("div");
      box.className = "pwm-flow-dev";
      const title = () => {
        const state = this._hass && this._hass.states[d.entity];
        return `#${i + 1} ${d.name || (state ? state.attributes.friendly_name : d.entity || t.newDevice)}`;
      };
      box.innerHTML = `<div class="pwm-flow-dev-head"><span></span>
        <button class="pwm-flow-btn" data-a="up">▲</button>
        <button class="pwm-flow-btn" data-a="down">▼</button>
        <button class="pwm-flow-btn" data-a="del">✕</button></div>`;
      const buttonTitles = { up: t.moveUp, down: t.moveDown, del: t.remove };
      const head = box.querySelector("span");
      head.textContent = title();
      box.querySelectorAll("button").forEach((button) => {
        button.title = buttonTitles[button.dataset.a];
        button.addEventListener("click", () => {
          const action = button.dataset.a;
          if (action === "del") c.devices.splice(i, 1);
          if (action === "up" && i > 0) [c.devices[i - 1], c.devices[i]] = [c.devices[i], c.devices[i - 1]];
          if (action === "down" && i < c.devices.length - 1) [c.devices[i + 1], c.devices[i]] = [c.devices[i], c.devices[i + 1]];
          this._fire();
          this._render();
        });
      });
      list.appendChild(box);
      this._form(box, deviceSchema,
        { ...d, placement: d.placement || "ring", flow: d.flow || (d.placement === "side" ? "in" : "out"),
          role: d.role || "auto",
          grid_counted: d.grid_counted !== false,
          direction_display: d.direction_display || "card",
          house_value: d.add ? "add" : d.subtract ? "subtract" : "none",
          secondary: pwmFlowSecondaryList(d.secondary).map((s) => s.entity) },
        t.labels,
        (v) => {
          const next = pwmFlowClean({ ...v, secondary: pwmFlowMergeSecondary(v.secondary, d.secondary) });
          next.add = next.house_value === "add";
          next.subtract = next.house_value === "subtract";
          delete next.house_value;
          const placementChanged = (v.placement || "ring") !== (d.placement || "ring");
          if (placementChanged) delete next.flow; // use the new placement's default direction
          // Leave defaults out of the YAML.
          if (next.placement === "ring") delete next.placement;
          if (next.role === "auto" || next.placement !== "side") delete next.role;
          if (next.placement !== "grid" || next.grid_counted !== false) delete next.grid_counted;
          if (next.direction_display === "card") delete next.direction_display;
          if (next.flow === (next.placement === "side" ? "in" : "out")) delete next.flow;
          ["invert", "hide_name", "subtract", "add", "hide"].forEach((key) => { if (!next[key]) delete next[key]; });
          if (!(Number(next.hide_below) > 0)) delete next.hide_below;
          c.devices[i] = next;
          d = next;
          head.textContent = title();
          this._fire();
          if (placementChanged) this._render();
        });
    });

    this.querySelector("#add").addEventListener("click", () => {
      c.devices.push({});
      this._fire();
      this._render();
    });
  }
}
pwmDefine("pwm-power-flow-card-editor", PwMPowerFlowCardEditor);

/** Battery plan card texts (issue #122) -- same language pick as PWM_BATTERY_TEXTS. */
const PWM_PLAN_TEXTS = {
  en: {
    title: "Battery plan",
    soc: "SoC",
    socExpected: "Expected SoC",
    minSoc: "Min SoC",
    planned: "Planned min SoC",
    target: "Target",
    usable: "May be used",
    held: "Kept (the rule's colour)",
    now: "now",
    today: "Today",
    tomorrow: "Tomorrow",
    waiting: ["Waiting for", "prices"],
    floor: (pct) => `Min SoC ${pct} %`,
    earlier: "Earlier today",
    priceAt: (hour) => `Price at ${hour}:00`,
    cellPrice: "Kept grid energy bought at",
    saving: "Saving by using it now",
    belowMargin: (margin) => `under the limit of ${margin}`,
    usedFrom: "Used when the hour's price is above",
    allFrom: (price) => `all of it above ${price}`,
    heldText: (points, price) =>
      `${points} % of the battery is grid energy bought at ${price}, and using it now saves too little, so it is kept for a dearer hour.`,
    kr: (value) => `${value} kr.`,
    planNote:
      "After now it is the plan, with the SoC as it is now: a car, a blocked charge and the SoC itself change it.",
    rules: {
      free: ["Free – the battery may be used", "The battery may be used all the way down to its minimum SoC."],
      hold: ["Held at its SoC (winter)", "In winter (Nov–Jan) the battery is held at its SoC 07–16, so the sun's energy is kept for the evening."],
      charge_curve: ["Follows the charge curve to the target", "09–16 the battery is held at least on the charge curve, so it reaches the target by the target end time."],
      target: ["Target reached – held", "The battery has reached its target and is held there until 17:00."],
      target_protection: ["The night charge is kept", "Energy from the night's grid charge isn't used before the target end time, so it lasts into the dear hours."],
      night_protection: ["Kept – too cheap to use now", "Grid energy in the battery is only used when the hour's price is at least 0.30 kr. above what it cost. Otherwise it is kept for a dearer hour."],
      day_plan: ["Day plan – dear hour", "Last night's charge also covers this dear hour, so the battery may be used now. The rest is kept for the evening."],
      pv_release: ["Spare energy used in a dear hour", "Energy above the evening reserve is used in today's dearest hours instead of after 21:00."],
      sale: ["Selling from the battery", "The battery sells to the grid in a dear hour, down to the hour's floor - slower near the floor. Once it is reached, the battery covers the house for the rest of the hour."],
      grid_charge: ["Grid charge", "The battery charges from the grid in a cheap hour, up to tonight's charge level."],
      car_battery: ["Car charges from the battery", "You let Charge now use the house battery, down to the stop level you chose. The other rules wait meanwhile."],
      car: ["Car charging – battery held", "A car is charging, so the battery is held and doesn't cover the car."],
      blocked: ["Charging blocked", "Charging is blocked, and the battery is held at its SoC."],
      unknown: ["Waiting for tomorrow's prices", "Tomorrow's prices come around noon. Only then is the night planned."],
      none: ["No rule recorded", "PwMngt hasn't run in this hour since Home Assistant started."],
    },
    missing: "PwMngt's battery entities were not found – is Solar PV Plant set up?",
    noPlan: "Battery data has no plan yet – it comes with the next run.",
    editor: { title: "Title", header_size: "Header size (px) - like the other cards", height: "Height (%)", scale: "Scale (%)", text_size: "Text size (%)" },
  },
  da: {
    title: "Batteriplan",
    soc: "SoC",
    socExpected: "Forventet SoC",
    minSoc: "Min-SoC",
    planned: "Planlagt min-SoC",
    target: "Target",
    usable: "Må bruges",
    held: "Gemmes (regelens farve)",
    now: "nu",
    today: "I dag",
    tomorrow: "I morgen",
    waiting: ["Afventer", "priser"],
    floor: (pct) => `Min-SoC ${pct} %`,
    earlier: "Tidligere i dag",
    priceAt: (hour) => `Timepris kl. ${hour}`,
    cellPrice: "Gemt netstrøm købt til",
    saving: "Besparelse ved at bruge den nu",
    belowMargin: (margin) => `under grænsen på ${margin}`,
    usedFrom: "Bruges, når timeprisen er over",
    allFrom: (price) => `det hele over ${price}`,
    heldText: (points, price) =>
      `${points} % af batteriet er netstrøm, der blev købt til ${price}, og det sparer for lidt at bruge den nu, så den gemmes til en dyrere time.`,
    kr: (value) => `${value} kr.`,
    planNote:
      "Efter nu er det planen med SoC, som den er nu: en bil, blokeret ladning og selve SoC kan ændre den.",
    rules: {
      free: ["Fri – batteriet må bruges", "Batteriet må bruges helt ned til sin minimum-SoC."],
      hold: ["Holdes på sin SoC (vinter)", "Om vinteren (nov.–jan.) holdes batteriet på sin SoC kl. 07–16, så solens strøm gemmes til aftenen."],
      charge_curve: ["Følger ladekurven mod target", "Kl. 09–16 holdes batteriet mindst på ladekurven, så det når target ved target-sluttid."],
      target: ["Target nået – holdes", "Batteriet har nået target og holdes der til kl. 17."],
      target_protection: ["Natladningen holdes", "Strøm fra nattens netladning bruges ikke før target-sluttid, så den rækker til de dyre timer."],
      night_protection: ["Gemmes – for billig til at bruge nu", "Netstrøm i batteriet bruges kun, når timeprisen er mindst 0,30 kr. højere, end strømmen kostede. Ellers gemmes den til en dyrere time."],
      day_plan: ["Dagplan – dyr time", "Nattens ladning dækker også denne dyre time, så batteriet må bruges nu. Resten gemmes til aftenen."],
      pv_release: ["Strøm til overs bruges i en dyr time", "Strøm over aftenreserven bruges i dagens dyreste timer i stedet for efter kl. 21."],
      sale: ["Salg fra batteriet", "Batteriet sælger til nettet i en dyr time ned til timens gulv - langsommere tæt på gulvet. Når det er nået, dækker batteriet huset resten af timen."],
      grid_charge: ["Netladning", "Batteriet lades fra nettet i en billig time op til nattens ladeprocent."],
      car_battery: ["Bilen lader fra batteriet", "Du har ladet Lad nu bruge husbatteriet ned til det stop-niveau, du valgte. De andre regler venter imens."],
      car: ["Bil lader – batteriet holdes", "En bil lader, så batteriet holdes og ikke dækker bilen."],
      blocked: ["Ladning blokeret", "Ladning er blokeret, og batteriet holdes på sin SoC."],
      unknown: ["Afventer morgendagens priser", "Morgendagens priser kommer ved middagstid. Først da planlægges natten."],
      none: ["Ingen regel registreret", "PwMngt har ikke kørt i den time, siden Home Assistant startede."],
    },
    missing: "PwMngt's batteri-entities blev ikke fundet – er Solar PV Plant sat op?",
    noPlan: "Battery data har ingen plan endnu – den kommer ved næste kørsel.",
    editor: { title: "Titel", header_size: "Overskriftens størrelse (px) - som de andre kort", height: "Højde (%)", scale: "Skala (%)", text_size: "Tekststørrelse (%)" },
  },
};

// One colour per rule (battery_data.py's RULE_* keys); "unknown" is drawn
// hatched grey.
const PWM_PLAN_RULE_COLORS = {
  grid_charge: "#1e88e5",
  target_protection: "#2e7d32",
  night_protection: "#5c6bc0",
  day_plan: "#26a69a",
  pv_release: "#f9a825",
  sale: "#ab47bc",
  charge_curve: "#ffb300",
  target: "#66bb6a",
  hold: "#8d6e63",
  free: "#9e9e9e",
  car: "#ef6c00",
  car_battery: "#d81b60",
  blocked: "#e53935",
};
const PWM_PLAN_UNKNOWN_COLOR = "#9e9e9e";
const PWM_PLAN_USABLE_COLOR = "#1baf7a";

const PWM_PLAN_CARD_STYLE = `
  ha-card { padding: 0 0 12px; }
  .wrap { padding: 0 12px; position: relative; }
  .hit { fill: transparent; cursor: pointer; }
  svg { touch-action: pan-y; }
  .cursor { pointer-events: none; }
  .cursor line { stroke: var(--primary-text-color); stroke-opacity: 0.5; stroke-width: 1; }
  .cursor circle { stroke: var(--card-background-color, #fff); stroke-width: 1.5; }
  .dot-soc { fill: var(--primary-color); }
  .dot-min, .dot-planned { fill: var(--error-color, #e53935); }
  .dot-target { fill: var(--success-color, #43a047); }
  .values td i { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
  .values .time { font-weight: 500; }
  .tip hr { border: none; border-top: 1px solid var(--divider-color); margin: 8px 0; }
  .hit:hover { fill: var(--primary-text-color); fill-opacity: 0.06; }
  .info.tip { position: absolute; z-index: 1; display: none; width: max-content; max-width: min(320px, 80%); margin: 0;
    pointer-events: none; box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35); border: 1px solid var(--divider-color);
    background: var(--card-background-color, var(--secondary-background-color)); }
  svg { width: 100%; display: block; margin: 0 auto; overflow: visible; }
  .grid line { stroke: var(--divider-color); stroke-width: 1; }
  .axis text { fill: var(--secondary-text-color); font-size: calc(11px * var(--ts, 1)); }
  .soc { fill: none; stroke: var(--primary-color); stroke-width: 2; }
  .min { fill: none; stroke: var(--error-color, #e53935); stroke-width: 2; }
  .min.planned { stroke-dasharray: 5 4; }
  .target { stroke: var(--success-color, #43a047); stroke-width: 1.5; stroke-dasharray: 2 4; }
  .now { stroke: var(--primary-text-color); stroke-width: 1; stroke-dasharray: 3 3; }
  .now-label { fill: var(--primary-text-color); font-size: calc(11px * var(--ts, 1)); }
  .midnight { stroke: var(--secondary-text-color); stroke-opacity: 0.4; }
  .waiting { fill: var(--secondary-text-color); font-size: calc(11px * var(--ts, 1)); }
  .band { cursor: pointer; }
  .band.selected { stroke: var(--primary-text-color); stroke-width: 1.5; }
  .info { margin-top: 6px; padding: 10px 12px; border-radius: 8px; font-size: calc(13px * var(--ts, 1));
    background: var(--secondary-background-color); color: var(--primary-text-color); }
  .info .head { font-weight: 500; }
  .info .head i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 6px; }
  .info .desc { color: var(--secondary-text-color); margin-top: 4px; }
  .info table { margin-top: 6px; font-size: calc(12px * var(--ts, 1)); border-collapse: collapse; }
  .info td { padding: 2px 12px 2px 0; }
  .info td:first-child { color: var(--secondary-text-color); }
  .days { display: flex; gap: 6px; padding: 0 12px 8px; }
  .days button { font: inherit; font-size: calc(13px * var(--ts, 1)); padding: 3px 12px; border-radius: 999px;
    border: 1px solid var(--divider-color); background: none; color: var(--primary-text-color); cursor: pointer; }
  .days button.active { background: var(--primary-color); border-color: var(--primary-color);
    color: var(--text-primary-color, #fff); }
  .legend { display: flex; flex-wrap: wrap; gap: 4px 12px; margin-top: 8px; font-size: calc(12px * var(--ts, 1));
    color: var(--secondary-text-color); }
  .legend span { display: inline-flex; align-items: center; gap: 5px; }
  .legend span.rule { cursor: pointer; }
  .legend i { display: inline-block; width: 12px; height: 10px; border-radius: 2px; }
  .legend i.line { height: 0; width: 14px; border-top: 2px solid; border-radius: 0; }
  .legend i.dash { height: 0; width: 14px; border-top: 2px dashed; border-radius: 0; }
  .note { margin-top: 6px; font-size: calc(11px * var(--ts, 1)); color: var(--secondary-text-color); }
  .pwm-warning { color: var(--error-color); font-size: calc(13px * var(--ts, 1)); padding: 0 16px; }
`;

// How often today's history is fetched again (ms).
const PWM_PLAN_HISTORY_REFRESH = 5 * 60 * 1000;
const PWM_PLAN_HOURS = 30; // "today": today 00:00 to tomorrow 06:00
const PWM_PLAN_TARGET_END_HOUR = 17; // the target rules end at 17:00 (battery_data.py)
const PWM_PLAN_DAY_HOURS = 24; // "tomorrow" (issue #123): tomorrow 00:00 to 24:00
const PWM_PLAN_PLOT_HEIGHT = 280; // SoC 0-100 % at height: 100, in viewBox units (600 wide)
const PWM_PLAN_HOUR_MS = 3600 * 1000;

/**
 * Battery plan (issue #122): battery_data's minimum-SoC rules hour by
 * hour, from midnight to 06:00 tomorrow -- the SoC and min SoC so far
 * (Recorder history), the planned min SoC from now (battery_data's
 * min_soc_plan, data/battery_plan.py), the target, the part of the battery
 * that may be used (green) and the part a rule keeps (hatched in the
 * rule's colour), and a strip with the rule of each hour. Tapping an hour
 * -- or a rule in the legend -- explains the rule. Finds its entities on
 * the PwM PV device, like the other PwM cards.
 */
class PwMBatteryPlanCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    // Like pwm-power-flow-card (issue #115): the shadow root's children are
    // created once and never replaced -- card-mod puts its own <card-mod>
    // element in here, and a rebuild only redraws .content.
    this.shadowRoot.innerHTML = `<style>${PWM_PLAN_CARD_STYLE}</style><ha-card><div class="content"></div></ha-card>`;
  }

  setConfig(config) {
    this._config = config || {};
    this._signature = undefined;
  }

  set hass(hass) {
    this._hass = hass;
    this._resolveEntityIds();
    this._maybeFetchHistory();
    const signature = this._stateSignature();
    if (signature === this._signature) return;
    this._signature = signature;
    this._render();
  }

  connectedCallback() {
    clearInterval(this._timer);
    this._timer = setInterval(() => {
      this._historyFetched = 0;
      if (this._hass) this._maybeFetchHistory();
    }, PWM_PLAN_HISTORY_REFRESH);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  getCardSize() {
    return 8;
  }

  /**
   * The visual editor: HA builds it from this schema (ha-form), so the
   * card needs no editor element of its own. HA passes no hass to
   * computeLabel, so the language is read from the page's own.
   */
  static getConfigForm() {
    const hass = (document.querySelector("home-assistant") || {}).hass || {};
    const language = String((hass.locale && hass.locale.language) || hass.language || "en").split("-")[0];
    const labels = (PWM_PLAN_TEXTS[language] || PWM_PLAN_TEXTS.en).editor;
    return {
      schema: [
        { type: "grid", name: "", schema: [
          { name: "title", selector: { text: {} } },
          { name: "header_size", selector: { number: { min: 10, max: 40, mode: "box", unit_of_measurement: "px" } } },
          { name: "height", selector: { number: { min: 50, max: 300, step: 5, mode: "slider" } } },
          { name: "scale", selector: { number: { min: 50, max: 100, step: 1, mode: "slider" } } },
          { name: "text_size", selector: { number: { min: 50, max: 200, step: 5, mode: "slider" } } },
        ] },
      ],
      computeLabel: (schema) => labels[schema.name] || schema.name,
    };
  }

  _language() {
    return String((this._hass.locale && this._hass.locale.language) || this._hass.language || "en");
  }

  _texts() {
    return PWM_PLAN_TEXTS[this._language().split("-")[0]] || PWM_PLAN_TEXTS.en;
  }

  _resolveEntityIds() {
    if (this._resolvedEntities === this._hass.entities && this._resolvedDevices === this._hass.devices) return;
    this._resolvedEntities = this._hass.entities;
    this._resolvedDevices = this._hass.devices;
    this._ids = {
      data: pwmFindEntityId(this._hass, "pv", "sensor", "battery_data"),
      soc: pwmFindEntityId(this._hass, "pv", "sensor", "battery_soc"),
      target: pwmFindEntityId(this._hass, "pv", "sensor", "battery_nightly_target"),
      empty: pwmFindEntityId(this._hass, "pv", "select", "battery_min_soc"),
    };
    this._historyFetched = 0;
    this._signature = undefined;
  }

  _state(name) {
    const entityId = this._ids[name];
    return entityId ? this._hass.states[entityId] : undefined;
  }

  _stateSignature() {
    const data = this._state("data");
    return [
      data ? `${data.state}|${JSON.stringify(data.attributes.min_soc_plan)}` : "-",
      ...["soc", "target", "empty"].map((name) => (this._state(name) ? this._state(name).state : "-")),
      this._historyVersion || 0,
      this._selected,
      this._day,
      this._language(),
      Math.floor(Date.now() / 60000),
    ].join("#");
  }

  /** Today's SoC and min SoC from the Recorder, at most every 5 min. */
  _maybeFetchHistory() {
    if (!this._ids.soc || !this._ids.data || this._fetching) return;
    if (this._historyFetched && Date.now() - this._historyFetched < PWM_PLAN_HISTORY_REFRESH) return;
    this._fetching = true;
    this._hass
      .callWS({
        type: "history/history_during_period",
        start_time: this._midnight().toISOString(),
        entity_ids: [this._ids.soc, this._ids.data],
        minimal_response: true,
        no_attributes: true,
        significant_changes_only: false,
      })
      .then((result) => {
        const points = (entityId) =>
          (result[entityId] || [])
            .map((item) => ({ t: Number(item.lu) * 1000, v: Number(item.s) }))
            .filter((p) => Number.isFinite(p.v));
        this._history = { soc: points(this._ids.soc), min: points(this._ids.data) };
        this._historyVersion = (this._historyVersion || 0) + 1;
        this._signature = undefined;
        this._render();
      })
      .catch(() => {
        // No history (e.g. Recorder off): the card shows the plan alone.
      })
      .finally(() => {
        this._historyFetched = Date.now();
        this._fetching = false;
      });
  }

  _midnight() {
    const midnight = new Date();
    midnight.setHours(0, 0, 0, 0);
    return midnight;
  }

  _kr(value) {
    const text = Number(value).toLocaleString(this._language(), { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return this._texts().kr(text);
  }

  _render() {
    const t = this._texts();
    const haCard = this.shadowRoot.querySelector("ha-card");
    haCard.header = this._config.title || t.title;
    // The header and text sizes as in pwm-power-flow-card (issue #120).
    const headerSize = Number(this._config.header_size);
    haCard.style.setProperty("--ha-card-header-font-size", headerSize > 0 ? `${headerSize}px` : "");
    const textSize = Math.max(50, Math.min(200, Number(this._config.text_size) || 100));
    haCard.style.setProperty("--ts", String(textSize / 100));
    const card = this.shadowRoot.querySelector(".content");
    card.innerHTML = "";

    const data = this._state("data");
    if (!data || !this._state("soc")) {
      card.insertAdjacentHTML("beforeend", `<div class="pwm-warning">${t.missing}</div>`);
      return;
    }
    const fullPlan = Array.isArray(data.attributes.min_soc_plan) ? data.attributes.min_soc_plan : null;
    if (!fullPlan || !fullPlan.length) {
      card.insertAdjacentHTML("beforeend", `<div class="pwm-warning">${t.noPlan}</div>`);
      return;
    }
    // Issue #123: tomorrow on its own once its plan is known (tomorrow's
    // prices, ~13:00) -- and back to today after midnight.
    const midnight = this._midnight();
    const today = midnight.getTime();
    // The plan's hours by their own start (local date and hour), not their
    // place in the list: Battery data only runs between 00:00 and 06:00 when
    // something changes, so just after midnight the plan may still be
    // yesterday's. An hour the plan doesn't have is "no rule" when it's
    // over, else "waiting for prices".
    const hourKey = (date) => `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}-${date.getHours()}`;
    const byHour = new Map(fullPlan.map((entry) => [hourKey(new Date(entry.start)), entry]));
    const planFrom = (firstHour, count) =>
      Array.from({ length: count }, (_, i) => {
        const hour = firstHour + i;
        const time = new Date(midnight.getFullYear(), midnight.getMonth(), midnight.getDate() + Math.floor(hour / 24), hour % 24);
        const entry = byHour.get(hourKey(time));
        if (entry) return entry;
        return time.getTime() + PWM_PLAN_HOUR_MS <= Date.now()
          ? { rule: null, floor: null, planned: false }
          : { rule: "unknown", floor: null, planned: true };
      });
    const tomorrowPlan = planFrom(24, PWM_PLAN_DAY_HOURS);
    const hasTomorrow = tomorrowPlan.some((entry) => entry.rule !== "unknown");
    const showTomorrow = this._day === "tomorrow" && this._dayChosen === today && hasTomorrow;
    const hours = showTomorrow ? PWM_PLAN_DAY_HOURS : PWM_PLAN_HOURS;
    const plan = showTomorrow ? tomorrowPlan : planFrom(0, PWM_PLAN_HOURS);
    if (hasTomorrow) {
      const days = document.createElement("div");
      days.className = "days";
      days.innerHTML = [["today", t.today], ["tomorrow", t.tomorrow]]
        .map(([day, label]) => `<button data-day="${day}" class="${(day === "tomorrow") === showTomorrow ? "active" : ""}">${label}</button>`)
        .join("");
      days.querySelectorAll("button").forEach((button) => {
        button.addEventListener("click", () => {
          this._day = button.dataset.day;
          this._dayChosen = today;
          this._selected = undefined;
          this._signature = undefined;
          this._render();
        });
      });
      card.appendChild(days);
    }

    // Geometry: the plot, then the rule strip and the hour labels.
    // The drawing fills the card's width and keeps its proportions, so it
    // grows with the card (like pwm-power-flow-card); `height` (%) makes the
    // plot taller or lower, `scale` (%) a narrower drawing, centred.
    const W = 600;
    const left = 30;
    const right = W - 6;
    const top = 8;
    const heightPct = Math.max(50, Math.min(300, Number(this._config.height) || 100));
    const bottom = top + Math.round((PWM_PLAN_PLOT_HEIGHT * heightPct) / 100);
    const stripTop = bottom + 6;
    const stripH = 16;
    const H = stripTop + stripH + 18;
    const start = today + (showTomorrow ? 24 : 0) * PWM_PLAN_HOUR_MS;
    const span = hours * PWM_PLAN_HOUR_MS;
    const x = (time) => left + ((time - start) / span) * (right - left);
    const y = (pct) => bottom - (Math.max(0, Math.min(100, pct)) / 100) * (bottom - top);
    const now = Date.now();
    const hourW = (right - left) / hours;
    const emptyState = this._state("empty");
    const empty = emptyState && Number.isFinite(Number(emptyState.state)) ? Number(emptyState.state) : PWM_RING_DEFAULT_EMPTY_SOC;
    const socNow = Number(this._state("soc").state);
    const minNow = Number(data.state);

    // History up to now, the current values carried to now.
    const history = this._history || { soc: [], min: [] };
    // Tomorrow has no history.
    const withNow = (points, value) =>
      showTomorrow ? [] : Number.isFinite(value) ? [...points.filter((p) => p.t <= now), { t: now, v: value }] : points;
    const socPoints = withNow(history.soc, socNow);
    const minPoints = withNow(history.min, minNow);
    // The value a step series has at a time (the last point before it).
    const valueAt = (points, time) => {
      let value;
      for (const p of points) {
        if (p.t > time) break;
        value = p.v;
      }
      return value;
    };

    const parts = [];
    parts.push(
      `<defs>${[...Object.entries(PWM_PLAN_RULE_COLORS), ["unknown", PWM_PLAN_UNKNOWN_COLOR]]
        .map(
          ([rule, color]) =>
            `<pattern id="pwm-plan-${rule}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" stroke="${color}" stroke-width="2.5" opacity="0.55"/></pattern>`
        )
        .join("")}</defs>`
    );
    const grid = [0, 25, 50, 75, 100]
      .map((pct) => `<line x1="${left}" x2="${right}" y1="${y(pct)}" y2="${y(pct)}"/>`)
      .join("");
    parts.push(`<g class="grid">${grid}</g>`);

    // Per hour: the kept part (hatched, the rule's colour), the usable part
    // above it (green), and the strip. Past hours use the history; ahead of
    // now the SoC is the SoC now.
    const used = new Set();
    plan.forEach((entry, index) => {
      const hourStart = start + index * PWM_PLAN_HOUR_MS;
      const bx = left + index * hourW;
      const rule = entry.rule || "none";
      const unknown = rule === "unknown";
      const color = unknown ? PWM_PLAN_UNKNOWN_COLOR : PWM_PLAN_RULE_COLORS[rule];
      if (color) used.add(rule);
      if (unknown) {
        parts.push(`<rect x="${bx}" y="${top}" width="${hourW}" height="${bottom - top}" fill="url(#pwm-plan-unknown)"/>`);
      } else if (color) {
        const past = hourStart + PWM_PLAN_HOUR_MS <= now;
        const mid = Math.min(hourStart + PWM_PLAN_HOUR_MS / 2, now);
        // Ahead of now: the SoC the plan assumes for the hour (older plans
        // have none -- then the SoC now).
        const planSoc = entry.soc !== null && entry.soc !== undefined ? Number(entry.soc) : socNow;
        const soc = past || hourStart <= now ? valueAt(socPoints, mid) : planSoc;
        const floor = entry.floor !== null && entry.floor !== undefined ? Number(entry.floor) : valueAt(minPoints, mid);
        if (Number.isFinite(soc) && Number.isFinite(floor)) {
          const kept = Math.min(floor, soc);
          if (kept > empty) {
            parts.push(`<rect x="${bx}" y="${y(kept)}" width="${hourW}" height="${y(empty) - y(kept)}" fill="url(#pwm-plan-${rule})"/>`);
          }
          if (soc > floor) {
            parts.push(
              `<rect x="${bx}" y="${y(soc)}" width="${hourW}" height="${y(floor) - y(soc)}" fill="${PWM_PLAN_USABLE_COLOR}" opacity="${past ? 0.12 : 0.22}"/>`
            );
          }
        }
      }
      const selected = this._selected === index ? " selected" : "";
      const fill = color || "var(--divider-color)";
      parts.push(
        `<rect class="band${selected}" data-i="${index}" x="${bx + 0.5}" y="${stripTop}" width="${hourW - 1}" height="${stripH}" rx="2" fill="${unknown ? "url(#pwm-plan-unknown)" : fill}" opacity="${entry.planned ? 0.85 : 0.5}"/>`
      );
    });
    // "Waiting for prices" over the unknown hours.
    const unknownIndexes = plan.map((entry, index) => (entry.rule === "unknown" ? index : -1)).filter((i) => i >= 0);
    if (unknownIndexes.length) {
      const cx = left + ((unknownIndexes[0] + unknownIndexes[unknownIndexes.length - 1] + 1) / 2) * hourW;
      parts.push(
        `<text class="waiting" x="${cx}" y="${y(55)}" text-anchor="middle">${t.waiting[0]}</text>` +
          `<text class="waiting" x="${cx}" y="${y(55) + 14}" text-anchor="middle">${t.waiting[1]}</text>`
      );
    }

    const yLabels = [0, 50, 100]
      .map((pct) => `<text x="${left - 4}" y="${y(pct) + 4}" text-anchor="end">${pct}</text>`)
      .join("");
    const xLabels = Array.from({ length: hours / 3 + 1 }, (_, i) => i * 3)
      .map((h) => `<text x="${left + h * hourW}" y="${H - 2}" text-anchor="middle">${String(h % 24).padStart(2, "0")}</text>`)
      .join("");
    parts.push(`<g class="axis">${yLabels}${xLabels}</g>`);
    if (!showTomorrow) {
      parts.push(`<line class="midnight" x1="${left + 24 * hourW}" x2="${left + 24 * hourW}" y1="${top}" y2="${bottom}"/>`);
    }

    // Target: only today until 17:00 -- the rules that use it (charge
    // curve, target reached, the night charge kept) end there, and
    // tomorrow's target isn't worked out yet.
    const targetState = this._state("target");
    const target = targetState && !showTomorrow ? Number(targetState.state) : NaN;
    const targetEnd = today + PWM_PLAN_TARGET_END_HOUR * PWM_PLAN_HOUR_MS;
    if (Number.isFinite(target)) {
      parts.push(`<line class="target" x1="${left}" x2="${x(targetEnd)}" y1="${y(target)}" y2="${y(target)}"/>`);
    }

    // History: SoC as a line, min SoC as steps.
    if (socPoints.length > 1) {
      parts.push(
        `<path class="soc" d="${socPoints.map((p, i) => `${i ? "L" : "M"}${x(Math.max(p.t, start)).toFixed(1)},${y(p.v).toFixed(1)}`).join("")}"/>`
      );
    }
    const stepPath = (points) =>
      points
        .map((p, i) => {
          const px = x(Math.max(p.t, start)).toFixed(1);
          return i ? `H${px}V${y(p.v).toFixed(1)}` : `M${px},${y(p.v).toFixed(1)}`;
        })
        .join("");
    if (minPoints.length > 1) parts.push(`<path class="min" d="${stepPath(minPoints)}"/>`);

    // The plan from now: the planned floor per hour, dashed, up to the
    // first unknown hour.
    const planned = [];
    if (Number.isFinite(minNow) && !showTomorrow) planned.push({ t: now, v: minNow });
    let planEnd = start + span;
    for (let index = 0; index < plan.length; index++) {
      const entry = plan[index];
      const hourStart = start + index * PWM_PLAN_HOUR_MS;
      if (entry.rule === "unknown") {
        planEnd = Math.max(hourStart, now);
        break;
      }
      if (hourStart + PWM_PLAN_HOUR_MS <= now || entry.floor === null || entry.floor === undefined) continue;
      planned.push({ t: Math.max(hourStart, now), v: Number(entry.floor) });
    }
    if (planned.length) {
      planned.push({ t: planEnd, v: planned[planned.length - 1].v });
      parts.push(`<path class="min planned" d="${stepPath(planned)}"/>`);
    }

    // Now.
    if (!showTomorrow) {
      const nx = x(now);
      parts.push(`<line class="now" x1="${nx}" x2="${nx}" y1="${top}" y2="${stripTop + stripH}"/>`);
      parts.push(`<text class="now-label" x="${nx + 3}" y="${top + 10}">${t.now}</text>`);
    }

    // The pointer's time: a line with a dot on each curve (the tooltip
    // below has the values).
    parts.push(
      `<g class="cursor" style="display: none"><line x1="0" x2="0" y1="${top}" y2="${bottom}"/>` +
        ["soc", "min", "planned", "target"].map((name) => `<circle class="dot-${name}" r="4" cx="0" cy="0"/>`).join("") +
        `</g>`
    );
    // On top of everything: one column per hour, plot and strip, to tap or
    // hover (the tooltip below).
    plan.forEach((_entry, index) => {
      parts.push(`<rect class="hit" data-i="${index}" x="${left + index * hourW}" y="${top}" width="${hourW}" height="${stripTop + stripH - top}"/>`);
    });

    const wrap = document.createElement("div");
    wrap.className = "wrap";
    wrap.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${t.title}">${parts.join("")}</svg>`;
    const scale = Math.max(50, Math.min(100, Number(this._config.scale) || 100));
    wrap.firstElementChild.style.width = `${scale}%`;
    card.appendChild(wrap);

    // The selected hour's rule (default: the current hour), or a rule
    // tapped in the legend.
    const currentIndex = Math.max(0, Math.floor((now - start) / PWM_PLAN_HOUR_MS));
    const info = document.createElement("div");
    info.className = "info";
    info.innerHTML =
      typeof this._selected === "string"
        ? this._ruleHtml(t, this._selected)
        : this._hourHtml(t, plan, this._selected !== undefined ? this._selected : currentIndex, start);
    wrap.appendChild(info);
    const select = (value) => {
      this._selected = this._selected === value ? undefined : value;
      this._signature = undefined;
      this._render();
    };
    // The pointer over the drawing (mouse, or a finger held on it): the
    // values of the curves at that time, and -- for a mouse -- what a tap
    // on that hour would show. Touch has no hover, so a tap still fills the
    // box.
    const tip = document.createElement("div");
    tip.className = "info tip";
    wrap.appendChild(tip);
    const svg = wrap.querySelector("svg");
    const cursor = svg.querySelector(".cursor");
    const placeTip = (event, touch) => {
      const box = wrap.getBoundingClientRect();
      const px = event.clientX - box.left;
      const py = event.clientY - box.top;
      // Beside the pointer (left of it near the right edge), above it --
      // below when there's no room, but never under a finger -- and always
      // inside the card.
      const tx = px + 14 + tip.offsetWidth > box.width ? px - 14 - tip.offsetWidth : px + 14;
      const above = py - tip.offsetHeight - (touch ? 40 : 10);
      tip.style.left = `${Math.max(0, Math.min(tx, box.width - tip.offsetWidth))}px`;
      tip.style.top = `${above >= 0 || touch ? Math.max(0, above) : py + 16}px`;
    };
    const nextHour = start + (currentIndex + 1) * PWM_PLAN_HOUR_MS;
    // Each curve's value at a time, as drawn: the history up to now, then
    // the plan (the SoC it assumes, the planned floor) until the first
    // hour waiting for prices; the target as drawn.
    const valuesAt = (time, index) => {
      const entry = plan[index] || {};
      const ahead = time > now;
      const planSoc = entry.soc !== null && entry.soc !== undefined ? Number(entry.soc) : socNow;
      return {
        soc: !ahead ? valueAt(socPoints, time) : entry.rule === "unknown" ? undefined : time < nextHour ? socNow : planSoc,
        min: ahead ? undefined : valueAt(minPoints, time),
        planned: ahead && planned.length && time < planEnd ? valueAt(planned, time) : undefined,
        target: Number.isFinite(target) && time < targetEnd ? target : undefined,
      };
    };
    const labels = { soc: t.soc, min: t.minSoc, planned: t.planned, target: t.target };
    const showAt = (event, touch) => {
      const point = svg.createSVGPoint();
      point.x = event.clientX;
      point.y = event.clientY;
      const sx = Math.max(left, Math.min(right, point.matrixTransform(svg.getScreenCTM().inverse()).x));
      const time = start + ((sx - left) / (right - left)) * span;
      const index = Math.min(plan.length - 1, Math.floor((time - start) / PWM_PLAN_HOUR_MS));
      const values = valuesAt(time, index);
      cursor.style.display = "";
      cursor.querySelector("line").setAttribute("x1", sx);
      cursor.querySelector("line").setAttribute("x2", sx);
      const rows = [];
      for (const [name, value] of Object.entries(values)) {
        const dot = cursor.querySelector(`.dot-${name}`);
        const shown = Number.isFinite(value);
        dot.style.display = shown ? "" : "none";
        if (!shown) continue;
        dot.setAttribute("cx", sx);
        dot.setAttribute("cy", y(value));
        const color = getComputedStyle(dot).fill;
        // Issue #167: ahead of now the SoC is the plan's estimate.
        const label = name === "soc" && time > now ? t.socExpected : labels[name];
        rows.push(`<tr><td><i style="background: ${color}"></i>${label}</td><td>${Math.round(value)} %</td></tr>`);
      }
      const clock = new Date(time).toLocaleTimeString(this._language(), { hour: "2-digit", minute: "2-digit" });
      const readout = `<div class="values"><div class="time">${clock}</div><table>${rows.join("")}</table></div>`;
      tip.innerHTML = touch ? readout : `${readout}<hr>${this._hourHtml(t, plan, index, start)}`;
      tip.style.display = "block";
      placeTip(event, touch);
    };
    const hide = () => {
      tip.style.display = "none";
      cursor.style.display = "none";
    };
    svg.addEventListener("pointermove", (event) => {
      if (event.pointerType === "mouse" || event.buttons) showAt(event, event.pointerType !== "mouse");
    });
    svg.addEventListener("pointerdown", (event) => {
      if (event.pointerType !== "mouse") showAt(event, true);
    });
    ["pointerleave", "pointerup", "pointercancel"].forEach((type) =>
      svg.addEventListener(type, (event) => {
        if (type === "pointerleave" || event.pointerType !== "mouse") hide();
      })
    );
    wrap.querySelectorAll(".hit").forEach((hit) => {
      hit.addEventListener("click", () => select(Number(hit.dataset.i)));
    });

    // Legend: the lines and areas, then the rules the plan shows (tap one
    // for what it means).
    const legend = document.createElement("div");
    legend.className = "legend";
    const ruleLegend = [...Object.keys(PWM_PLAN_RULE_COLORS), "unknown"]
      .filter((rule) => used.has(rule))
      .map((rule) => {
        const swatch =
          rule === "unknown"
            ? `background: repeating-linear-gradient(45deg, ${PWM_PLAN_UNKNOWN_COLOR} 0 2px, transparent 2px 5px)`
            : `background: ${PWM_PLAN_RULE_COLORS[rule]}`;
        return `<span class="rule" data-rule="${rule}"><i style="${swatch}"></i>${t.rules[rule][0]}</span>`;
      });
    legend.innerHTML = [
      `<span><i class="line" style="border-color: var(--primary-color)"></i>${t.soc}</span>`,
      `<span><i class="line" style="border-color: var(--error-color, #e53935)"></i>${t.minSoc}</span>`,
      `<span><i class="dash" style="border-color: var(--error-color, #e53935)"></i>${t.planned}</span>`,
      ...(Number.isFinite(target)
        ? [`<span><i class="dash" style="border-color: var(--success-color, #43a047)"></i>${t.target}</span>`]
        : []),
      `<span><i style="background: ${PWM_PLAN_USABLE_COLOR}; opacity: 0.35"></i>${t.usable}</span>`,
      `<span><i style="background: repeating-linear-gradient(45deg, var(--secondary-text-color) 0 2px, transparent 2px 5px)"></i>${t.held}</span>`,
      ...ruleLegend,
    ].join("");
    wrap.appendChild(legend);
    legend.querySelectorAll(".rule").forEach((item) => {
      item.addEventListener("click", () => select(item.dataset.rule));
    });
    const note = document.createElement("div");
    note.className = "note";
    note.textContent = t.planNote;
    wrap.appendChild(note);
  }

  _ruleHead(rule, label) {
    const color = rule === "unknown" ? PWM_PLAN_UNKNOWN_COLOR : PWM_PLAN_RULE_COLORS[rule] || "var(--divider-color)";
    return `<div class="head"><i style="background: ${color}"></i>${label}</div>`;
  }

  /** A rule tapped in the legend: its name and what it means. */
  _ruleHtml(t, rule) {
    const [name, desc] = t.rules[rule] || t.rules.none;
    return `${this._ruleHead(rule, name)}<div class="desc">${desc}</div>`;
  }

  /** "15–17 · Day plan ..." for the run of equal hours around index, what
   * the rule means, and -- for the night price protection -- the sums. */
  _hourHtml(t, plan, index, start) {
    const entry = plan[index];
    if (!entry) return "";
    const rule = entry.rule || "none";
    const same = (other) =>
      other && (other.rule || "none") === rule && other.floor === entry.floor && other.planned === entry.planned &&
      other.price === undefined && entry.price === undefined;
    let from = index;
    let to = index;
    while (same(plan[from - 1])) from--;
    while (same(plan[to + 1])) to++;
    const clock = (i) => String(i % 24).padStart(2, "0");
    const [name, desc] = t.rules[rule] || [rule, ""];
    const lines = [this._ruleHead(rule, `${clock(from)}–${clock(to + 1)} · ${name}`)];
    if (rule === "night_protection" && entry.price !== undefined) {
      lines.push(`<div class="desc">${t.heldText(entry.held_points, this._kr(entry.cell_price_min))} ${t.floor(entry.floor ?? "–")}</div>`);
      const saving = entry.price - entry.cell_price_min;
      const usedFrom =
        entry.cell_price_max > entry.cell_price_min
          ? `${this._kr(entry.cell_price_min + entry.margin)} (${t.allFrom(this._kr(entry.cell_price_max + entry.margin))})`
          : this._kr(entry.cell_price_min + entry.margin);
      lines.push(
        `<table>` +
          `<tr><td>${t.priceAt(clock(index))}</td><td>${this._kr(entry.price)}</td></tr>` +
          `<tr><td>${t.cellPrice}</td><td>${
            entry.cell_price_max > entry.cell_price_min
              ? `${this._kr(entry.cell_price_min)} – ${this._kr(entry.cell_price_max)}`
              : this._kr(entry.cell_price_min)
          }</td></tr>` +
          `<tr><td>${t.saving}</td><td>${this._kr(Math.max(saving, 0))} – ${t.belowMargin(this._kr(entry.margin))}</td></tr>` +
          `<tr><td>${t.usedFrom}</td><td>${usedFrom}</td></tr>` +
          `</table>`
      );
    } else {
      lines.push(`<div class="desc">${desc}</div>`);
      if (entry.floor !== null && entry.floor !== undefined) {
        lines.push(`<div class="desc">${t.floor(entry.floor)}</div>`);
      } else if (!entry.planned && start + (index + 1) * PWM_PLAN_HOUR_MS <= Date.now()) {
        lines.push(`<div class="desc">${t.earlier}</div>`);
      }
    }
    return lines.join("");
  }
}

pwmDefine("pwm-battery-plan-card", PwMBatteryPlanCard);

/* ---------------------------------------------------------------------------
 * Issue #201: the charger card. One charger's power, current, phases and km,
 * what PwMngt's "Charger command" decides and why, and the orders --
 * "Charge now" / "Charge tonight" (pwmngt.charge_car, #194), "Defer solar"
 * and "skip the daily charge tonight". No settings on the card, only links
 * to the charger's and PwM EV's device pages.
 *
 * The buttons only change PwMngt's own entities (Claus 2026-12-16); with
 * "Charger control" on, PwMngt sends the result to the charger (#199).
 * While the charger's operator (Enkel Energi) runs it, the card says so and
 * has no buttons (#202, Claus 2026-12-18).
 * ------------------------------------------------------------------------- */
const PWM_EV_TEXTS = {
  en: {
    title: (n) => `Charger ${n}`,
    idle: "idle",
    phases: (n) => (n === 1 ? "1 phase" : `${n} phases`),
    carPhases: (n) => `Car: ${n}-phase`,
    phaseAttempts: (n, max) => `Phase attempt ${n}/${max}`,
    approx: (price) => `approx. ${price}`,
    kmCharged: (km, kwh) => `${km} km charged${kwh ? ` (${kwh} kWh)` : ""}`,
    lastCharge: (when, km, kwh) => `Last charged ${when}: ${km} km (${kwh} kWh)`,
    kmPerKwh: (value, fromCar) => `${value} km/kWh${fromCar ? " from the car" : ""}`,
    kmRemaining: (km) => `${km} km to go`,
    kmOfOrder: (done, ordered) => `${done} of ${ordered} km`,
    kmBefore: (before, total) => `+${before} km charged before the order · ${total} km in all`,
    fillCar: "Until the car is full",
    byMorning: "reached by 06:00",
    modes: { pv: "☀ Solar", manual: "⚡ Charge now", tonight: "🌙 Tonight", daily: "📅 Daily", external: "🔌 External" },
    states: {
      "No car connected": "No car connected",
      Inactive: "Car connected",
      Paused: "Paused",
      "Active - solar": "Charging on solar",
      "Active - manual": "Charging",
      "No demand": "The car is full",
      Unknown: "No data from the charger",
    },
    reasons: {
      not_installed: "The charger is not set up",
      no_car: "No car connected",
      no_demand: "The car takes no more power",
      deferred: "Solar charging is paused",
      price_above_max: "The sale price is above the solar charging max",
      waiting_for_surplus: "Ready, waiting for a surplus",
      waiting_for_priority: "Waiting – the other charger goes first",
      start_surplus: "Starting on surplus power",
      start_battery_full: "Starting – the house battery is full",
      startup: "Starting up – adjusting for the first 10 min",
      surplus: "Charging on surplus power",
      unstable_sun: "Unstable sun – holding the current",
      phase_down: "Switching to 1 phase",
      phase_up: "Switching to 3 phases",
      phase_retry: "Trying 3 phases again",
      phase_switching: "Switching phases",
      battery_below_buffer: "The house battery is below its buffer",
      pv_share_too_low: "Too little solar power in the charge",
      charger_offline_hold: "No data from the charger – waiting",
      charger_offline: "No data from the charger",
      stopped_recently: "Stopped – waits 10 min before a new start",
      manual_charge: "Charge now is running",
      tonight_charge: "Charge tonight is running",
      daily_charge: "The daily charge is running",
      external_charge: "A charge started outside PwMngt",
      external_stopped: "Stopped – a charge started outside PwMngt",
      fuse_limit: "Turned down – the main fuse is near its limit",
      km_reached: "The ordered km are reached",
      car_full: "The connected car is full",
      order_reset: "The order was cancelled",
      ordered_tonight: "Ordered for tonight – starts after midnight",
      operator_control: "Run by Enkel Energi",
      fuse_paused: "Paused – no room on the fuses, goes on by itself",
      combined_limit: "Turned down – the chargers' combined maximum",
      waiting_for_cheap_hours: "Waiting for cheaper hours",
      waking_car: "The car doesn't start – trying again",
      car_not_starting: "The car doesn't charge – the charger is ready",
      battery_first: "Waiting – the sun goes to the house battery first",
      sun_sold: "Waiting – the sun is sold this hour",
      battery_waits: "Waiting – another car is charging, so the house battery is held",
    },
    // Issue #200: "Charge now" with the house battery.
    batteryUse: "Use the house battery",
    batteryOnSub: "Only for this charge",
    batteryOffSub: "The battery is held, and the car charges from the grid",
    batteryBlocked: {
      grid_charge: "Not now – the battery is charging from the grid",
      manual_mode: "Not while the battery control is set to manual",
      off_grid: "Not during a power cut",
      low_soc: "Not now – the battery is empty",
      unknown: "Not now – no data from the battery",
    },
    batteryAdapt: "Follow the battery",
    batteryAdaptSub: "Buys as little as possible",
    batteryMax: "Full power",
    batteryMaxSub: "The grid delivers the rest",
    batteryStopTitle: "Stop discharging at",
    batteryGives: (kwh, km) => `The battery can give about ${kwh} kWh, or ${km} km.`,
    batteryEnough: "That is enough for the whole charge.",
    batteryAdaptEnds: (soc) => `The charge stops at ${soc}%, also if the car misses km.`,
    batteryMaxEnds: (amount) => `After that it charges from the grid until the car ${amount}.`,
    batteryUntilKm: (km) => `has got ${km} km`,
    batteryUntilFull: "is full",
    batteryHouseShort: (kwh) => `The house will miss about ${kwh} kWh before the battery is charged again.`,
    batterySale: "A planned sale from the battery may be dropped.",
    batteryTakes: "The other charger is using the battery – this one takes it over.",
    batterySave: "Save battery choice",
    batteryShort: "battery",
    batteryRuns: {
      battery_adapt: (soc) => `Charging from the house battery, stops at ${soc}%`,
      battery_max: (soc) => `Charging at full power, the house battery helps down to ${soc}%`,
    },
    batteryEnded: {
      battery_stop_soc: "the house battery reached its stop level",
      battery_grid_charge: "the house battery started charging from the grid",
      battery_taken: "the other charger took over the house battery",
      battery_unavailable: "the house battery can't be used any more",
    },
    batteryGoesOn: (why) => `${why.charAt(0).toUpperCase()}${why.slice(1)} – the car goes on from the grid`,
    batteryStopped: (why) => `Charge now has ended: ${why}`,
    operatorNote: "Charging can't be controlled from Home Assistant while Enkel Energi runs the charger",
    chargeNow: "Charge now",
    maxAmpsTitle: "Max current",
    maxAmpsAuto: "Auto",
    maxAmpsAutoSub: "PwMngt sets the current to what the battery can deliver.",
    maxAmps: (a) => `max ${a} A`,
    amps: (a) => `${a} A`,
    // No car yet: the same order, which starts when a car is plugged in.
    chargeOnPlugIn: "Charge when plugged in",
    carFullSub: "car is full",
    carFullHint: "The car takes no power right now – raise the car's own charge limit if it should take more",
    chargeTonight: "Charge tonight",
    solar: "Solar charging",
    pausedUntil: (time) => `Paused until ${time}`,
    chargesTonight: (periods) => `Charges tonight ${periods}`,
    tonightFor: (car) => `For ${car}, when it is plugged in.`,
    tonightKept: (car) => `Charge tonight is kept for ${car} until it is plugged in.`,
    tonightWaits: (car, amount) => `${car}: ${amount} tonight, when it is plugged in`,
    cancelLower: "cancel",
    chargesAgain: (periods) => `Waiting for cheaper hours – charges ${periods}`,
    stoppedUntil: (time) => `Stopped – new start from ${time} at the earliest`,
    pausedMidnight: "Paused until midnight",
    stoppedPrice: (price) => `Stopped – sale ${price}`,
    onMax: (price) => `On · max ${price}`,
    onAlways: "On · no price limit",
    pauseTitle: "Pause solar charging",
    pauseNote: "The car doesn't charge on solar power for the chosen time. Charge now, Charge tonight and the daily charge still charge.",
    priceTitle: "Max sale price for solar charging – above it the power is sold",
    always: "No limit",
    salePriceNow: (price, ok) => `Sale price now: ${price} – the sun goes ${ok ? "to the car" : "to sale"}`,
    salePriceMissing: "No sale price right now – solar charging waits",
    kr: (value) => `${value} kr`,
    none: "–",
    full: "Full",
    km: (km) => `${km} km`,
    deferOptions: { Inactive: "Off", "4 hours": "4 hours", "Until tomorrow": "Until midnight" },
    start: "Start charging",
    startOnPlugIn: "Charge when plugged in",
    order: "Charge tonight",
    startOver: "Start over",
    kmFromNow: (km, charged) => `The km start over: the car gets ${km} km more from now. The ${charged} km already charged don't count.`,
    kmTonight: (km, charged) => `The car gets ${km} km more tonight. The ${charged} km already charged don't count.`,
    cancel: "Cancel order",
    close: "Close",
    fullWayTitle: "When should it charge?",
    wayCheapest: "Cheapest hours",
    wayMidnight: "From midnight",
    readyByTitle: "Done by",
    readyByNote: "A car that isn't done by then goes on until it is.",
    midnightNote: "Charges from midnight until the car is full.",
    guestMidnight: "A guest car charges from midnight – PwMngt doesn't know its battery.",
    onCarTitle: "On the car now",
    onCarEmpty: "How far can the car go now? At 0 it is planned as empty, and charges in more hours than it needs.",
    onCarAskTitle: "What is on the car isn't filled in",
    onCarAsk: "PwMngt then plans as if the car is empty. It still gets full, but the charge may cost more than it has to.",
    onCarAskBack: "Fill it in",
    onCarAskConfirm: "Order anyway",
    onCarSave: "Save",
    onCarDaily: "Enter what is on the car to use the cheapest hours",
    onCarChange: "Change what is on the car",
    carReads: (figures) => `The car says: ${figures}`,
    carReadsNone: "No data from the car yet – without it, it charges from midnight.",
    carAssumedEmpty: "What is on the car isn't filled in – planned as empty",
    carStated: (time) => `Entered by you: ${time}`,
    carStatedCarried: "From before the car was unplugged – correct it under Charge tonight if the car has been driven",
    carStatedEstimated: (time) => `Worked out from what you entered at ${time} and what was charged since`,
    waitsForPrices: "Ordered for tonight – the hours are chosen when tomorrow's prices are out (around 13:00)",
    fromMidnight: {
      no_car_data: "No data from the car – charges from midnight",
      car_not_readable: "What is on the car isn't known – charges from midnight",
      no_prices: "No prices – charges from midnight",
    },
    dailyOn: "Top up the car tonight",
    dailyOff: "Not topped up tonight",
    dailyOrdered: "You have ordered Charge tonight",
    dailyDone: "Tonight's charge is done",
    dailyTarget: (limit) => `Daily charge: ${limit}`,
    dailyNotTonight: (limit) => `No daily charge tonight (weekdays only) – daily charge: ${limit}`,
    dailyCarFull: (limit, skipped) => `The car is full – daily charge: ${limit}${skipped ? " (not tonight)" : ""}`,
    fullLower: "full",
    // Read with "weekdays only" in dailyNotTonight.
    dailyPeriods: { weekdays: "weekdays", every_day: "every day" },
    dailyNone: (none) => `Daily charge: ${none}`,
    noneLower: "none",
    monitoredOnly: "The charger is only monitored – PwMngt cannot control it",
    // Issue #229: the car didn't charge as planned, and who is told.
    alertTitles: {
      car_not_starting: (car) => `${car} doesn't charge`,
      car_stopped_early: (car) => `${car} stopped charging early`,
    },
    alertText: (kwh, time) => `About ${kwh} kWh was missing at ${time}. Check the plug, and the car's charge timer, charge limit and any fault.`,
    phonesTitle: "Get a message on your phone?",
    phonesNote: "PwMngt can tell you when a car doesn't charge as planned at night. It can be changed later in PwMngt's settings under EV Charging.",
    phonesPick: "Pick phone",
    phonesSave: "Save",
    phonesNo: "No thanks",
    phonesNone: "No phone with the Home Assistant app was found.",
    phonesHint: "Not sure which one it is? Press \"Send test\" and see which phone gets the message.",
    phonesLoading: "Finding your phones …",
    phonesTest: "Send test",
    phonesTesting: "Sending …",
    phonesTested: "Sent",
    phonesOwn: "you",
    phonesSeen: (when) => `last seen ${when}`,
    phonesNotSeen: "no new data for 10 days",
    phonesOlder: (count) => `Show older devices (${count})`,
    carMissing: "No car created",
    carMissingNote: "Until then the charger charges on sun and when you order it, but there is no daily charge.",
    carCreate: "Create car",
    carAdd: "Add car",
    carGuest: "Guest car",
    carStandard: "standard",
    carAt: (charger) => `at ${charger}`,
    carMoveTitle: "The car is charging",
    carMoveText: (car, charger, other) =>
      `${car} is charging on ${charger}. Picked here, ${charger} changes to ${other} – the charge there goes on with that car.`,
    carMoveBack: "Back",
    carMoveConfirm: (car) => `Pick ${car}`,
    carChange: "Change",
    carChangeNote: "Holds until the car is unplugged – then back to the standard car.",
    carData: (time) => `Data from the car: ${time}`,
    carDataEstimated: (time) => `Worked out from the car's data at ${time} and what was charged since`,
    carDataOld: (time) => `The car's data is from ${time}, before it was plugged in`,
    carNoData: "No data from the car",
    carSettings: "Car settings",
    chargerSettings: "Charger settings",
    evSettings: "Shared EV settings",
    missing: "PwMngt's charger entities were not found – is the charger set up?",
    failed: (message) => `Could not send: ${message}`,
    editor: {
      charger: "Charger",
      title: "Title",
      name: "Name under the gauge",
      header_size: "Header size (px) - like the other cards",
      scale: "Scale (%)",
      text_size: "Text size (%)",
      general: "Card",
      colors: "Colours",
      colorsHint: "Pick one of Home Assistant's colours. Empty = standard. A colour code set in YAML still works.",
      ok_color: "Status: charging",
      wait_color: "Status: waiting",
      stop_color: "Status: stopped by a rule",
      idle_color: "Status: no car / car full",
      connected_color: "Car connected (not charging)",
      solar_color: "Sun - its share of the gauge, and solar charging",
      grid_color: "Grid - its share of the gauge, and ordered charging",
      battery_color: "House battery - its share of the gauge",
      warn_color: "Warning chips",
      note_color: "Notes (daily charge, sale price)",
    },
  },
  da: {
    title: (n) => `Lader ${n}`,
    idle: "hviler",
    phases: (n) => (n === 1 ? "1 fase" : `${n} faser`),
    carPhases: (n) => `Bil: ${n}-faset`,
    phaseAttempts: (n, max) => `Faseforsøg ${n}/${max}`,
    approx: (price) => `ca. ${price}`,
    kmCharged: (km, kwh) => `${km} km ladet${kwh ? ` (${kwh} kWh)` : ""}`,
    lastCharge: (when, km, kwh) => `Sidst ladet ${when}: ${km} km (${kwh} kWh)`,
    kmPerKwh: (value, fromCar) => `${value} km/kWh${fromCar ? " fra bilen" : ""}`,
    kmRemaining: (km) => `mangler ${km} km`,
    kmOfOrder: (done, ordered) => `${done} af ${ordered} km`,
    kmBefore: (before, total) => `+${before} km ladet før bestillingen · ${total} km i alt`,
    fillCar: "Til bilen er fuld",
    byMorning: "nås kl. 06",
    modes: { pv: "☀ PV", manual: "⚡ Lad nu", tonight: "🌙 I nat", daily: "📅 Daglig", external: "🔌 Ekstern" },
    states: {
      "No car connected": "Ingen bil tilsluttet",
      Inactive: "Bil tilsluttet",
      Paused: "Pause",
      "Active - solar": "Lader på solstrøm",
      "Active - manual": "Ladning i gang",
      "No demand": "Bilen er fuld",
      Unknown: "Mangler data fra ladeboksen",
    },
    reasons: {
      not_installed: "Laderen er ikke sat op",
      no_car: "Ingen bil tilsluttet",
      no_demand: "Bilen tager ikke mere strøm",
      deferred: "Solladning er sat på pause",
      price_above_max: "Salgsprisen er over grænsen for solladning",
      waiting_for_surplus: "Automatik klar, venter på overskud",
      waiting_for_priority: "Venter – den anden lader har forrang",
      start_surplus: "Starter på overskudsstrøm",
      start_battery_full: "Starter – husbatteriet er fuldt",
      startup: "Opstart – justerer de første 10 min",
      surplus: "Lader på overskudsstrøm",
      unstable_sun: "Ustabil sol – holder strømmen",
      phase_down: "Skifter til 1 fase",
      phase_up: "Skifter til 3 faser",
      phase_retry: "Prøver 3 faser igen",
      phase_switching: "Faseskift i gang",
      battery_below_buffer: "Husbatteriet er under bufferen",
      pv_share_too_low: "For lidt solstrøm i ladningen",
      charger_offline_hold: "Mangler data fra ladeboksen – venter",
      charger_offline: "Mangler data fra ladeboksen",
      stopped_recently: "Stoppet – venter 10 min før ny start",
      manual_charge: "Lad nu er i gang",
      tonight_charge: "Lad i nat er i gang",
      daily_charge: "Daglig opladning er i gang",
      external_charge: "Ladning startet uden for PwMngt",
      external_stopped: "Stoppet – ladning startet uden for PwMngt",
      fuse_limit: "Skruet ned – hovedsikringen er tæt på grænsen",
      km_reached: "De bestilte km er nået",
      car_full: "Den tilsluttede bil er fuld",
      order_reset: "Bestillingen er annulleret",
      ordered_tonight: "Bestilt til i nat – starter efter midnat",
      operator_control: "Styres af Enkel Energi",
      fuse_paused: "På pause – ikke plads på sikringerne, fortsætter selv",
      combined_limit: "Skruet ned – ladernes samlede max",
      waiting_for_cheap_hours: "Venter på billigere timer",
      waking_car: "Bilen starter ikke – prøver igen",
      car_not_starting: "Bilen lader ikke – laderen er klar",
      battery_first: "Venter – solen går til husbatteriet først",
      sun_sold: "Venter – solen sælges i denne time",
      battery_waits: "Venter – en anden bil lader, så husbatteriet holdes",
    },
    // Issue #200: "Charge now" with the house battery.
    batteryUse: "Brug husbatteriet",
    batteryOnSub: "Kun for denne ladning",
    batteryOffSub: "Batteriet holdes, og bilen lader fra nettet",
    batteryBlocked: {
      grid_charge: "Ikke nu – batteriet lader fra nettet",
      manual_mode: "Ikke mens batteristyringen står på manuel",
      off_grid: "Ikke under en strømafbrydelse",
      low_soc: "Ikke nu – batteriet er tomt",
      unknown: "Ikke nu – ingen data fra batteriet",
    },
    batteryAdapt: "Tilpas til batteriet",
    batteryAdaptSub: "Køber mindst muligt",
    batteryMax: "Lad maksimalt",
    batteryMaxSub: "Nettet leverer resten",
    batteryStopTitle: "Stop afladning ved",
    batteryGives: (kwh, km) => `Batteriet kan give ca. ${kwh} kWh, eller ${km} km.`,
    batteryEnough: "Det rækker til hele ladningen.",
    batteryAdaptEnds: (soc) => `Ladningen stopper ved ${soc} %, også selv om bilen mangler km.`,
    batteryMaxEnds: (amount) => `Derefter lades der fra nettet, til bilen ${amount}.`,
    batteryUntilKm: (km) => `har fået ${km} km`,
    batteryUntilFull: "er fuld",
    batteryHouseShort: (kwh) => `Huset kommer til at mangle ca. ${kwh} kWh, før batteriet lades igen.`,
    batterySale: "Et planlagt salg fra batteriet kan falde væk.",
    batteryTakes: "Den anden lader bruger batteriet – denne overtager det.",
    batterySave: "Gem batterivalg",
    batteryShort: "batteri",
    batteryRuns: {
      battery_adapt: (soc) => `Lader fra husbatteriet, stopper ved ${soc} %`,
      battery_max: (soc) => `Lader maksimalt, husbatteriet hjælper ned til ${soc} %`,
    },
    batteryEnded: {
      battery_stop_soc: "husbatteriet nåede stop-niveauet",
      battery_grid_charge: "husbatteriet begyndte at lade fra nettet",
      battery_taken: "den anden lader overtog husbatteriet",
      battery_unavailable: "husbatteriet kan ikke bruges længere",
    },
    batteryGoesOn: (why) => `${why.charAt(0).toUpperCase()}${why.slice(1)} – bilen lader videre fra nettet`,
    batteryStopped: (why) => `Lad nu er slut: ${why}`,
    operatorNote: "Ladningen kan ikke betjenes fra Home Assistant, mens Enkel Energi styrer laderen",
    chargeNow: "Lad nu",
    maxAmpsTitle: "Max ampere",
    maxAmpsAuto: "Auto",
    maxAmpsAutoSub: "PwMngt styrer ampere efter, hvad batteriet kan levere.",
    maxAmps: (a) => `max ${a} A`,
    amps: (a) => `${a} A`,
    chargeOnPlugIn: "Lad når bil tilsluttes",
    carFullSub: "bilen er fuld",
    carFullHint: "Bilen tager ikke strøm lige nu – hæv evt. bilens egen ladegrænse",
    chargeTonight: "Lad i nat",
    solar: "Solladning",
    pausedUntil: (time) => `Pause til ${time}`,
    chargesTonight: (periods) => `Lader i nat kl. ${periods}`,
    tonightFor: (car) => `Gælder ${car}, når den sættes til.`,
    tonightKept: (car) => `"Lad i nat" gemmes til ${car}, til den sættes til.`,
    tonightWaits: (car, amount) => `${car}: ${amount} i nat, når den sættes til`,
    cancelLower: "annuller",
    chargesAgain: (periods) => `Venter på billigere timer – lader kl. ${periods}`,
    stoppedUntil: (time) => `Stoppet – ny start tidligst kl. ${time}`,
    pausedMidnight: "Pause til midnat",
    stoppedPrice: (price) => `Stoppet – salg ${price}`,
    onMax: (price) => `Til · max ${price}`,
    onAlways: "Til · ingen prisgrænse",
    pauseTitle: "Pause solladning",
    pauseNote: "Bilen lader ikke på solstrøm i den valgte tid. Lad nu, Lad i nat og den daglige opladning lader stadig.",
    priceTitle: "Max salgspris for solladning – over den sælges strømmen",
    always: "Ingen grænse",
    salePriceNow: (price, ok) => `Salgspris nu: ${price} – solen går ${ok ? "til bilen" : "til salg"}`,
    salePriceMissing: "Ingen salgspris lige nu – solladningen venter",
    kr: (value) => `${value} kr`,
    none: "–",
    full: "Fuld",
    km: (km) => `${km} km`,
    deferOptions: { Inactive: "Fra", "4 hours": "4 timer", "Until tomorrow": "Til midnat" },
    start: "Start ladning",
    startOnPlugIn: "Lad når bil tilsluttes",
    order: "Bestil til i nat",
    startOver: "Start forfra",
    kmFromNow: (km, charged) => `Km tælles forfra: bilen får ${km} km mere fra nu. De ${charged} km, der allerede er ladet, tæller ikke med.`,
    kmTonight: (km, charged) => `Bilen får ${km} km mere i nat. De ${charged} km, der allerede er ladet, tæller ikke med.`,
    cancel: "Annullér bestilling",
    close: "Luk",
    fullWayTitle: "Hvornår skal der lades?",
    wayCheapest: "Billigste timer",
    wayMidnight: "Fra midnat",
    readyByTitle: "Færdig senest kl.",
    readyByNote: "Er bilen ikke færdig til den tid, lader den videre, til den er det.",
    midnightNote: "Lader fra midnat, til bilen er fuld.",
    guestMidnight: "En gæstebil lader fra midnat – PwMngt kender ikke dens batteri.",
    onCarTitle: "På bilen nu",
    onCarEmpty: "Hvor langt kan bilen køre nu? Ved 0 regnes den som tom, og der lades i flere timer end nødvendigt.",
    onCarAskTitle: "Bilens rækkevidde er ikke udfyldt",
    onCarAsk: "PwMngt regner så bilen som tom. Den bliver stadig fuld, men ladningen kan blive dyrere end nødvendigt.",
    onCarAskBack: "Udfyld",
    onCarAskConfirm: "Bestil alligevel",
    onCarSave: "Gem",
    onCarDaily: "Skriv, hvad der er på bilen, så bruges de billigste timer",
    onCarChange: "Ret, hvad der er på bilen",
    carReads: (figures) => `Bilen siger: ${figures}`,
    carReadsNone: "Ingen data fra bilen endnu – uden dem lades der fra midnat.",
    carAssumedEmpty: "Rækkevidde ikke udfyldt – regnet som tom",
    carStated: (time) => `Skrevet af dig: ${time}`,
    carStatedCarried: "Fra før bilen blev taget fra – ret det under Lad i nat, hvis bilen har kørt",
    carStatedEstimated: (time) => `Beregnet ud fra det, du skrev ${time}, og det, der er ladet siden`,
    waitsForPrices: "Bestilt til i nat – tiderne vælges, når morgendagens priser er klar (ca. kl. 13)",
    fromMidnight: {
      no_car_data: "Ingen data fra bilen – lader fra midnat",
      car_not_readable: "Bilens stand er ikke kendt – lader fra midnat",
      no_prices: "Ingen priser – lader fra midnat",
    },
    dailyOn: "Efterfyld bilen i nat",
    dailyOff: "Efterfyldes ikke i nat",
    dailyOrdered: "Du har bestilt Lad i nat",
    dailyDone: "Nattens opladning er færdig",
    dailyTarget: (limit) => `Daglig opladning: ${limit}`,
    dailyNotTonight: (limit) => `Efterfyldes ikke i nat (kun hverdage) – daglig opladning: ${limit}`,
    dailyCarFull: (limit, skipped) => `Bilen er fuld – daglig opladning: ${limit}${skipped ? " (ikke i nat)" : ""}`,
    fullLower: "fuld",
    dailyPeriods: { weekdays: "hverdage", every_day: "alle dage" },
    dailyNone: (none) => `Daglig opladning: ${none}`,
    noneLower: "ingen",
    monitoredOnly: "Laderen overvåges kun – PwMngt kan ikke styre den",
    // Issue #229: the car didn't charge as planned, and who is told.
    alertTitles: {
      car_not_starting: (car) => `${car} lader ikke`,
      car_stopped_early: (car) => `${car} stoppede med at lade for tidligt`,
    },
    alertText: (kwh, time) => `Der manglede ca. ${kwh} kWh kl. ${time}. Tjek stikket og bilens ladetimer, ladegrænse og eventuelle fejl.`,
    phonesTitle: "Vil du have besked på telefonen?",
    phonesNote: "PwMngt kan give besked, når en bil ikke lader som planlagt om natten. Det kan altid ændres i PwMngt's indstillinger under EV-ladning.",
    phonesPick: "Vælg telefon",
    phonesSave: "Gem",
    phonesNo: "Nej tak",
    phonesNone: "Der er ikke fundet en telefon med Home Assistant-appen.",
    phonesHint: "Er du i tvivl om, hvilken det er? Tryk \"Send test\", og se, hvilken telefon der får beskeden.",
    phonesLoading: "Finder dine telefoner …",
    phonesTest: "Send test",
    phonesTesting: "Sender …",
    phonesTested: "Sendt",
    phonesOwn: "dig",
    phonesSeen: (when) => `sidst set ${when}`,
    phonesNotSeen: "ingen nye data i 10 dage",
    phonesOlder: (count) => `Vis ældre enheder (${count})`,
    carMissing: "Ingen bil oprettet",
    carMissingNote: "Indtil da lader laderen på sol, og når du bestiller, men der er ingen daglig opladning.",
    carCreate: "Opret bil",
    carAdd: "Tilføj bil",
    carGuest: "Gæstebil",
    carStandard: "standard",
    carAt: (charger) => `på ${charger}`,
    carMoveTitle: "Bilen lader",
    carMoveText: (car, charger, other) =>
      `${car} lader på ${charger}. Vælges den her, skifter ${charger} til ${other} – ladningen dér fortsætter med den bil.`,
    carMoveBack: "Tilbage",
    carMoveConfirm: (car) => `Vælg ${car}`,
    carChange: "Skift",
    carChangeNote: "Gælder, til bilen kobles fra – derefter standardbilen igen.",
    carData: (time) => `Data fra bilen: ${time}`,
    carDataEstimated: (time) => `Beregnet ud fra bilens data ${time} og det, der er ladet siden`,
    carDataOld: (time) => `Bilens data er fra ${time}, før den blev sat til`,
    carNoData: "Ingen data fra bilen",
    carSettings: "Bilens indstillinger",
    chargerSettings: "Laderens indstillinger",
    evSettings: "Fælles EV-indstillinger",
    missing: "PwMngt's lader-entities blev ikke fundet – er laderen sat op?",
    failed: (message) => `Kunne ikke sende: ${message}`,
    editor: {
      charger: "Lader",
      title: "Titel",
      name: "Navn under måleren",
      header_size: "Overskriftens størrelse (px) - som de andre kort",
      scale: "Skala (%)",
      text_size: "Tekststørrelse (%)",
      general: "Kort",
      colors: "Farver",
      colorsHint: "Vælg en af Home Assistants farver. Tom = standard. En farvekode sat i YAML virker stadig.",
      ok_color: "Status: lader",
      wait_color: "Status: venter",
      stop_color: "Status: stoppet af en regel",
      idle_color: "Status: ingen bil / bilen fuld",
      connected_color: "Bil tilsluttet (lader ikke)",
      solar_color: "Sol - dens del af måleren, og solladning",
      grid_color: "Net - dets del af måleren, og bestilt ladning",
      battery_color: "Husbatteri - dets del af måleren",
      warn_color: "Advarselschips",
      note_color: "Noter (daglig opladning, salgspris)",
    },
  },
};

function pwmEvTexts(hass) {
  return PWM_EV_TEXTS[String(pwmLanguage(hass)).split("-")[0]] || PWM_EV_TEXTS.en;
}

// The slider (Claus 2026-12-16): 10-490 km in steps of 10, and its top step
// (500) is "Full" -- sent as full, not as km (services.py's 10-490).
const PWM_EV_SLIDER_MIN = 10;
const PWM_EV_SLIDER_FULL = 500;
const PWM_EV_SLIDER_STEP = 10;
const PWM_EV_DEFAULT_KM = 50;
const PWM_EV_QUICK_KM = [50, 100, 200];
// "Charge tonight" (#198): charger_command.py's WAY_* and const.py's
// CAR_READY_BY_HOURS and CAR_UNIT_*, with services.py's largest values.
const PWM_EV_WAY_CHEAPEST = "cheapest";
const PWM_EV_WAY_MIDNIGHT = "midnight";
const PWM_EV_READY_BY = [4, 5, 6, 7, 8, 9, 10, 17];
const PWM_EV_READY_BY_DEFAULT = 6;
const PWM_EV_STATE_UNITS = {
  km: { label: "km", step: 5, field: "car_km" },
  percent: { label: "%", step: 1, field: "car_percent" },
};
// The km slider's end: a little over the car's full range, as the car may
// show more than PwMngt works out -- and without a battery size.
const PWM_EV_RANGE_HEADROOM = 1.2;
const PWM_EV_RANGE_DEFAULT_KM = 500;
// data/charger_data.py: 230 V per phase, at most 16 A (CHARGER_MAX_CURRENT_A).
const PWM_EV_VOLT = 230;
const PWM_EV_MAX_A = 16;
const PWM_EV_IDLE_W = 50;
// Issue #200: the ways "Charge now" can use the house battery.
const PWM_EV_BATTERY_ADAPT = "adapt";
const PWM_EV_BATTERY_MAX = "max";
const PWM_EV_BATTERY_STEP = 5;
// Less than this (kWh) isn't worth a warning.
const PWM_EV_BATTERY_SHORT_KWH = 0.5;
// const.py's CAR_DAILY_NONE / CAR_DAILY_FULL and CAR_GUEST (#206).
const PWM_EV_DAILY_NONE = "none";
const PWM_EV_DAILY_FULL = "full";
const PWM_EV_GUEST = "guest";
// PwMngt's page under Devices & services, with "Add car". Its dialog can't
// be opened from a card: Home Assistant has no address for it.
const PWM_INTEGRATION_PATH = "/config/integrations/integration/pwmngt";
// The "Add car" subentry type (const.py's SUBENTRY_TYPE_CAR).
const PWM_CAR_FLOW_TYPE = "car";
const PWM_ADD_CAR_POLL_MS = 200;
const PWM_ADD_CAR_TIMEOUT_MS = 10000;

/** The "Add car" button on PwMngt's integration page, or null. Home
 * Assistant marks each add button with its subentry type (flowType). */
function pwmFindAddCarButton(root = document) {
  for (const element of root.querySelectorAll("*")) {
    if (element.localName === "ha-button" && element.flowType === PWM_CAR_FLOW_TYPE) return element;
    const found = element.shadowRoot && pwmFindAddCarButton(element.shadowRoot);
    if (found) return found;
  }
  return null;
}

/** Open the "Add car" dialog (#206). Home Assistant has no address for it,
 * so this goes to PwMngt's integration page and presses its button once it
 * is there. If it never shows up (another Home Assistant version), the user
 * is left on that page and presses it there. */
function pwmOpenAddCar() {
  pwmNavigate(PWM_INTEGRATION_PATH);
  const deadline = Date.now() + PWM_ADD_CAR_TIMEOUT_MS;
  const press = () => {
    if (window.location.pathname !== PWM_INTEGRATION_PATH || Date.now() > deadline) return;
    const button = pwmFindAddCarButton();
    if (button && !button.disabled) button.click();
    else setTimeout(press, PWM_ADD_CAR_POLL_MS);
  };
  setTimeout(press, PWM_ADD_CAR_POLL_MS);
}
// data/charger_command.py's REASON_OPERATOR: Enkel Energi runs the charger (#202).
const PWM_EV_OPERATOR_REASON = "operator_control";
// data/charger_command.py's PHASE_MAX_ATTEMPTS.
const PWM_EV_PHASE_ATTEMPTS = 2;
// data/charger_data.py's STATE_NO_DEMAND and STATE_NO_CAR: no km bar.
const PWM_EV_CAR_FULL_STATE = "No demand";
// const.py's charger type for a charger only measured by an energy meter (#89).
const PWM_EV_TYPE_OTHER = "Other";
const PWM_EV_NO_CAR_STATE = "No car connected";
// The charger's State with a car that isn't charging.
const PWM_EV_RESTING_STATES = ["Inactive", "Paused"];
const PWM_EV_SOLAR_COLOR = "#ffb300";
const PWM_EV_GRID_COLOR = "#1e88e5";
// The battery's colour in pwm-power-flow-card.
const PWM_EV_BATTERY_COLOR = "#9ccc65";
// A source below this share of the car's power gets no part of the ring.
const PWM_EV_MIN_SOURCE_SHARE = 0.02;
// The status line's colour follows Charger command's reason: charging,
// waiting, stopped by a rule, or nothing to do (no car, full).
const PWM_EV_STATUS_TONES = {
  ok: ["surplus", "start_surplus", "start_battery_full", "startup", "unstable_sun", "phase_down", "phase_up",
    "phase_retry", "phase_switching", "manual_charge", "tonight_charge", "daily_charge", "external_charge",
    "battery_adapt", "battery_max"],
  wait: ["waiting_for_surplus", "waiting_for_priority", "stopped_recently", "ordered_tonight",
    "charger_offline_hold", "deferred", "fuse_limit", "fuse_paused", "combined_limit",
    "waiting_for_cheap_hours", "waking_car", "car_not_starting", "battery_waits",
    "battery_first"],
  stop: ["price_above_max", "sun_sold", "battery_below_buffer", "pv_share_too_low", "charger_offline", "external_stopped"],
  idle: ["no_car", "no_demand", "car_full", "km_reached", "order_reset", "not_installed",
    "battery_stop_soc", "battery_grid_charge", "battery_taken", "battery_unavailable"],
};
const PWM_EV_TONE_COLORS = {
  ok: "var(--success-color, #43a047)",
  wait: "var(--warning-color, #ffa000)",
  stop: "var(--error-color, #e53935)",
  idle: "var(--secondary-text-color)",
};
// The State chips that take a colour of their own (see _render()).
const PWM_EV_STATE_CHIP_CLASSES = {
  Inactive: "connected",
  "No car connected": "idle",
  "No demand": "idle",
};
// Card options for colours -> the CSS variable they set (null: used in
// code). A value is one of Home Assistant's colour names (the editor's
// colour picker) or, set in YAML, any CSS colour. status_color (one colour
// for every state) is no longer in the editor, but still works.
const PWM_EV_COLOR_OPTIONS = {
  ok_color: null,
  wait_color: null,
  stop_color: null,
  idle_color: null,
  // The "Car connected" chip (the charger's "Inactive") -- its background.
  connected_color: null,
  solar_color: "--pwm-ev-solar",
  grid_color: "--pwm-ev-grid",
  battery_color: "--pwm-ev-battery",
  warn_color: "--pwm-ev-warn",
  note_color: "--pwm-ev-note",
};
const PWM_EV_CSS_COLOR_OPTIONS = { ...PWM_EV_COLOR_OPTIONS, status_color: "--pwm-ev-status" };
// Home Assistant's colour names (the ui_color selector) -> its CSS variable.
const PWM_HA_COLOR_NAMES = ["primary", "accent", "red", "pink", "purple", "deep-purple", "indigo", "blue",
  "light-blue", "cyan", "teal", "green", "light-green", "lime", "yellow", "amber", "orange", "deep-orange",
  "brown", "light-grey", "grey", "dark-grey", "blue-grey", "black", "white", "disabled"];

/** A colour option as CSS: a Home Assistant colour name becomes its
 * theme variable, anything else is used as it is. */
function pwmCssColor(value) {
  if (!value) return "";
  return PWM_HA_COLOR_NAMES.includes(value) ? `var(--${value}-color)` : value;
}

const PWM_EV_CARD_STYLE = `
  ha-card { padding: 12px 12px 14px; overflow: hidden; }
  .header { display:flex; flex-wrap:wrap; align-items:flex-start; gap:4px 12px; padding:0 4px 4px;
            font-size:1.25em; font-weight:500; color:var(--primary-text-color); }
  .header:empty, .header.empty { display:none; }
  .content { margin: 0 auto; font-size: calc(14px * var(--ts, 1)); color: var(--primary-text-color); }
  svg { width: 100%; max-width: 260px; display: block; margin: auto; }
  .live { animation: pwm-pulse 1.8s ease-in-out infinite; }
  @keyframes pwm-pulse {
    0%, 100% { opacity: 0.45; filter: none; }
    50% { opacity: 1; filter: drop-shadow(0 0 4px currentColor) brightness(1.15); }
  }
  .chips { display:flex; flex-wrap:wrap; gap:6px; justify-content:center; margin-top:4px; }
  .chip { padding:4px 10px; border-radius:999px; font-size:.85em; text-align:center;
          background: var(--secondary-background-color); }
  .chip.solar { background: color-mix(in srgb, var(--pwm-ev-solar, ${PWM_EV_SOLAR_COLOR}) 18%, transparent); }
  .chip.net { background: color-mix(in srgb, var(--pwm-ev-grid, ${PWM_EV_GRID_COLOR}) 18%, transparent); }
  .chip.warn { background: color-mix(in srgb, var(--pwm-ev-warn, #e53935) 15%, transparent); }
  .chip.connected { background: var(--pwm-ev-connected-bg, var(--secondary-background-color));
                    color: var(--pwm-ev-connected-fg, inherit); }
  .chip.idle { background: var(--pwm-ev-idle-bg, var(--secondary-background-color));
               color: var(--pwm-ev-idle-fg, inherit); }
  .mix { margin-top:-6px; text-align:center; font-size:.85em; color: var(--secondary-text-color); }
  .reason { margin-top:8px; text-align:center; font-size:.9em;
            color: var(--pwm-ev-status, var(--pwm-ev-tone, var(--secondary-text-color))); }
  .operator { margin-top:10px; padding:10px 8px; border-radius:8px; text-align:center; font-weight:500;
              background: color-mix(in srgb, var(--pwm-ev-grid, ${PWM_EV_GRID_COLOR}) 18%, transparent); }
  .car { margin-top:10px; }
  .car > button { width:100%; padding:8px 10px; display:flex; align-items:center; gap:8px; text-align:left; }
  .car > button .name { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; }
  .car > button .change { font-size:.85em; color: var(--primary-color); }
  .car > button.open { border-color: var(--primary-color); }
  .car .daily-note { margin-top:4px; }
  .car .list { display:flex; flex-direction:column; gap:6px; margin-top:8px; }
  .car .list button { padding:10px; text-align:left; }
  .car .list button.active { border-color: var(--primary-color);
           background: color-mix(in srgb, var(--primary-color) 12%, var(--secondary-background-color)); }
  .car .list button.add { color: var(--primary-color); }
  .car.missing { padding:12px; border-radius:8px; text-align:center;
                 border:1px solid var(--warning-color, #ffa000);
                 background: color-mix(in srgb, var(--warning-color, #ffa000) 12%, transparent); }
  .car.missing .panel-title { margin:0 0 4px; }
  .car.missing button { display:block; width:100%; text-align:center; margin-top:10px; padding:10px; font-weight:500;
                 background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
  .alert { margin-top:10px; padding:12px; border-radius:8px; text-align:center;
           border:1px solid var(--pwm-ev-warn, var(--error-color, #e53935));
           background: color-mix(in srgb, var(--pwm-ev-warn, var(--error-color, #e53935)) 12%, transparent); }
  .alert .panel-title { margin:0 0 4px; }
  .phones .list { display:flex; flex-direction:column; gap:6px; margin:8px 0; }
  .phones .list button { padding:10px; text-align:left; }
  .phones .phone { display:flex; gap:6px; }
  .phones .phone .pick { flex:1; min-width:0; overflow-wrap:anywhere; }
  .phones .phone .test { flex:none; text-align:center; font-size:.85em; color: var(--primary-color); }
  .phones .phone .test:disabled { color: var(--secondary-text-color); cursor:default; }
  .phones .sub { font-size:.8em; color: var(--secondary-text-color); }
  .phones .list button.older { text-align:center; color: var(--primary-color); }
  .phones .list button.active { border-color: var(--primary-color);
           background: color-mix(in srgb, var(--primary-color) 12%, var(--secondary-background-color)); }
  .km { margin-top:12px; }
  .km-label { display:flex; justify-content:space-between; gap:8px; font-size:.9em; margin-bottom:4px; }
  .km-bar { height:10px; border-radius:5px; background: var(--divider-color); overflow:hidden; }
  .km-fill { height:100%; border-radius:5px; background: var(--pwm-ev-color, ${PWM_EV_GRID_COLOR}); }
  .km-fill.full { width:100%; opacity:.35; }
  .km-note { font-size:.8em; color: var(--secondary-text-color); text-align:right; margin-top:2px; }
  .actions { display:grid; grid-template-columns: repeat(3, 1fr); gap:8px; margin-top:12px; }
  button { font: inherit; color: var(--primary-text-color); cursor: pointer; border-radius: 8px;
           border: 1px solid var(--divider-color); background: var(--secondary-background-color); }
  button:hover { border-color: var(--primary-color); }
  .actions button { padding:8px 4px; display:flex; flex-direction:column; align-items:center; gap:2px; }
  .actions button .sub { font-size:.8em; color: var(--secondary-text-color); }
  .actions button.active { border-color: var(--primary-color);
           background: color-mix(in srgb, var(--primary-color) 12%, var(--secondary-background-color)); }
  .actions button.open { border-color: var(--primary-color); }
  .actions button.muted { opacity: .55; }
  .panel { border-top:1px solid var(--divider-color); margin-top:10px; padding-top:10px; }
  .row { display:flex; align-items:center; gap:8px; margin-bottom:8px; }
  .row input[type="range"] { flex:1; min-width:0; accent-color: var(--primary-color); }
  .row button { font-size:18px; width:40px; height:40px; flex:none; }
  .value { min-width:76px; text-align:right; font-size:1.4em; font-weight:500; }
  .grid { display:grid; grid-template-columns: repeat(3, 1fr); gap:8px; margin-bottom:8px; }
  .grid button, .buttons button { padding:10px 6px; }
  .grid button.active { border-color: var(--primary-color); }
  .grid.quick { grid-template-columns: repeat(4, 1fr); }
  .grid.ways { grid-template-columns: repeat(2, 1fr); }
  .grid.hours { grid-template-columns: repeat(8, 1fr); }
  .grid.hours button { padding:10px 0; }
  .on-car { display:flex; align-items:center; gap:8px; margin-bottom:8px; }
  .on-car .panel-title { flex:1; margin:0; }
  .on-car button { flex:none; min-width:52px; padding:10px 6px; }
  .on-car button.active { border-color: var(--primary-color);
           background: color-mix(in srgb, var(--primary-color) 12%, var(--secondary-background-color)); }
  .grid.ways button.active, .grid.hours button.active {
           background: color-mix(in srgb, var(--primary-color) 12%, var(--secondary-background-color)); }
  button:disabled { opacity:.5; cursor:default; }
  .night-choices { margin-top:12px; }
  .night-choices .daily-note { margin:0 0 8px; }
  .grid.prices { grid-template-columns: repeat(6, 1fr); }
  .panel-title { font-weight:500; margin:4px 0 8px; }
  .panel .daily-note + .panel-title { margin-top:14px; }
  .panel .max-load { margin-top:12px; }
  .max-load.locked .row, .max-load.locked .panel-title { opacity:.4; }
  .max-load.locked button:disabled { opacity:1; }
  .max-load.locked input { cursor:default; }
  .max-load .daily-note { margin:6px 0 0; }
  .panel .daily-note:empty { display:none; }
  .panel .daily-note + .buttons { margin-top:12px; }
  .buttons { display:flex; gap:8px; }
  .buttons button { flex:1; }
  .buttons button.primary { flex:2; background: var(--primary-color); color: var(--text-primary-color, #fff);
           border-color: var(--primary-color); }
  .daily { width:100%; margin-top:8px; padding:10px 12px; display:flex; align-items:center; gap:12px; text-align:left; }
  .daily.off { border-color: var(--warning-color, #ffa600); }
  .daily.locked { border-color: var(--divider-color, #444); cursor:default; }
  .daily .text { flex:1; min-width:0; }
  .daily .sub { margin-top:2px; font-size:.85em; color: var(--secondary-text-color); }
  .daily .switch { flex:none; position:relative; width:36px; height:20px; border-radius:10px;
                   background: var(--primary-color); transition: background .15s; }
  .daily .switch::after { content:""; position:absolute; top:2px; left:18px; width:16px; height:16px;
                   border-radius:50%; background:#fff; transition: left .15s; }
  .daily.off .switch { background: var(--disabled-text-color, #8a8a8a); }
  .daily.off .switch::after { left:2px; }
  .battery { margin-top:12px; }
  .battery .daily { margin-top:0; }
  .battery + .buttons { margin-top:12px; }
  .battery .daily.off { border-color: var(--divider-color); }
  .battery .ways, .battery .panel-title { margin-top:12px; }
  .battery .ways .sub { font-size:.8em; color: var(--secondary-text-color); }
  .battery .warn { margin-top:8px; padding:8px 10px; border-radius:8px; font-size:.9em; text-align:center;
           border:1px solid var(--warning-color, #ffa000);
           background: color-mix(in srgb, var(--warning-color, #ffa000) 12%, transparent); }
  .text-link { color: var(--primary-color); text-decoration: underline dotted; text-underline-offset: 3px; cursor: pointer; }
  .daily-note { margin-top:8px; text-align:center; font-size:.9em; color: var(--pwm-ev-note, var(--secondary-text-color)); }
  .links { display:flex; flex-wrap:wrap; justify-content:center; gap:4px 16px; margin-top:12px; font-size:.85em; }
  .links a { color: var(--primary-color); text-decoration:none; cursor:pointer;
             display:inline-flex; align-items:center; gap:4px; }
  .links ha-icon { --mdc-icon-size:16px; }
  .pwm-warning { color: var(--error-color); font-size: 13px; margin-top: 6px; }
`;

class PwMEvCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    // Like pwm-power-flow-card (issue #115): the shadow root's children are
    // created once -- card-mod puts its own <card-mod> element in here, and
    // a rebuild only redraws .content.
    this.shadowRoot.innerHTML = `
      <style>${PWM_EV_CARD_STYLE}${PWM_HEADER_STATES_STYLE}</style>
      <ha-card>
        <div class="header"><span class="title"></span><div class="pwm-hs"></div></div>
        <div class="content"></div>
      </ha-card>`;
    // Which panel is open ("now" | "tonight" | "defer" | "car" | "onCar" | "phones") and the slider's value.
    this._panel = null;
    this._value = PWM_EV_DEFAULT_KM;
  }

  setConfig(config) {
    this._config = { charger: "charger1", ...(config || {}) };
    this._signature = undefined;
    this._resolvedEntities = undefined;
  }

  static getStubConfig(hass) {
    return { charger: pwmChargerIds(hass)[0] || "charger1" };
  }

  static getConfigElement() {
    return document.createElement("pwm-ev-card-editor");
  }

  getCardSize() {
    return 7;
  }

  // No "no new value" warning (#145) on this card: an Easee only sends its
  // power when it changes, so a steady charge looked stale after 5 min
  // (Claus 2026-12-17).

  set hass(hass) {
    this._hass = hass;
    this._resolveEntityIds();
    this._update();
  }

  _resolveEntityIds() {
    if (this._resolvedEntities === this._hass.entities && this._resolvedDevices === this._hass.devices) return;
    this._resolvedEntities = this._hass.entities;
    this._resolvedDevices = this._hass.devices;
    const charger = this._config.charger;
    const find = (device, domain, key) => pwmFindEntityId(this._hass, device, domain, key);
    this._ids = {
      state: find(charger, "sensor", "state"),
      power: find(charger, "sensor", "power"),
      current: find(charger, "sensor", "current"),
      km: find(charger, "sensor", "km_charged"),
      phases: find(charger, "sensor", "charging_phases"),
      command: find(charger, "sensor", "charger_command"),
      defer: find(charger, "select", "defer_surplus_charging"),
      maxPrice: find(charger, "select", "pv_max_price"),
      // "Charger max load": the current an ordered charge uses (#194).
      maxLoad: find(charger, "select", "charger_max_load"),
      // PwM PV's powers (W, grid + = import, battery + = discharge) -- where
      // the car's power comes from (_carSources()).
      pvPower: find("pv", "sensor", "pv_total"),
      gridPower: find("pv", "sensor", "grid_power"),
      batteryPower: find("pv", "sensor", "battery_power"),
      // The car at the charger; its settings and figures are attributes (#206).
      car: find(charger, "select", "car"),
      // On PwM EV: "Other" is a charger only measured by an energy meter (#89).
      type: find("ev", "select", `${charger}_type`),
    };
    this._signature = undefined;
  }

  _state(name) {
    const entityId = this._ids && this._ids[name];
    return entityId ? this._hass.states[entityId] : undefined;
  }

  _number(name) {
    const state = this._state(name);
    const value = state ? Number(state.state) : NaN;
    return state && state.state !== "" ? value : NaN;
  }

  _commandAttr(name) {
    const command = this._state("command");
    return command ? command.attributes[name] : undefined;
  }

  _carAttr(name) {
    const car = this._state("car");
    return car ? car.attributes[name] : undefined;
  }

  /** The car's daily charge limit: km, "full" or "none" -- undefined for
   * a guest car, which has no daily charge. */
  _dailyLimit() {
    return this._carAttr("daily_charge_limit") || undefined;
  }

  /** The car's own device ("car_<id>", devices.py), where it is changed. */
  _carDevice() {
    const id = this._carAttr("car_id");
    return id ? `car_${id}` : undefined;
  }

  /** Whether the daily charge runs in the coming night: not on a night
   * "Charge period" leaves out, nor when it is skipped, done or replaced by
   * "Charge tonight" (Claus 2026-12-21). */
  _dailyTonight() {
    const daily = this._dailyLimit();
    return Boolean(daily) && daily !== PWM_EV_DAILY_NONE
      && this._commandAttr("daily_tonight") !== false
      && !this._commandAttr("daily_off")
      && (this._state("skip") || {}).state !== "on";
  }

  /** One of the car's own settings (select.py's CAR_SELECTS, number.py). */
  _carEntityId(domain, key) {
    const device = this._carDevice();
    return device ? pwmFindEntityId(this._hass, device, domain, key) : undefined;
  }

  _update() {
    const t = pwmEvTexts(this._hass);
    const card = this.shadowRoot.querySelector("ha-card");
    const header = this.shadowRoot.querySelector(".header");
    const title = header.querySelector(".title");
    title.textContent = this._config.title || "";
    // The header and text sizes as in pwm-power-flow-card (issue #120).
    const headerSize = Number(this._config.header_size);
    header.style.fontSize = headerSize > 0 ? `${headerSize}px` : "";
    header.style.fontWeight = headerSize > 0 ? "400" : "";
    card.style.setProperty("--ts", String(Math.max(50, Math.min(200, Number(this._config.text_size) || 100)) / 100));
    // Issue #180: numbers in the header.
    const states = header.querySelector(".pwm-hs");
    pwmRenderHeaderStates(states, this._hass, this._config.header_entities,
      (entity) => (entity === this._ids.power ? this._color() : ""));
    header.classList.toggle("empty", !this._config.title && states.childElementCount === 0);

    // Nothing to order or change while the operator runs the charger (#202)
    // -- only the car can still be picked (Claus 2026-12-20).
    if (this._operatorControlled()) {
      if (this._panel !== "car") this._panel = null;
      this._draggingMaxLoad = false;
      this._error = undefined;
    }
    // The car's own, so it follows the car at the charger (#217).
    this._ids.skip = this._carEntityId("switch", "skip_daily_charge_tonight");
    // An open slider is not rebuilt under the user's finger -- the
    // numbers catch up when it closes.
    if (["now", "tonight", "onCar"].includes(this._panel) || this._draggingMaxLoad) return;
    const signature = [
      ...Object.keys(this._ids).map((name) => {
        const state = this._state(name);
        return state ? `${state.state}|${JSON.stringify(state.attributes)}` : "-";
      }),
      this._panel, this._error, pwmLanguage(this._hass), JSON.stringify(this._config),
    ].join("#");
    if (signature === this._signature) return;
    this._signature = signature;
    this._render(t);
  }

  _operatorControlled() {
    return this._commandAttr("reason") === PWM_EV_OPERATOR_REASON;
  }

  /** Solar yellow for a solar charge, blue for any other (grid) charge. */
  _color() {
    return this._commandAttr("mode") === "pv"
      ? pwmCssColor(this._config.solar_color) || PWM_EV_SOLAR_COLOR
      : pwmCssColor(this._config.grid_color) || PWM_EV_GRID_COLOR;
  }

  /** The status line's colour for Charger command's reason (none: grey). */
  _toneColor() {
    const reason = this._commandAttr("reason");
    const tone = Object.keys(PWM_EV_STATUS_TONES).find((key) => PWM_EV_STATUS_TONES[key].includes(reason));
    return tone ? this._colorOfTone(tone) : "";
  }

  _colorOfTone(tone) {
    return pwmCssColor(this._config[`${tone}_color`]) || PWM_EV_TONE_COLORS[tone];
  }

  /** An order on its button, in the status line's colour (Claus
   * 2026-12-18): while it charges the line is about it; otherwise it
   * waits, also when the line is about something else (a solar charge). */
  _orderColor(panel) {
    return pwmCssColor(this._config.status_color) || (this._orderRuns(panel) && this._toneColor()) || this._colorOfTone("wait");
  }

  _render(t) {
    const content = this.shadowRoot.querySelector(".content");
    const scale = Math.max(50, Math.min(100, Number(this._config.scale) || 100));
    content.style.width = `${scale}%`;
    content.style.setProperty("--pwm-ev-color", this._color());
    for (const [option, variable] of Object.entries(PWM_EV_CSS_COLOR_OPTIONS)) {
      if (!variable) continue;
      if (this._config[option]) content.style.setProperty(variable, pwmCssColor(this._config[option]));
      else content.style.removeProperty(variable);
    }
    // The state chips with their own colour: "Car connected", and "No car
    // connected" / "The car is full" -- for those the status line is left
    // out (it would say the same), so its "no car / car full" colour goes
    // on the chip. Text in the colour on a light tint of it.
    for (const [option, name] of [["connected_color", "connected"], ["idle_color", "idle"]]) {
      const color = pwmCssColor(this._config[option]);
      if (color) {
        content.style.setProperty(`--pwm-ev-${name}-bg`, `color-mix(in srgb, ${color} 18%, transparent)`);
        content.style.setProperty(`--pwm-ev-${name}-fg`, color);
      } else {
        content.style.removeProperty(`--pwm-ev-${name}-bg`);
        content.style.removeProperty(`--pwm-ev-${name}-fg`);
      }
    }
    const tone = this._toneColor();
    if (tone) content.style.setProperty("--pwm-ev-tone", tone);
    else content.style.removeProperty("--pwm-ev-tone");
    content.innerHTML = "";
    if (!this._state("command") || !this._state("state")) {
      content.insertAdjacentHTML("beforeend", `<div class="pwm-warning">${t.missing}</div>`);
      return;
    }
    // Charger type "Other" (#89): only its meter's power is known -- no
    // state, km or orders, and PwMngt can never control it.
    if (this._monitoredOnly()) {
      content.append(this._gauge(t), this._div("reason", t.monitoredOnly), this._links(t));
      return;
    }
    const chips = this._chips(t);
    content.append(this._gauge(t), chips);
    if (this._operatorControlled()) {
      content.append(this._div("operator", t.reasons[PWM_EV_OPERATOR_REASON]), this._div("daily-note", t.operatorNote));
      // Which car is plugged in is still ours to say (Claus 2026-12-20).
      const operatorCar = this._carBox(t);
      if (operatorCar) content.appendChild(operatorCar);
      content.appendChild(this._links(t));
      return;
    }
    // Not twice: the charger's State chip often says the same ("No car
    // connected"), or nearly ("The car is full" / "takes no more power").
    // A stop's hold shows when it ends, not a fixed "10 min".
    const holdUntil = this._commandAttr("stop_hold_until");
    const reason = this._commandAttr("reason") === "stopped_recently" && holdUntil
      ? t.stoppedUntil(this._time(holdUntil))
      : this._batteryRuns(t) || this._tonightTimes(t) || t.reasons[this._commandAttr("reason")];
    const shown = [...chips.children].map((chip) => chip.textContent);
    // A full car has nothing to tell -- unless a charge is ordered.
    const quiet = this._carFull() && !this._order("now") && !this._order("tonight");
    if (reason && !quiet && !shown.includes(reason)) content.appendChild(this._div("reason", reason));
    const batteryNote = this._batteryNote(t);
    if (batteryNote) content.appendChild(batteryNote);
    const alert = this._alertBox(t);
    if (alert) content.appendChild(alert);
    const car = this._carBox(t);
    if (car) content.appendChild(car);
    const km = this._kmBar(t);
    if (km) content.appendChild(km);
    // While an ordered charge runs, its current can be limited at once,
    // like Node-RED's "max ampere manuel ladning" under a manual charge.
    if (this._ordering()) {
      const maxLoad = this._maxLoadRow(t);
      if (maxLoad) {
        maxLoad.setAuto(this._adapting() && this._commandAttr("mode") === "manual");
        const box = document.createElement("div");
        box.className = "panel";
        box.appendChild(maxLoad.box);
        content.appendChild(box);
      }
    }
    content.appendChild(this._actions(t));
    content.append(...this._waitingOrders(t));
    if (this._panel === "now" || this._panel === "tonight") content.appendChild(this._orderPanel(t));
    if (this._panel === "defer") content.appendChild(this._deferPanel(t));
    const daily = this._dailyButton(t);
    if (daily) content.appendChild(daily);
    const onCar = this._onCarPanel(t);
    if (onCar) content.appendChild(onCar);
    const phones = this._phonesPanel(t);
    if (phones) content.appendChild(phones);
    if (this._error) content.appendChild(this._div("pwm-warning", t.failed(this._error)));
    content.appendChild(this._links(t));
  }

  /** Issue #229: the car didn't charge as planned (data/car_charge_alert.py)
   * -- shown until it charges again or is unplugged. */
  _alertBox(t) {
    const alert = this._commandAttr("charge_alert");
    const title = alert && t.alertTitles[alert.key];
    if (!title) return null;
    const kwh = Number(alert.kwh).toLocaleString(pwmLanguage(this._hass), { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const box = document.createElement("div");
    box.className = "alert";
    box.append(this._div("panel-title", title(alert.car_name || t.carGuest)), this._div("", t.alertText(kwh, this._time(alert.at))));
    return box;
  }

  /** Issue #229: pick the phones that are told -- offered until the user has
   * picked one or said no. */
  _phonesPanel(t) {
    const phones = this._commandAttr("phones_to_pick");
    if (!phones || !(this._hass.user && this._hass.user.is_admin)) return null;
    const panel = document.createElement("div");
    panel.className = "panel phones";
    const buttons = document.createElement("div");
    buttons.className = "buttons";
    const save = (picked) => this._call("set_message_phones", { phones: picked });
    const no = this._button(t.phonesNo, () => save([]));
    panel.append(this._div("panel-title", t.phonesTitle), this._div("daily-note", t.phonesNote));
    if (Object.keys(phones).length === 0) {
      panel.appendChild(this._div("daily-note", t.phonesNone));
      buttons.append(no);
    } else if (this._panel !== "phones") {
      buttons.append(this._button(t.phonesPick, () => {
        this._pickedPhones = [];
        this._phoneTests = {};
        this._olderPhones = false;
        this._loadPhones(phones);
        this._toggle("phones");
      }, "primary"), no);
    } else if (!this._phoneList) {
      panel.appendChild(this._div("daily-note", t.phonesLoading));
      buttons.append(this._button(t.close, () => this._close()));
    } else {
      const list = document.createElement("div");
      list.className = "list";
      const send = this._button(t.phonesSave, () => save(this._pickedPhones), "primary");
      send.disabled = this._pickedPhones.length === 0;
      // Nothing in use found: then there is nothing to hide the rest behind.
      const old = this._phoneList.filter((phone) => phone.old && !this._pickedPhones.includes(phone.action));
      const hide = !this._olderPhones && old.length > 0 && old.length < this._phoneList.length;
      for (const phone of this._phoneList) {
        if (hide && old.includes(phone)) continue;
        list.appendChild(this._phoneRow(t, phone, () => (send.disabled = this._pickedPhones.length === 0)));
      }
      if (hide) {
        list.appendChild(this._button(t.phonesOlder(old.length), () => {
          this._olderPhones = true;
          this._redraw();
        }, "older"));
      }
      panel.appendChild(this._div("daily-note", t.phonesHint));
      panel.appendChild(list);
      buttons.append(send, this._button(t.close, () => this._close()));
    }
    panel.appendChild(buttons);
    return panel;
  }

  /** Issue #231: a phone with what tells it apart, and a test message to it. */
  _phoneRow(t, phone, onPick) {
    const text = document.createElement("div");
    const seen = phone.last_seen ? t.phonesSeen(this._seenAt(phone.last_seen)) : phone.old ? t.phonesNotSeen : "";
    const details = [phone.model, phone.own ? t.phonesOwn : phone.user, seen].filter(Boolean).join(" · ");
    text.append(this._div("", phone.name), this._div("sub", details));
    const pick = this._button(text, () => {
      const on = !this._pickedPhones.includes(phone.action);
      this._pickedPhones = on
        ? [...this._pickedPhones, phone.action]
        : this._pickedPhones.filter((action) => action !== phone.action);
      pick.classList.toggle("active", on);
      pick.setAttribute("aria-pressed", String(on));
      onPick();
    }, `pick${this._pickedPhones.includes(phone.action) ? " active" : ""}`);
    pick.setAttribute("aria-pressed", String(this._pickedPhones.includes(phone.action)));
    const sent = this._phoneTests[phone.action];
    const label = { sending: t.phonesTesting, sent: t.phonesTested }[sent] || t.phonesTest;
    const test = this._button(label, () => this._testPhone(phone.action), "test");
    test.setAttribute("aria-label", `${label}: ${phone.name}`);
    test.disabled = sent === "sending";
    const row = document.createElement("div");
    row.className = "phone";
    row.append(pick, test);
    return row;
  }

  /** "today 22:25" within a day of now, otherwise the date. */
  _seenAt(iso) {
    const language = pwmLanguage(this._hass);
    const then = new Date(iso);
    const midnight = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const days = Math.round((midnight(new Date()) - midnight(then)) / 86400000);
    if (days > 1) return then.toLocaleDateString(language, { day: "numeric", month: "short" });
    const day = new Intl.RelativeTimeFormat(language, { numeric: "auto" }).format(-days, "day");
    return `${day} ${this._time(iso)}`;
  }

  /** Only when the list is opened: it is read from Recorder. The names
   * alone if that fails -- picking and testing still work. */
  _loadPhones(names) {
    this._phoneList = null;
    Promise.resolve(this._hass.callWS({
      type: "call_service", domain: PWM_DOMAIN, service: "get_message_phones", service_data: {}, return_response: true,
    }))
      .then((result) => result.response.phones)
      .catch(() => Object.entries(names).map(([action, name]) => ({ action, name })))
      .then((list) => {
        this._phoneList = list;
        this._redraw();
      });
  }

  _testPhone(phone) {
    this._error = undefined;
    this._phoneTests[phone] = "sending";
    this._redraw();
    Promise.resolve(this._hass.callService(PWM_DOMAIN, "test_message_phone", { phone }))
      .then(() => (this._phoneTests[phone] = "sent"))
      .catch((err) => {
        delete this._phoneTests[phone];
        this._error = (err && err.message) || String(err);
      })
      .finally(() => this._redraw());
  }

  _redraw() {
    this._signature = undefined;
    this._update();
  }

  _div(className, text) {
    const div = document.createElement("div");
    div.className = className;
    div.textContent = text;
    return div;
  }

  _button(content, onClick, className) {
    const button = document.createElement("button");
    if (className) button.className = className;
    if (content instanceof Node) button.appendChild(content);
    else button.textContent = content;
    button.addEventListener("click", onClick);
    return button;
  }

  /** The ring: power out of what the car can take (16 A on its phases). */
  _gauge(t) {
    const power = Math.max(0, this._number("power") || 0);
    const charging = power > PWM_EV_IDLE_W;
    const carPhases = Number(this._commandAttr("car_phases")) || 3;
    const max = PWM_EV_VOLT * PWM_EV_MAX_A * carPhases;
    const share = Math.min(100, (power / max) * 100);
    const color = this._color();
    const sources = charging ? this._carSources(power) : null;
    const current = this._number("current");
    const phases = Number(this._number("phases"));
    const details = [];
    if (charging && Number.isFinite(current)) details.push(`${Math.round(current)} A`);
    if (charging && phases > 0) details.push(t.phases(phases));
    // Always the charger's name -- the car is in the car row under the
    // chips (Claus 2026-12-20).
    const name = this._config.name || t.title(String(this._config.charger).replace("charger", ""));
    // The phases the car charges on (measured, #192) as L1/L2/L3 in the
    // phase load card's colours.
    const bars = PWM_PHASES.map((phase, i) => {
      const lit = charging && phases > i;
      return `<rect x="${76 + i * 18}" y="124" width="12" height="5" rx="2.5"
        fill="${lit ? phase.color : "var(--divider-color)"}"><title>${phase.name}</title></rect>`;
    }).join("");
    const wrap = document.createElement("div");
    wrap.innerHTML = `
      <svg viewBox="0 0 200 175">
        ${pwmRingSegment(0, 100, "var(--divider-color)", "", "round")}
        ${sources ? this._sourceSegments(sources, power, share) : pwmRingSegment(0, share, color, charging ? "live" : "")}
        <text x="100" y="92" text-anchor="middle" font-size="36" font-weight="600"
          fill="var(--primary-text-color)">${charging ? pwmFormatKw(power) : "0"}<tspan font-size="16"> kW</tspan></text>
        <text x="100" y="114" text-anchor="middle" font-size="13" fill="var(--secondary-text-color)">${
          details.length ? details.join(" · ") : t.idle}</text>
        ${bars}
        <text x="100" y="170" text-anchor="middle" font-size="13" fill="var(--secondary-text-color)">${pwmEscape(name)}</text>
      </svg>`;
    if (sources) wrap.appendChild(this._div("mix", this._mixText(sources, power)));
    return wrap;
  }

  _chips(t) {
    const chips = document.createElement("div");
    chips.className = "chips";
    const add = (cls, text) => chips.appendChild(this._div(`chip ${cls}`, text));
    const command = this._state("command");
    const mode = this._commandAttr("mode");
    if (command.state === "charge" && t.modes[mode] && !this._operatorControlled()) add(mode === "pv" ? "solar" : "net", t.modes[mode]);
    const state = this._state("state");
    const shown = this._carFull() ? PWM_EV_CAR_FULL_STATE
      // Not "The car is full" next to the alert that it isn't (#229).
      : this._commandAttr("charge_alert") && this._chargerIs(PWM_EV_CAR_FULL_STATE) ? "Inactive" : (state || {}).state;
    if (t.states[shown]) add(PWM_EV_STATE_CHIP_CLASSES[shown] || "", t.states[shown]);
    const km = this._number("km");
    if (Number.isFinite(km) && km > 0) add("", `🚗 ${t.kmCharged(Math.round(km), this._sessionKwh())}${this._sessionCost(t)}`);
    const last = this._noCar() ? this._lastCharge(t) : "";
    if (last) add("", last);
    const carPhases = Number(this._commandAttr("car_phases"));
    if (carPhases > 0 && carPhases < 3) add("warn", t.carPhases(carPhases));
    // The phase attempts belong to a charge -- noise once the car is full
    // or gone (the car's phases above stay: they are what it can take).
    const attempts = Number(this._commandAttr("phase_attempts"));
    // A session from before the limit was lowered may have made more.
    if (attempts > 0 && !this._carFull() && !this._noCar()) {
      add("warn", t.phaseAttempts(Math.min(attempts, PWM_EV_PHASE_ATTEMPTS), PWM_EV_PHASE_ATTEMPTS));
    }
    return chips;
  }

  /**
   * Where the car's power comes from now, in W. The car is an extra
   * consumer on top of the house: the house takes the sun first, then the
   * battery, and the car gets only what is left of them -- the rest is
   * grid (Claus 2026-12-17). With 500 W of sun, a house of 2000 W and a
   * car of 3500 W, all of the car is grid. The battery's part also covers
   * charging the car from the house battery. null when PwM PV's powers
   * cannot be read -- the gauge is then coloured by the charge's mode.
   */
  _carSources(carW) {
    const pv = this._number("pvPower");
    const grid = this._number("gridPower");
    const battery = this._number("batteryPower");
    if (![pv, grid, battery].every(Number.isFinite)) return null;
    const split = pwmFlowSplit(pv, grid, battery);
    // The house's own use: all that reaches the house minus the car. The
    // car's power and PwM PV's update apart, so never below 0.
    const house = Math.max(0, split.pvToHouse + split.batteryToHouse + split.gridToHouse - carW);
    const sun = Math.min(carW, Math.max(0, split.pvToHouse - house));
    const houseAfterSun = Math.max(0, house - split.pvToHouse);
    const fromBattery = Math.min(carW - sun, Math.max(0, split.batteryToHouse - houseAfterSun));
    return { sun, battery: fromBattery, grid: Math.max(0, carW - sun - fromBattery) };
  }

  /** The source shares, in order sun, battery, grid (a share under
   * PWM_EV_MIN_SOURCE_SHARE left out). */
  _sourceParts(sources, carW) {
    const colors = {
      sun: pwmCssColor(this._config.solar_color) || PWM_EV_SOLAR_COLOR,
      battery: pwmCssColor(this._config.battery_color) || PWM_EV_BATTERY_COLOR,
      grid: pwmCssColor(this._config.grid_color) || PWM_EV_GRID_COLOR,
    };
    return ["sun", "battery", "grid"]
      .map((key) => ({ key, share: carW > 0 ? sources[key] / carW : 0, color: colors[key] }))
      .filter((part) => part.share >= PWM_EV_MIN_SOURCE_SHARE);
  }

  /** The filled part of the ring, split by source. */
  _sourceSegments(sources, carW, filled) {
    const parts = this._sourceParts(sources, carW);
    const total = parts.reduce((sum, part) => sum + part.share, 0) || 1;
    let from = 0;
    return parts.map((part) => {
      const to = from + (filled * part.share) / total;
      const segment = pwmRingSegment(from, to, part.color, "live");
      from = to;
      return segment;
    }).join("");
  }

  /** "☀ 57 % · ⚡ 43 %" under the ring. */
  _mixText(sources, carW) {
    const icons = { sun: "☀", battery: "🔋", grid: "⚡" };
    const parts = this._sourceParts(sources, carW);
    const total = parts.reduce((sum, part) => sum + part.share, 0) || 1;
    return parts.map((part) => `${icons[part.key]} ${Math.round((part.share / total) * 100)} %`).join(" · ");
  }

  _time(iso) {
    return new Date(iso).toLocaleTimeString(pwmLanguage(this._hass), { hour: "2-digit", minute: "2-digit" });
  }

  /** The session's energy behind "km charged", e.g. "2,4" -- so the km
   * can be checked against the charger (Claus 2026-12-16). */
  _sessionKwh() {
    const km = this._state("km");
    const kwh = Number(km && km.attributes.session_energy_kwh);
    if (!(kwh > 0)) return "";
    return kwh.toLocaleString(pwmLanguage(this._hass), { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  }

  /** What the last car charged, once it has left -- a night's charge is
   * often over and the car gone before anyone looks (Claus 2026-12-20). */
  _lastCharge(t) {
    const km = this._state("km");
    const { last_session_km: lastKm, last_session_energy_kwh: kwh, last_session_end: end } = (km && km.attributes) || {};
    if (!(lastKm > 0) || !(kwh > 0) || !end) return "";
    const language = pwmLanguage(this._hass);
    const when = new Date(end).toLocaleString(language, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    const text = t.lastCharge(when, lastKm, kwh.toLocaleString(language, { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
    return text + this._costText(t, km.attributes.last_session_cost);
  }

  /** What the car plugged in has charged for -- not while it charges
   * (Claus 2026-12-23). */
  _sessionCost(t) {
    if (this._number("power") > PWM_EV_IDLE_W) return "";
    return this._costText(t, this._state("km").attributes.session_cost);
  }

  /** " · 4 kr.", or "" when the cost isn't known (charger_data.py's
   * SessionCost: what was bought, sun and house battery are 0). */
  _costText(t, cost) {
    return typeof cost === "number" ? ` · ${pwmNoBreak(this._wholeKr(t, cost))}` : "";
  }

  /** Km charged against what is still missing -- an order or the daily charge. */
  _kmBar(t) {
    // Nothing is missing from a car that is full or not there.
    if (this._carFull() || this._noCar()) return null;
    const mode = this._commandAttr("mode");
    const ordering = this._ordering();
    // The daily charge is only missing something when it charges in the
    // coming night -- not on Saturday with "Weekdays" (Claus 2026-12-19).
    // The km charged are on the chip under the ring either way.
    const paused = this._commandAttr("reason") === "fuse_paused";
    if (!ordering && !paused && !this._dailyTonight()) return null;
    // A daily charge of "Full" reads as Node-RED's 1000 km on Remaining
    // (charger_data.DAILY_FULL_KM) -- shown as "until the car is full".
    const daily = this._dailyLimit();
    const full = ordering ? this._orderFull(mode) : daily === PWM_EV_DAILY_FULL;
    const charged = Math.max(0, Math.round(this._number("km") || 0));
    const remaining = Number(this._commandAttr("km_remaining"));
    if (!full && !(remaining > 0)) return null;
    // An order for km counts from the km charged when it was made, while
    // the session's km may include an earlier charge with the car still
    // plugged in: the bar shows the order, and the earlier km below it
    // (Claus 2026-12-17). The daily charge counts the whole session.
    const ordered = ordering && !full ? Number(this._commandAttr(mode === "manual" ? "charge_now_km" : "charge_tonight_km")) : NaN;
    const byOrder = ["manual", "tonight"].includes(mode) && ordered > 0;
    const done = byOrder ? Math.max(0, Math.round(ordered - remaining)) : charged;
    const before = byOrder ? Math.max(0, charged - done) : 0;
    const box = document.createElement("div");
    box.className = "km";
    const label = document.createElement("div");
    label.className = "km-label";
    label.append(
      this._div("", byOrder ? t.kmOfOrder(done, Math.round(ordered)) : t.kmCharged(charged, this._sessionKwh())),
      this._div("", full ? t.fillCar : t.kmRemaining(Math.round(remaining)))
    );
    const bar = document.createElement("div");
    bar.className = "km-bar";
    const fill = document.createElement("div");
    fill.className = full ? "km-fill full" : "km-fill";
    if (!full) fill.style.width = `${Math.min(100, (done / (done + remaining)) * 100)}%`;
    bar.appendChild(fill);
    box.append(label, bar);
    if (before > 0) box.appendChild(this._div("km-note", t.kmBefore(before, charged)));
    if (mode === "daily" || (!ordering && !paused)) box.appendChild(this._div("km-note", t.byMorning));
    return box;
  }

  /** An ordered charge runs: "Charge now", "Charge tonight" or the daily charge. */
  _ordering() {
    const command = this._state("command");
    return Boolean(command) && command.state === "charge"
      && ["manual", "tonight", "daily"].includes(this._commandAttr("mode"));
  }

  /** The order of one kind charges now, or is paused for the fuse. */
  _orderRuns(when) {
    if (this._ordering()) return this._commandAttr("mode") === (when === "now" ? "manual" : "tonight");
    if (this._commandAttr("reason") !== "fuse_paused" || !this._order(when)) return false;
    return when === "now" || !this._order("now");
  }

  /** "Charger max load" in A, or NaN. */
  _maxLoad() {
    return this._number("maxLoad");
  }

  /**
   * "Max current" for an ordered charge: - / slider / + over the select's
   * options (6-16 A). Saved at once -- when the slider is let go -- and
   * the charge follows at its next adjustment (data/charger_command.py).
   */
  /** "Charge now" follows the house battery (#200). */
  _adapting() {
    return this._commandAttr("battery_way") === PWM_EV_BATTERY_ADAPT;
  }

  /** "Charger max load" as {box, setAuto}: setAuto(true) greys it out,
   * because PwMngt sets the current itself (#200). */
  _maxLoadRow(t) {
    const select = this._state("maxLoad");
    const options = select && Array.isArray(select.attributes.options)
      ? select.attributes.options.map(Number).filter(Number.isFinite).sort((a, b) => a - b)
      : [];
    if (!options.length) return null;
    const min = options[0];
    const max = options[options.length - 1];
    let value = Number.isFinite(this._maxLoad()) ? this._maxLoad() : max;
    const wrap = document.createElement("div");
    wrap.className = "max-load";
    const row = document.createElement("div");
    row.className = "row";
    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = String(min);
    slider.max = String(max);
    slider.step = "1";
    const shown = this._div("value", "");
    let auto = false;
    const show = (next) => {
      value = Math.min(max, Math.max(min, Math.round(next)));
      slider.value = String(value);
      shown.textContent = auto ? t.maxAmpsAuto : t.amps(value);
    };
    // Letting go of the slider fires both pointerup and change: one call.
    let sent = value;
    const save = () => {
      this._draggingMaxLoad = false;
      if (value === sent) return;
      sent = value;
      this._callHa("select", "select_option", { entity_id: this._ids.maxLoad, option: String(value) });
    };
    slider.addEventListener("pointerdown", () => { this._draggingMaxLoad = true; });
    slider.addEventListener("input", () => show(Number(slider.value)));
    for (const name of ["change", "pointerup", "pointercancel"]) slider.addEventListener(name, save);
    const less = this._button("−", () => { show(value - 1); save(); });
    const more = this._button("+", () => { show(value + 1); save(); });
    row.append(less, slider, more, shown);
    const note = this._div("daily-note", t.maxAmpsAutoSub);
    const setAuto = (on) => {
      auto = on;
      for (const control of [less, slider, more]) control.disabled = on;
      wrap.classList.toggle("locked", on);
      note.hidden = !on;
      show(value);
    };
    wrap.append(this._div("panel-title", t.maxAmpsTitle), row, note);
    setAuto(false);
    return { box: wrap, setAuto };
  }

  _orderFull(mode) {
    if (mode === "manual") return Boolean(this._commandAttr("charge_now_full"));
    if (mode === "tonight") return Boolean(this._commandAttr("charge_tonight_full"));
    if (mode === "daily") return this._dailyLimit() === PWM_EV_DAILY_FULL;
    return false;
  }

  /** The order of one kind as {km, full}, or null. */
  _order(when) {
    const prefix = when === "now" ? "charge_now" : "charge_tonight";
    const full = Boolean(this._commandAttr(`${prefix}_full`));
    const km = Number(this._commandAttr(`${prefix}_km`));
    if (full) return { km: null, full: true };
    return km > 0 ? { km, full: false } : null;
  }

  /** When tonight's order charges, while it waits (#198): the periods
   * still to come. */
  _tonightTimes(t) {
    const waits = this._commandAttr("reason") === "ordered_tonight";
    const midnight = waits && t.fromMidnight[this._commandAttr("charge_tonight_from_midnight")];
    if (midnight) return midnight;
    if (waits && this._commandAttr("charge_tonight_waits_for_prices") === true) return t.waitsForPrices;
    const text = { ordered_tonight: t.chargesTonight, waiting_for_cheap_hours: t.chargesAgain }[this._commandAttr("reason")];
    const periods = this._comingPeriods(t);
    return text && periods ? text(periods) : "";
  }

  /** The night plan's periods still to come, as "02.00–03.30, ... · approx.
   * 4 kr." -- for "Charge tonight" or the daily charge, whichever
   * follows the plan. The cost is left out when a period's isn't known. */
  _comingPeriods(t) {
    const periods = this._commandAttr("charge_tonight_periods");
    if (!Array.isArray(periods)) return "";
    const coming = periods.filter((period) => new Date(period.start) > new Date());
    const times = coming.map((period) => `${this._time(period.start)}–${this._time(period.end)}`).join(", ");
    if (!coming.length || !coming.every((period) => Number.isFinite(period.cost))) return times;
    const cost = coming.reduce((sum, period) => sum + period.cost, 0);
    return `${times} · ${pwmNoBreak(t.approx(this._wholeKr(t, cost)))}`;
  }

  _orderText(t, order, adapting) {
    if (!order) return t.none;
    const text = order.full ? t.full : t.km(order.km);
    // A limited current shows on the order, without opening the panel.
    const maxLoad = this._maxLoad();
    return !adapting && Number.isFinite(maxLoad) && maxLoad < PWM_EV_MAX_A ? `${text} · ${t.maxAmps(maxLoad)}` : text;
  }

  /** Charger type "Other" (#89): only its meter's power is known. */
  _monitoredOnly() {
    return (this._state("type") || {}).state === PWM_EV_TYPE_OTHER;
  }

  /** No car plugged in: "Charge now" is then an order that waits for one
   * (charger_command.py keeps it until a car is plugged in, #194). */
  _noCar() {
    return this._chargerIs(PWM_EV_NO_CAR_STATE);
  }

  /** "No demand": the car takes no power -- full, or held by its own
   * charge limit or timer, which the card cannot tell apart. The charger
   * is stopped right after and then only says "Inactive", so Charger
   * command remembers it (Claus 2026-12-21). Not when PwMngt knows that
   * the car still misses power (#229). */
  _carFull() {
    if (this._commandAttr("charge_alert")) return false;
    return this._chargerIs(PWM_EV_CAR_FULL_STATE)
      || (this._commandAttr("car_full") === true && PWM_EV_RESTING_STATES.some((state) => this._chargerIs(state)));
  }

  _chargerIs(state) {
    const charger = this._state("state");
    return Boolean(charger) && charger.state === state;
  }

  _actions(t) {
    const row = document.createElement("div");
    row.className = "actions";
    const tile = (label, sub, panel, active, muted = false, color = "") => {
      const inner = document.createDocumentFragment();
      const subLine = this._div("sub", sub);
      subLine.style.color = color;
      inner.append(this._div("", label), subLine);
      const classes = [active ? "active" : "", this._panel === panel ? "open" : "", muted ? "muted" : ""]
        .join(" ")
        .trim();
      return this._button(inner, () => this._toggle(panel), classes);
    };
    const now = this._order("now");
    const tonight = this._order("tonight");
    // A full car takes nothing now: the orders are toned down but still
    // there, since "No demand" may only be the car's own limit.
    const carFull = this._carFull();
    const orderTile = (label, order, panel, extra = "") =>
      tile(label, order || !carFull ? `${this._orderText(t, order, panel === "now" && this._adapting())}${order ? extra : ""}` : t.carFullSub, panel, Boolean(order),
        carFull && !order, order ? this._orderColor(panel) : "");
    const solar = this._solarStatus(t);
    row.append(
      orderTile(this._noCar() ? t.chargeOnPlugIn : t.chargeNow, now, "now",
        this._commandAttr("battery_way") ? ` · ${t.batteryShort}` : ""),
      orderTile(t.chargeTonight, tonight, "tonight"),
      tile(t.solar, solar.text, "defer", solar.active, carFull || this._noCar())
    );
    return row;
  }

  /** Issue #217: "Charge tonight" belongs to the car. A line for the one
   * at this charger while its car is away -- kept since the car was
   * unplugged, or just placed for the one that comes -- and one for each order
   * that waits for a car no charger shows. */
  _waitingOrders(t) {
    const lines = [];
    const away = this._commandAttr("charge_tonight_car");
    if (away) {
      const kept = this._commandAttr("charge_tonight_kept");
      lines.push(this._div("daily-note", kept ? t.tonightKept(away) : t.tonightFor(away)));
    }
    for (const order of this._commandAttr("waiting_orders") || []) {
      const text = t.tonightWaits(order.car, order.full ? t.fullLower : t.km(order.km));
      const line = this._div("daily-note", `${text} · ${t.cancelLower}`);
      const data = { charger: this._config.charger, when: "tonight", car: order.car_id };
      pwmLinkText(this, line, t.cancelLower, () => this._call("reset_car_charge", data), "text-link", true);
      lines.push(line);
    }
    return lines;
  }

  /** "Solar charging": the pause first, then a stop for the sale price,
   * else the limit that applies. */
  _solarStatus(t) {
    const defer = this._state("defer");
    const until = this._commandAttr("deferred_until");
    if (defer && defer.state === "Until tomorrow") return { text: t.pausedMidnight, active: true };
    if (defer && defer.state !== "Inactive" && until) return { text: t.pausedUntil(this._time(until)), active: true };
    // Issue #197: also with "No limit".
    if (this._commandAttr("reason") === "price_above_max" || this._commandAttr("sun_sold")) {
      return { text: t.stoppedPrice(this._kr(t, this._commandAttr("sale_price"))), active: true };
    }
    const max = this._state("maxPrice");
    if (!max || !Number.isFinite(Number(max.state))) return { text: t.onAlways, active: false };
    return { text: t.onMax(this._kr(t, max.state)), active: false };
  }

  /** What a charge costs, in whole kr (Claus 2026-12-23) -- a price per kWh
   * keeps its decimals in _kr(). "+ 0" turns -0 into 0. */
  _wholeKr(t, cost) {
    return t.kr((Math.round(cost) + 0).toLocaleString(pwmLanguage(this._hass)));
  }

  _kr(t, value) {
    const number = Number(value);
    if (value === null || value === undefined || !Number.isFinite(number)) return t.none;
    const lang = pwmLanguage(this._hass);
    return t.kr(number.toLocaleString(lang, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  }

  _toggle(panel) {
    if (this._panel === panel) {
      this._close();
      return;
    }
    this._panel = panel;
    this._error = undefined;
    if (panel === "now" || panel === "tonight") {
      const order = this._order(panel);
      this._value = order ? (order.full ? PWM_EV_SLIDER_FULL : order.km) : PWM_EV_DEFAULT_KM;
      this._night = this._nightDefaults(order);
      this._battery = this._batteryDefaults();
    }
    this._signature = undefined;
    this._render(pwmEvTexts(this._hass));
  }

  /** What "Charge tonight" starts from (#198): the order's own choices,
   * else the cheapest hours (Claus 2027-01-02), done by 06, with the unit
   * last used for the car. */
  _nightDefaults(order) {
    const ordered = order && order.full ? this._commandAttr("charge_tonight_way") : undefined;
    const way = ordered || PWM_EV_WAY_CHEAPEST;
    const orderedHour = order ? this._commandAttr("charge_tonight_ready_by") : undefined;
    const readyBy = Number(orderedHour) || PWM_EV_READY_BY_DEFAULT;
    return { way, readyBy, ...this._onCarDefaults() };
  }

  /** The unit and figure for "On the car now": what was entered before (with
   * what was charged since) or 0, unless it is set again. */
  _onCarDefaults() {
    const unit = PWM_EV_STATE_UNITS[this._carAttr("state_unit")] ? this._carAttr("state_unit") : "km";
    return { unit, value: this._statedFigure(unit) || 0, typed: false };
  }

  /** What was entered before, or undefined. */
  _statedFigure(unit) {
    if (!this._carAttr("data_stated") || this._carAttr("data_assumed_empty")) return undefined;
    const figure = this._carAttr(unit === "km" ? "range_km" : "battery");
    return Number.isFinite(figure) ? figure : undefined;
  }

  /** The figure as pwmngt.charge_car's field -- {} when what was entered
   * before still holds. */
  _onCarData(night) {
    if (!night.typed && this._carAttr("data_stated")) return {};
    return { [PWM_EV_STATE_UNITS[night.unit].field]: night.value };
  }

  /** "On the car now": - / slider / + and the unit. onChange after each change. */
  _onCarFields(t, night, onChange) {
    const box = document.createElement("div");
    const row = document.createElement("div");
    row.className = "row";
    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = "0";
    slider.setAttribute("aria-label", t.onCarTitle);
    const shown = this._div("value", "");
    const show = () => {
      const unit = PWM_EV_STATE_UNITS[night.unit];
      const fullKm = this._carAttr("full_range_km") * PWM_EV_RANGE_HEADROOM || PWM_EV_RANGE_DEFAULT_KM;
      const end = night.unit === "km" ? Math.max(fullKm, night.value) : 100;
      slider.max = String(Math.ceil(end / unit.step) * unit.step);
      slider.step = String(unit.step);
      slider.value = String(night.value);
      shown.textContent = `${night.value} ${unit.label}`;
      onChange();
    };
    const set = (value) => {
      night.value = Math.min(Number(slider.max), Math.max(0, value));
      night.typed = true;
      show();
    };
    const nudge = (sign) => set(night.value + sign * PWM_EV_STATE_UNITS[night.unit].step);
    slider.addEventListener("input", () => set(Number(slider.value)));
    row.append(this._button("−", () => nudge(-1)), slider, this._button("+", () => nudge(1)), shown);

    const head = this._div("on-car", "");
    const buttons = Object.entries(PWM_EV_STATE_UNITS).map(([unit, { label }]) => {
      const button = this._button(label, () => {
        if (night.unit === unit) return;
        // Another unit starts from what was entered before, not from the
        // other unit's number.
        Object.assign(night, { unit, value: this._statedFigure(unit) || 0, typed: false });
        buttons.forEach((other) => other.classList.toggle("active", other === button));
        show();
      }, night.unit === unit ? "active" : "");
      return button;
    });
    head.append(this._div("panel-title", t.onCarTitle), ...buttons);
    box.append(head, row);
    show();
    return box;
  }

  /** "Done by": the hours to choose from, for km and for "Full" in the cheapest hours. */
  _readyBy(t) {
    const box = document.createElement("div");
    const hours = document.createElement("div");
    hours.className = "grid hours";
    const buttons = PWM_EV_READY_BY.map((hour) => {
      const button = this._button(String(hour).padStart(2, "0"), () => {
        this._night.readyBy = hour;
        buttons.forEach((other) => other.classList.toggle("active", other === button));
      }, this._night.readyBy === hour ? "active" : "");
      return button;
    });
    hours.append(...buttons);
    box.append(this._div("panel-title", t.readyByTitle), hours, this._div("daily-note", t.readyByNote));
    return box;
  }

  /** Whether "Full" is about to be ordered for a car planned as empty,
   * because what is on it isn't filled in. */
  _onCarUnfilled() {
    const night = this._night;
    return night.way === PWM_EV_WAY_CHEAPEST && !this._carAttr("intelligent") && night.value === 0;
  }

  /** The choices under "Full" tonight (#198). */
  _fullNight(t) {
    const night = this._night;
    const box = document.createElement("div");
    box.className = "night-choices";
    if (!this._carAttr("car_id")) {
      night.way = PWM_EV_WAY_MIDNIGHT;
      box.appendChild(this._div("daily-note", t.guestMidnight));
      return box;
    }
    const draw = () => {
      box.innerHTML = "";
      const ways = document.createElement("div");
      ways.className = "grid ways";
      for (const [way, label] of [[PWM_EV_WAY_CHEAPEST, t.wayCheapest], [PWM_EV_WAY_MIDNIGHT, t.wayMidnight]]) {
        ways.appendChild(this._button(label, () => {
          night.way = way;
          draw();
        }, night.way === way ? "active" : ""));
      }
      box.append(this._div("panel-title", t.fullWayTitle), ways);
      if (night.way === PWM_EV_WAY_MIDNIGHT) {
        box.appendChild(this._div("daily-note", t.midnightNote));
        return;
      }
      if (this._carAttr("intelligent")) {
        const figures = this._carAttr("data_known") ? this._carFigures(t) : [];
        box.appendChild(this._div("daily-note", figures.length ? t.carReads(figures.join(" · ")) : t.carReadsNone));
      } else {
        const note = this._div("daily-note", t.onCarEmpty);
        box.append(this._onCarFields(t, night, () => { note.hidden = night.value !== 0; }), note);
      }
      box.appendChild(this._readyBy(t));
    };
    draw();
    return box;
  }

  /** Whether the daily charge to "Full" could use the cheapest hours if the
   * user entered what is on the car (#198) -- only for a car PwMngt can't
   * read, and optional. */
  _onCarUseful() {
    return this._dailyLimit() === PWM_EV_DAILY_FULL && Boolean(this._carAttr("car_id")) && !this._carAttr("intelligent")
      && this._dailyTonight() && !this._carFull() && !this._noCar();
  }

  /** The link for it under the daily switch, and its small panel. */
  _onCarPanel(t) {
    if (!this._onCarUseful()) return null;
    if (this._panel !== "onCar") {
      const text = this._carAttr("data_known") && !this._carAttr("data_assumed_empty") ? t.onCarChange : t.onCarDaily;
      const note = this._div("daily-note", text);
      pwmLinkText(this, note, text, () => {
        this._night = this._onCarDefaults();
        this._toggle("onCar");
      }, "text-link");
      return note;
    }
    const night = this._night;
    const panel = document.createElement("div");
    panel.className = "panel";
    const save = this._button(t.onCarSave, () => {
      const data = this._onCarData(night);
      if (Object.keys(data).length) this._call("set_car_state", { charger: this._config.charger, ...data });
      else this._close();
    }, "primary");
    // Optional here: an untouched 0 isn't saved.
    const check = () => { save.disabled = !night.typed && night.value === 0; };
    const buttons = document.createElement("div");
    buttons.className = "buttons";
    buttons.append(save, this._button(t.close, () => this._close()));
    panel.append(this._onCarFields(t, night, check), buttons);
    return panel;
  }

  _close() {
    this._panel = null;
    this._signature = undefined;
    this._update();
  }

  /**
   * Like the battery card's night editor (#105): - / slider / + in steps
   * of 10 km, from 10 to 490 km, and its top step is "Full" (Claus
   * 2026-12-16). Shortcuts, then start/order, cancel and close.
   */
  _orderPanel(t) {
    const when = this._panel;
    const clamp = (value) =>
      Math.min(PWM_EV_SLIDER_FULL, Math.max(PWM_EV_SLIDER_MIN, Math.round(value / PWM_EV_SLIDER_STEP) * PWM_EV_SLIDER_STEP));
    const label = (value) => (value >= PWM_EV_SLIDER_FULL ? t.full : t.km(value));
    const panel = document.createElement("div");
    panel.className = "panel";
    if (this._carFull()) panel.appendChild(this._div("daily-note", t.carFullHint));
    const row = document.createElement("div");
    row.className = "row";
    const battery = when === "now" ? this._batteryBox(t) : null;
    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = String(PWM_EV_SLIDER_MIN);
    slider.max = String(PWM_EV_SLIDER_FULL);
    slider.step = String(PWM_EV_SLIDER_STEP);
    const shown = this._div("value", "");
    // An order's km count from when it starts, not from when the car was
    // plugged in -- also one that replaces the running one (Claus 2026-12-18).
    const replaces = this._orderRuns(when);
    const charged = Math.round(this._number("km") || 0);
    const note = this._div("daily-note", "");
    const update = (next) => {
      this._value = clamp(next);
      slider.value = String(this._value);
      shown.textContent = label(this._value);
      const counted = charged > 0 && this._value < PWM_EV_SLIDER_FULL;
      const text = when === "now" || replaces ? t.kmFromNow : t.kmTonight;
      note.textContent = counted ? text(this._value, charged) : "";
      showNight();
      if (battery) battery.update();
    };
    // Tonight: done by when, and for "Full" also how and what is on the
    // car (#198). Only rebuilt when the slider goes to or from "Full".
    const nightBox = document.createElement("div");
    let nightFull;
    const order = this._button("", () => {
      if (when === "tonight" && this._value >= PWM_EV_SLIDER_FULL && this._onCarUnfilled()) {
        pwmConfirmDialog(t.onCarAskTitle, t.onCarAsk, t.onCarAskBack, t.onCarAskConfirm, () => send());
        return;
      }
      send();
    }, "primary");
    const showNight = () => {
      const full = this._value >= PWM_EV_SLIDER_FULL;
      if (when !== "tonight" || full === nightFull) return;
      nightFull = full;
      nightBox.innerHTML = "";
      if (full) {
        nightBox.appendChild(this._fullNight(t));
        return;
      }
      const box = this._readyBy(t);
      box.className = "night-choices";
      nightBox.appendChild(box);
    };
    slider.addEventListener("input", () => update(Number(slider.value)));
    row.append(
      this._button("−", () => update(this._value - PWM_EV_SLIDER_STEP)),
      slider,
      this._button("+", () => update(this._value + PWM_EV_SLIDER_STEP)),
      shown
    );
    update(this._value);

    const quick = document.createElement("div");
    quick.className = "grid";
    quick.classList.add("quick");
    for (const km of PWM_EV_QUICK_KM) quick.appendChild(this._button(t.km(km), () => update(km)));
    quick.appendChild(this._button(t.full, () => update(PWM_EV_SLIDER_FULL)));

    const buttons = document.createElement("div");
    buttons.className = "buttons";
    const send = () => {
      const full = this._value >= PWM_EV_SLIDER_FULL;
      const data = { charger: this._config.charger, when, full };
      if (battery && this._battery.on) {
        data.battery_way = this._battery.way;
        data.battery_stop_soc = this._battery.stop;
      }
      if (!full) data.km = this._value;
      if (!full && when === "tonight") data.ready_by = this._night.readyBy;
      if (full && when === "tonight") {
        const night = this._night;
        data.way = night.way;
        if (night.way === PWM_EV_WAY_CHEAPEST) {
          data.ready_by = night.readyBy;
          if (!this._carAttr("intelligent")) Object.assign(data, this._onCarData(night));
        }
      }
      this._call("charge_car", data);
    };
    const startText = this._noCar() ? t.startOnPlugIn : t.start;
    const orderText = when === "now" ? startText : t.order;
    order.textContent = replaces ? t.startOver : orderText;
    // Issue #200: the battery's part can be changed without the km starting
    // over -- then that is the main button.
    if (battery && this._order("now")) {
      const save = this._button(t.batterySave, () => {
        const picked = this._battery;
        const data = { charger: this._config.charger, battery_way: picked.on ? picked.way : "off" };
        if (picked.on) data.battery_stop_soc = picked.stop;
        this._call("set_car_battery", data);
      }, "primary");
      battery.onChange = () => {
        const changed = this._batteryChanged();
        save.hidden = !changed;
        order.classList.toggle("primary", !changed);
      };
      battery.onChange();
      buttons.appendChild(save);
    }
    buttons.appendChild(order);
    if (this._order(when)) {
      buttons.appendChild(this._button(t.cancel, () =>
        this._call("reset_car_charge", { charger: this._config.charger, when })));
    }
    buttons.appendChild(this._button(t.close, () => this._close()));
    panel.append(row, quick, note, nightBox);
    if (battery) panel.appendChild(battery.box);
    // The same "Charger max load" as under a running order, so the current
    // can be limited before the charge starts.
    const maxLoad = this._maxLoadRow(t);
    if (maxLoad) {
      panel.appendChild(maxLoad.box);
      if (battery) {
        const changed = battery.onChange;
        battery.onChange = () => {
          changed();
          maxLoad.setAuto(this._battery.on && this._battery.way === PWM_EV_BATTERY_ADAPT);
        };
        battery.onChange();
      }
    }
    panel.appendChild(buttons);
    return panel;
  }

  /** Issue #200: the house battery's part of the running "Charge now", or
   * off and the proposed stop SoC. */
  _batteryDefaults() {
    const way = this._commandAttr("battery_way");
    const offer = this._commandAttr("battery_offer") || {};
    return {
      on: Boolean(way),
      way: way || PWM_EV_BATTERY_ADAPT,
      stop: way ? this._commandAttr("battery_stop_soc") : offer.proposed_stop_soc,
    };
  }

  _batteryChanged() {
    const running = this._batteryDefaults();
    const picked = this._battery;
    return picked.on !== running.on || (picked.on && (picked.way !== running.way || picked.stop !== running.stop));
  }

  /** "Use the house battery" in the "Charge now" panel: a switch, the two
   * ways, the stop SoC, and what the battery gives. Null while PwMngt
   * doesn't steer the chargers. */
  _batteryBox(t) {
    const offer = this._commandAttr("battery_offer");
    if (!offer) return null;
    const picked = this._battery;
    const usable = !offer.blocked && Number.isFinite(offer.min_stop_soc) && Number.isFinite(offer.max_stop_soc);
    const box = document.createElement("div");
    box.className = "battery";
    const result = { box, update: () => {}, onChange: () => {} };
    if (!usable && !picked.on) {
      const text = this._div("text", "");
      text.append(this._div("", t.batteryUse), this._div("sub", t.batteryBlocked[offer.blocked] || t.batteryBlocked.unknown));
      const button = this._button(text, () => {}, "daily off locked");
      button.disabled = true;
      button.appendChild(this._div("switch", ""));
      box.appendChild(button);
      return result;
    }
    const draw = () => {
      box.innerHTML = "";
      const text = this._div("text", "");
      text.append(this._div("", t.batteryUse), this._div("sub", picked.on ? t.batteryOnSub : t.batteryOffSub));
      const button = this._button(text, () => {
        picked.on = !picked.on;
        draw();
        result.onChange();
      }, picked.on ? "daily" : "daily off");
      button.setAttribute("role", "switch");
      button.setAttribute("aria-checked", String(picked.on));
      button.appendChild(this._div("switch", ""));
      box.appendChild(button);
      result.update = () => {};
      if (!picked.on || !usable) return;
      const ways = document.createElement("div");
      ways.className = "grid ways";
      for (const [way, label, sub] of [
        [PWM_EV_BATTERY_ADAPT, t.batteryAdapt, t.batteryAdaptSub],
        [PWM_EV_BATTERY_MAX, t.batteryMax, t.batteryMaxSub],
      ]) {
        const inner = document.createDocumentFragment();
        inner.append(this._div("", label), this._div("sub", sub));
        ways.appendChild(this._button(inner, () => {
          picked.way = way;
          draw();
          result.onChange();
        }, picked.way === way ? "active" : ""));
      }
      box.append(ways, ...this._batteryStop(t, offer, result));
    };
    draw();
    return result;
  }

  /** The stop SoC's slider, and what it means for the car and the house. */
  _batteryStop(t, offer, result) {
    const picked = this._battery;
    const row = document.createElement("div");
    row.className = "row";
    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = String(offer.min_stop_soc);
    slider.max = String(offer.max_stop_soc);
    slider.step = String(PWM_EV_BATTERY_STEP);
    const shown = this._div("value", "");
    const notes = document.createElement("div");
    result.update = () => notes.replaceChildren(...this._batteryNotes(t, offer));
    const show = (value) => {
      const stepped = Math.round(value / PWM_EV_BATTERY_STEP) * PWM_EV_BATTERY_STEP;
      picked.stop = Math.min(offer.max_stop_soc, Math.max(offer.min_stop_soc, stepped));
      slider.value = String(picked.stop);
      shown.textContent = `${picked.stop} %`;
      result.update();
      result.onChange();
    };
    slider.addEventListener("input", () => show(Number(slider.value)));
    row.append(
      this._button("−", () => show(picked.stop - PWM_EV_BATTERY_STEP)),
      slider,
      this._button("+", () => show(picked.stop + PWM_EV_BATTERY_STEP)),
      shown
    );
    show(Number.isFinite(picked.stop) ? picked.stop : offer.max_stop_soc);
    return [this._div("panel-title", t.batteryStopTitle), row, notes];
  }

  _batteryNotes(t, offer) {
    const { way, stop } = this._battery;
    const number = (kwh) => kwh.toLocaleString(pwmLanguage(this._hass), { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const notes = [];
    const warn = (text) => notes.push(this._div("warn", text));
    const full = this._value >= PWM_EV_SLIDER_FULL;
    const ends = way === PWM_EV_BATTERY_ADAPT
      ? t.batteryAdaptEnds(stop)
      : t.batteryMaxEnds(full ? t.batteryUntilFull : t.batteryUntilKm(this._value));
    if (offer.kwh_per_point > 0) {
      const kwh = Math.max(0, offer.soc - stop) * offer.kwh_per_point;
      const km = Math.round(kwh * (Number(this._carAttr("km_per_kwh")) || 0));
      const enough = !full && km >= this._value;
      notes.push(this._div("daily-note", `${t.batteryGives(number(kwh), km)} ${enough ? t.batteryEnough : ends}`));
      const missing = (offer.house_need_soc - stop) * offer.kwh_per_point;
      if (offer.house_need_soc !== null && missing >= PWM_EV_BATTERY_SHORT_KWH) warn(t.batteryHouseShort(number(missing)));
    } else {
      notes.push(this._div("daily-note", ends));
    }
    if (offer.sale_ahead) warn(t.batterySale);
    if (this._otherUsesBattery()) warn(t.batteryTakes);
    return notes;
  }

  /** One car at a time uses the battery; the newest choice wins. */
  _otherUsesBattery() {
    return pwmChargerIds(this._hass).some((charger) => {
      if (charger === this._config.charger) return false;
      const entityId = pwmFindEntityId(this._hass, charger, "sensor", "charger_command");
      const command = entityId ? this._hass.states[entityId] : undefined;
      return Boolean(command && command.attributes.battery_way);
    });
  }

  _batteryRuns(t) {
    const text = t.batteryRuns[this._commandAttr("reason")];
    return text ? text(this._commandAttr("battery_stop_soc")) : "";
  }

  /** Why the battery stopped charging the car -- until a new order, or the
   * car is unplugged. */
  _batteryNote(t) {
    const why = t.batteryEnded[this._commandAttr("battery_note")];
    if (!why) return null;
    return this._div("daily-note", this._order("now") ? t.batteryGoesOn(why) : t.batteryStopped(why));
  }

  /** "Solar charging": the pause and the max sale price. A choice is
   * saved at once and closes the panel (Claus 2026-12-16) - its effect is
   * the status line on the card. */
  _deferPanel(t) {
    const panel = document.createElement("div");
    panel.className = "panel";
    const choices = (entityKey, options, label, className) => {
      const current = this._state(entityKey);
      const grid = document.createElement("div");
      grid.className = className;
      for (const option of options) {
        grid.appendChild(this._button(label(option), () => {
          this._panel = null;
          this._callHa("select", "select_option", { entity_id: this._ids[entityKey], option });
        }, current && current.state === option ? "active" : ""));
      }
      return grid;
    };
    panel.append(
      this._div("panel-title", t.pauseTitle),
      choices("defer", Object.keys(t.deferOptions), (option) => t.deferOptions[option], "grid"),
      this._div("daily-note", t.pauseNote)
    );
    const max = this._state("maxPrice");
    if (max && Array.isArray(max.attributes.options)) {
      const lang = pwmLanguage(this._hass);
      const label = (option) =>
        Number.isFinite(Number(option))
          ? Number(option).toLocaleString(lang, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
          : t.always;
      panel.append(
        this._div("panel-title", t.priceTitle),
        choices("maxPrice", max.attributes.options, label, "grid prices")
      );
      const sale = Number(this._commandAttr("sale_price"));
      const saleKnown = this._commandAttr("sale_price") !== null && this._commandAttr("sale_price") !== undefined && Number.isFinite(sale);
      const limit = Number(max.state);
      if (saleKnown) {
        const ok = !this._commandAttr("sun_sold") && (!Number.isFinite(limit) || sale <= limit);
        panel.appendChild(this._div("daily-note", t.salePriceNow(this._kr(t, sale), ok)));
      } else if (Number.isFinite(limit)) {
        panel.appendChild(this._div("daily-note", t.salePriceMissing));
      }
    }
    return panel;
  }

  /**
   * The car at the charger (#206): its name, percent and km, and -- opened
   * -- the cars to change to by hand until it is unplugged. With no car
   * created, a clear way to create one (Claus 2026-12-18).
   */
  _carBox(t) {
    const select = this._state("car");
    if (!select) return null;
    const box = document.createElement("div");
    const admin = Boolean(this._hass.user && this._hass.user.is_admin);
    if (!(Number(this._carAttr("cars")) > 0)) {
      box.className = "car missing";
      box.append(this._div("panel-title", t.carMissing), this._div("", t.carMissingNote));
      if (admin) box.appendChild(this._button(t.carCreate, () => pwmOpenAddCar()));
      return box;
    }
    // No car plugged in: no car to show or change -- the choice goes back
    // to the charger's standard car when a car is unplugged anyway.
    if (this._noCar()) return null;
    box.className = "car";
    const name = (option) => (option === PWM_EV_GUEST ? t.carGuest : option);
    // What the car itself says, or what was entered for it.
    const figures = this._carFigures(t);
    // The car's km per kWh -- every km on the card is kWh times this (#206).
    const kmPerKwh = Number(this._carAttr("km_per_kwh"));
    const efficiency = Number.isFinite(kmPerKwh)
      ? [t.kmPerKwh(kmPerKwh.toLocaleString(pwmLanguage(this._hass)), Boolean(this._carAttr("km_per_kwh_from_car")))]
      : [];
    const line = document.createDocumentFragment();
    const label = this._div("name", [`🚗 ${name(select.state)}`, ...efficiency, ...figures].join(" · "));
    // The shortcut to where it is changed (number.py's "Km per kWh") --
    // not when the car reports it.
    if (!this._carAttr("km_per_kwh_from_car")) {
      pwmLinkText(this, label, efficiency[0], this._carEntityId("number", "km_per_kwh"), "text-link");
    }
    line.append(label, this._div("change", t.carChange));
    const open = this._panel === "car";
    box.appendChild(this._button(line, () => this._toggle("car"), open ? "open" : ""));
    // How old the car's own figures are: from before it was plugged in,
    // they don't say what is on it now.
    const updated = this._carAttr("data_updated");
    if (this._carAttr("data_assumed_empty")) {
      if (!this._carFull()) box.appendChild(this._div("daily-note", t.carAssumedEmpty));
    } else if (updated && figures.length) {
      const [read, estimated] = this._carAttr("data_stated")
        ? this._carAttr("data_carried") ? [() => t.carStatedCarried, () => t.carStatedCarried] : [t.carStated, t.carStatedEstimated]
        : [t.carData, t.carDataEstimated];
      const known = this._carAttr("data_estimated") ? estimated : read;
      const text = this._carAttr("data_known") || this._noCar() ? known : t.carDataOld;
      box.appendChild(this._div("daily-note", text(this._dayTime(updated))));
    } else if (this._carAttr("intelligent") && !figures.length) {
      box.appendChild(this._div("daily-note", t.carNoData));
    }
    if (!open) return box;
    const list = document.createElement("div");
    list.className = "list";
    // The guest car last.
    const options = [...(select.attributes.options || [])].sort((a, b) => (a === PWM_EV_GUEST) - (b === PWM_EV_GUEST));
    // A car is at one charger at a time: one plugged in to another
    // charger moves here, and that charger changes car (Claus 2026-12-20).
    const elsewhere = this._carAttr("elsewhere") || {};
    const chargerName = (id) => t.title(String(id).replace("charger", ""));
    for (const option of options) {
      const notes = [];
      if (option === (this._carAttr("standard_car") || PWM_EV_GUEST)) notes.push(t.carStandard);
      const at = option !== select.state ? elsewhere[option] : undefined;
      if (at) notes.push(t.carAt(chargerName(at.charger_id)));
      const label = notes.length ? `${name(option)} (${notes.join(", ")})` : name(option);
      const pick = () => {
        this._panel = null;
        this._callHa("select", "select_option", { entity_id: this._ids.car, option });
      };
      list.appendChild(this._button(label, () => {
        if (!at || !at.charging) return pick();
        // What the other charger gets: this charger's car, else a car at
        // no charger, else the guest car -- as PwMngt decides it.
        const free = options.find((o) => o !== PWM_EV_GUEST && o !== option && !elsewhere[o]);
        const other = select.state !== PWM_EV_GUEST && !elsewhere[select.state] ? select.state : free || PWM_EV_GUEST;
        const text = t.carMoveText(name(option), chargerName(at.charger_id), name(other));
        pwmConfirmDialog(t.carMoveTitle, text, t.carMoveBack, t.carMoveConfirm(name(option)), pick);
      }, option === select.state ? "active" : ""));
    }
    if (admin) list.appendChild(this._button(`+ ${t.carAdd}`, () => pwmOpenAddCar(), "add"));
    box.append(list, this._div("daily-note", t.carChangeNote));
    return box;
  }

  /** The car's percent and km, as far as they are known. */
  _carFigures(t) {
    const figures = [];
    if (this._carAttr("data_assumed_empty")) return figures;
    const battery = this._carAttr("battery");
    const range = this._carAttr("range_km");
    if (Number.isFinite(battery)) figures.push(`${battery} %`);
    if (Number.isFinite(range)) figures.push(t.km(range));
    return figures;
  }

  /** "14:05" today, else "17/12 14:05". */
  _dayTime(iso) {
    const date = new Date(iso);
    if (date.toDateString() === new Date().toDateString()) return this._time(iso);
    const day = date.toLocaleDateString(pwmLanguage(this._hass), { day: "numeric", month: "numeric" });
    return `${day} ${this._time(iso)}`;
  }

  /** Node-RED's "Bil efterfyldes i nat / IKKE i nat" -- only with a daily charge.
   * The daily charge is the car's, so it isn't shown with no car plugged in
   * (Claus 2026-12-19). */
  _dailyButton(t) {
    if (this._noCar()) return null;
    const daily = this._dailyLimit();
    const skip = this._state("skip");
    if (!daily || !skip) return null;
    const dailyId = this._carEntityId("select", "daily_charge_limit");
    // The nights it runs: a link to "Charge period" (Claus 2026-12-19).
    const periodId = this._carEntityId("select", "charge_period");
    const period = periodId && this._hass.states[periodId]
      ? t.dailyPeriods[this._hass.states[periodId].state]
      : undefined;
    // No daily charge: the word "none" opens the setting to choose one.
    if (daily === PWM_EV_DAILY_NONE) {
      const note = this._div("daily-note", t.dailyNone(t.noneLower));
      pwmLinkText(this, note, t.noneLower, dailyId, "text-link");
      return note;
    }
    const skipped = skip.state === "on";
    // A full car takes nothing tonight (the switch would promise a top-up)
    // -- a line with the limit and the same shortcut to it instead.
    const line = (text) => (target) => {
      const note = this._div("daily-note", text(target, skipped));
      // The limit comes last ("The car is full - daily charge: full").
      pwmLinkText(this, note, target, dailyId, "text-link", true);
      return note;
    };
    const target = daily === PWM_EV_DAILY_FULL ? t.fullLower : t.km(daily);
    if (this._carFull()) return line(t.dailyCarFull)(target);
    // "Charge period" leaves the coming night out: nothing to skip.
    if (this._commandAttr("daily_tonight") === false) {
      const note = line(t.dailyNotTonight)(target);
      pwmLinkText(this, note, t.dailyPeriods.weekdays, periodId, "text-link");
      return note;
    }
    // A switch for tonight, with the limit on its own line: "... (80 km) -
    // tap to change" read as if the km were what a tap changes (Claus
    // 2026-12-19). The km open "Daily charge limit" (like the battery
    // card's price, #143) -- the rest of the row is the switch.
    // "Charge tonight" turns it off for its night (Claus 2026-12-21): the
    // switch shows that, and comes back by itself when it is cancelled.
    const off = { order: t.dailyOrdered, done: t.dailyDone }[this._commandAttr("daily_off")];
    const isOff = Boolean(off) || skipped;
    const text = this._div("text", "");
    const sub = this._div("sub", period ? `${t.dailyTarget(target)} · ${period}` : t.dailyTarget(target));
    pwmLinkText(this, sub, target, dailyId, "text-link", true);
    if (period) pwmLinkText(this, sub, period, periodId, "text-link", true);
    text.append(this._div("", isOff ? t.dailyOff : t.dailyOn));
    if (off) text.appendChild(this._div("sub", off));
    // When the daily charge runs by the night plan (#198) -- unless the
    // status line already says it.
    const periods = isOff || this._tonightTimes(t) ? "" : this._comingPeriods(t);
    if (periods) text.appendChild(this._div("sub", t.chargesTonight(periods)));
    text.appendChild(sub);
    // Not disabled: the links in it must still work.
    const button = this._button(text,
      () => off || this._callHa("switch", skipped ? "turn_off" : "turn_on", { entity_id: this._ids.skip }),
      isOff ? `daily off${off ? " locked" : ""}` : "daily");
    if (off) button.setAttribute("aria-disabled", "true");
    button.setAttribute("role", "switch");
    button.setAttribute("aria-checked", String(!isOff));
    button.appendChild(this._div("switch", ""));
    return button;
  }

  /** The car's, the charger's and PwM EV's device pages, like "All settings" (#143). */
  _links(t) {
    const links = document.createElement("div");
    links.className = "links";
    const pages = [[this._carDevice(), t.carSettings], [this._config.charger, t.chargerSettings], ["ev", t.evSettings]];
    for (const [device, text] of pages) {
      const path = pwmDevicePath(this._hass, device);
      if (!path) continue;
      const link = document.createElement("a");
      link.href = path;
      link.innerHTML = `<ha-icon icon="mdi:cog"></ha-icon>`;
      link.appendChild(document.createTextNode(text));
      link.addEventListener("click", (event) => {
        event.preventDefault();
        pwmNavigate(path);
      });
      links.appendChild(link);
    }
    return links;
  }

  _call(service, data) {
    this._panel = null;
    this._callHa(PWM_DOMAIN, service, data);
  }

  _callHa(domain, service, data) {
    this._error = undefined;
    Promise.resolve(this._hass.callService(domain, service, data))
      .catch((err) => {
        this._error = (err && err.message) || String(err);
      })
      .finally(() => {
        this._signature = undefined;
        this._update();
      });
    this._signature = undefined;
    this._update();
  }
}
pwmDefine("pwm-ev-card", PwMEvCard);

/**
 * Makes the first `phrase` (the last with `last`) in el's text nodes a link
 * that runs `target` (a function) or opens that entity's more-info dialog
 * (where the setting is changed), sent from `host` --
 * nothing when the entity isn't found or the phrase isn't there. The click
 * stops there, so a link inside a button doesn't press the button.
 */
function pwmLinkText(host, el, phrase, target, className, last = false) {
  if (!target || !phrase) return;
  const nodes = Array.from(el.childNodes).filter(
    (child) => child.nodeType === Node.TEXT_NODE && child.textContent.includes(phrase)
  );
  const node = last ? nodes[nodes.length - 1] : nodes[0];
  if (!node) return;
  const text = node.textContent;
  const rest = node.splitText(last ? text.lastIndexOf(phrase) : text.indexOf(phrase));
  rest.splitText(phrase.length);
  const link = document.createElement("span");
  link.className = className;
  link.textContent = phrase;
  link.setAttribute("role", "link");
  link.tabIndex = 0;
  const open = (event) => {
    event.stopPropagation();
    if (typeof target === "function") return target();
    host.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId: target }, bubbles: true, composed: true }));
  };
  link.addEventListener("click", open);
  link.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      open(event);
    }
  });
  rest.replaceWith(link);
}

/** Card names are the user's own -- shown as text in the SVG, so escaped. */
function pwmEscape(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

/**
 * pwm-ev-card's editor: the card's own fields and the header numbers
 * (#180) -- the power flow editor's ha-form helpers, its own fields.
 */
class PwMEvCardEditor extends PwMPowerFlowCardEditor {
  setConfig(config) {
    const json = pwmFlowStableJson(config);
    if (json === this._lastJson) return; // our own change -- re-rendering would steal focus
    this._config = JSON.parse(JSON.stringify(config || {}));
    this._lastJson = json;
    this._render();
  }

  _chargerOptions() {
    const ids = pwmChargerIds(this._hass);
    return ids.length ? ids : ["charger1"];
  }

  _render() {
    if (!this._config || !this.isConnected) return;
    const c = this._config;
    const t = pwmEvTexts(this._hass);
    this.innerHTML = `
      <style>
        .pwm-flow-sect { margin-bottom: 18px; }
        .pwm-flow-sect h3 { margin: 0 0 8px; font-size: 1.05em; }
        .pwm-flow-dev { border: 1px solid var(--divider-color); border-radius: 10px; padding: 10px; margin-bottom: 10px; }
        .pwm-flow-dev-head { display:flex; align-items:center; gap:6px; margin-bottom:6px; font-weight:600; }
        .pwm-flow-dev-head span { flex:1; }
        .pwm-flow-btn { background:none; border:1px solid var(--divider-color); border-radius:6px;
                        color:var(--primary-text-color); cursor:pointer; padding:2px 8px; font-size:14px; }
        .pwm-flow-add { width:100%; padding:8px; background:var(--primary-color); color:var(--text-primary-color);
                        border:none; border-radius:8px; cursor:pointer; font-size:14px; }
        #chint { margin: 0 0 8px; font-size: .9em; color: var(--secondary-text-color); }
      </style>
      <div class="pwm-flow-sect"><h3></h3><div id="g"></div></div>
      <div class="pwm-flow-sect"><h3 id="ch"></h3><p id="chint"></p><div id="colors"></div></div>
      <div class="pwm-flow-sect" id="hs"></div>`;
    this.querySelector("h3").textContent = t.editor.general;
    this.querySelector("#ch").textContent = t.editor.colors;
    this.querySelector("#chint").textContent = t.editor.colorsHint;
    const colorKeys = Object.keys(PWM_EV_COLOR_OPTIONS);
    this._form(this.querySelector("#colors"),
      colorKeys.map((name) => ({ name, selector: { ui_color: {} } })),
      Object.fromEntries(colorKeys.map((key) => [key, c[key]])),
      t.editor,
      (v) => {
        colorKeys.forEach((key) => {
          if (v[key] === undefined || v[key] === "") delete c[key]; else c[key] = v[key];
        });
        // One colour for every state (before the four status colours)
        // would hide them -- dropped once a colour is picked here.
        delete c.status_color;
        this._fire();
      });
    const keys = ["charger", "title", "name", "header_size", "scale", "text_size"];
    const schema = [
      { name: "charger", selector: { select: { mode: "dropdown", options: this._chargerOptions() } } },
      { type: "grid", name: "", schema: [
        { name: "title", selector: { text: {} } },
        { name: "name", selector: { text: {} } },
        { name: "header_size", selector: { number: { min: 10, max: 40, mode: "box", unit_of_measurement: "px" } } },
        { name: "scale", selector: { number: { min: 50, max: 100, step: 1, mode: "slider" } } },
        { name: "text_size", selector: { number: { min: 50, max: 200, step: 5, mode: "slider" } } },
      ] },
    ];
    this._form(this.querySelector("#g"), schema,
      { charger: c.charger || "charger1", title: c.title, name: c.name, header_size: c.header_size,
        scale: c.scale || 100, text_size: c.text_size || 100 },
      t.editor,
      (v) => {
        keys.forEach((key) => {
          if (v[key] === undefined || v[key] === "") delete c[key]; else c[key] = v[key];
        });
        // Leave the defaults out of the YAML.
        if (Number(c.scale) >= 100) delete c.scale;
        if (Number(c.text_size) === 100) delete c.text_size;
        // The warning is gone from this card: an old setting is dropped.
        delete c.stale_minutes;
        this._fire();
      });
    pwmHeaderStatesEditor(this.querySelector("#hs"), this._hass, c.header_entities,
      (container, s, data, labels, onChange) => this._form(container, s, data, labels, onChange),
      (list) => {
        if (list.length) c.header_entities = list; else delete c.header_entities;
        this._fire();
      },
      () => this._render());
  }
}
pwmDefine("pwm-ev-card-editor", PwMEvCardEditor);

// Register with Home Assistant's card picker so all three card types show
// up there with a name/description, instead of only being addable by
// typing their `type:` manually in YAML.
window.customCards = window.customCards || [];
const PWM_CUSTOM_CARDS = [
  {
    type: "pwm-hub-card",
    name: "PwM Hub",
    description: "PwM hub device configuration fields.",
  },
  {
    type: "pwm-charger-card",
    name: "PwM Charger",
    description: "A PwM charger device's configuration fields (set 'charger' to e.g. charger1 or charger2).",
  },
  {
    type: "pwm-pv-card",
    name: "PwM PV",
    description: "PwM PV system device configuration fields.",
  },
  {
    type: "pwm-electricity-card",
    name: "PwM Electricity",
    description: "PwM hub electricity billing/tariff configuration fields.",
  },
  {
    type: "pwm-battery-card",
    name: "PwM Battery",
    description: "House battery control: tonight's charge plan and manual charge/stop/postpone.",
  },
  {
    type: "pwm-battery-ring-card",
    name: "PwM Battery ring",
    description: "Battery SoC as a ring: PV/grid share, min SoC, target, power and status.",
  },
  {
    type: "pwm-phase-load-card",
    name: "PwM Phase load",
    description: "The main fuse's three phase loads as a ring, with PwMngt's limit and free current.",
  },
  {
    type: "pwm-battery-plan-card",
    name: "PwM Battery plan",
    description: "The battery's min SoC rules hour by hour, today and tonight: SoC, min SoC, the plan, the target and what may be used.",
  },
  {
    type: "pwm-ev-card",
    name: "PwM EV charger",
    description: "One charger: power, phases and km, what PwMngt decides and why, and Charge now / Charge tonight / Defer solar.",
  },
  {
    type: "pwm-power-flow-card",
    name: "PwM Power flow",
    description: "The house in the middle with PV, grid, battery and other devices around it and animated power flow.",
    preview: true,
  }
];
// Skip the ones already listed -- this file may run twice (see pwmDefine()).
for (const card of PWM_CUSTOM_CARDS) {
  if (!window.customCards.some((existing) => existing.type === card.type)) {
    window.customCards.push(card);
  }
}

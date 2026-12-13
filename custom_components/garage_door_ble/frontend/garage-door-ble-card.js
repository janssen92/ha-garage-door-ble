// @ts-check
/**
 * Lovelace card `custom:garage-door-ble-card` and dashboard strategy `custom:garage-door-ble`.
 *
 * Served and loaded by the integration itself (see card.py), no resource to add by hand.
 * Everything that decides what is shown is a pure function, exported for the tests; the custom
 * elements at the end only wire those functions to Home Assistant.
 */

export const PLATFORM = "garage_door_ble";
export const CARD_TYPE = "garage-door-ble-card";
export const STRATEGY_TYPE = "garage-door-ble";
export const MAX_DOORS = 5;

/**
 * What an entity of the integration is for. `cover` and `light` by domain, the rest by translation key.
 * @typedef {"cover" | "light" | "position" | "moving" | "open_level" | "acknowledge_alarm"
 *   | "warning_after" | "alarm_after" | "repeat" | "ventilation_max" | "ventilation_hint"
 *   | "operating_hours" | "cycles" | "last_event"} Role
 */

/** @type {readonly Role[]} */
const KEYED_ROLES = [
  "position",
  "moving",
  "open_level",
  "acknowledge_alarm",
  "warning_after",
  "alarm_after",
  "repeat",
  "ventilation_max",
  "ventilation_hint",
  "operating_hours",
  "cycles",
  "last_event",
];

/** @type {readonly Role[]} */
const SETTINGS = ["warning_after", "alarm_after", "repeat", "ventilation_max", "ventilation_hint"];
/** @type {readonly Role[]} */
const OPERATING = ["operating_hours", "cycles", "last_event"];

/** @typedef {"closed" | "ventilating" | "open" | "warning" | "alarm"} Level */
/** @type {readonly Level[]} */
const LEVELS = ["closed", "ventilating", "open", "warning", "alarm"];

/** @typedef {"closed" | "open" | "ventilating" | "opening" | "closing" | "moving" | "unknown"} Symbol */

/**
 * The parts of Home Assistant's frontend objects that are used here.
 * @typedef {{ entity_id: string, device_id?: string | null, platform?: string, translation_key?: string | null }} RegistryEntity
 * @typedef {{ id: string, name?: string | null, name_by_user?: string | null }} RegistryDevice
 * @typedef {{ state: string, attributes: Record<string, unknown> }} EntityState
 * @typedef {{
 *   entities: Record<string, RegistryEntity>,
 *   devices: Record<string, RegistryDevice>,
 *   states: Record<string, EntityState>,
 *   language?: string,
 *   callService: (domain: string, service: string, data: Record<string, unknown>) => Promise<unknown>,
 * }} Hass
 */

/** @typedef {{ deviceId: string, name: string, entities: Partial<Record<Role, string>> }} Door */

/**
 * @typedef {{
 *   name: string,
 *   symbol: Symbol,
 *   position: number | null,
 *   light: "on" | "off" | null,
 *   level: Level | null,
 *   acknowledge: string | null,
 *   paired: boolean,
 *   moreInfo: string | null,
 * }} DoorView
 */

/**
 * @param {RegistryEntity} entity
 * @returns {Role | undefined}
 */
function roleOf(entity) {
  const domain = entity.entity_id.split(".", 1)[0];
  if (domain === "cover") return "cover";
  if (domain === "light") return "light";
  const key = entity.translation_key;
  return KEYED_ROLES.find((role) => role === key);
}

/**
 * The integration's doors (one per device), sorted by name.
 * @param {Record<string, RegistryEntity>} entities
 * @param {Record<string, RegistryDevice>} devices
 * @returns {Door[]}
 */
export function findDoors(entities, devices) {
  /** @type {Map<string, Door>} */
  const doors = new Map();
  for (const entity of Object.values(entities)) {
    const deviceId = entity.device_id;
    const role = roleOf(entity);
    if (entity.platform !== PLATFORM || !deviceId || !role) continue;
    let door = doors.get(deviceId);
    if (!door) {
      const device = devices[deviceId];
      door = { deviceId, name: device?.name_by_user || device?.name || deviceId, entities: {} };
      doors.set(deviceId, door);
    }
    door.entities[role] ??= entity.entity_id;
  }
  return [...doors.values()].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
}

/**
 * The doors a card shows: the given devices in their order, else the first ones; at most MAX_DOORS.
 * @param {Door[]} doors
 * @param {readonly string[] | undefined} deviceIds
 * @returns {Door[]}
 */
export function selectDoors(doors, deviceIds) {
  const chosen = deviceIds
    ? deviceIds.flatMap((id) => doors.filter((door) => door.deviceId === id))
    : doors;
  return chosen.slice(0, MAX_DOORS);
}

/**
 * @param {unknown} value
 * @returns {number | null}
 */
function number(value) {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string" || value.trim() === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * What the card shows for one door.
 * @param {Door} door
 * @param {Record<string, EntityState>} states
 * @returns {DoorView}
 */
export function doorView(door, states) {
  /** @param {Role} role */
  const state = (role) => {
    const id = door.entities[role];
    return id === undefined ? undefined : states[id];
  };
  const cover = state("cover");
  const position = number(cover?.attributes["current_position"]) ?? number(state("position")?.state);
  const levelState = state("open_level")?.state;
  const level = LEVELS.find((candidate) => candidate === levelState) ?? null;

  /** @type {Symbol} */
  let symbol;
  if (cover?.state === "opening" || cover?.state === "closing") symbol = cover.state;
  else if (state("moving")?.state === "on") symbol = "moving";
  else if (level === "ventilating") symbol = "ventilating";
  else if (position === 0 || cover?.state === "closed") symbol = "closed";
  else if (position !== null || cover?.state === "open") symbol = "open";
  else symbol = "unknown";

  const lightState = state("light")?.state;
  const acknowledge = door.entities.acknowledge_alarm;
  const canAcknowledge =
    (level === "warning" || level === "alarm") &&
    acknowledge !== undefined &&
    state("acknowledge_alarm")?.state !== "unavailable";

  return {
    name: door.name,
    symbol,
    position,
    light: lightState === "on" || lightState === "off" ? lightState : null,
    level,
    acknowledge: canAcknowledge ? acknowledge : null,
    paired: door.entities.cover !== undefined,
    moreInfo: door.entities.cover ?? door.entities.position ?? null,
  };
}

const TEXTS = {
  en: {
    title: "Garage doors",
    noDoors: "No garage doors of the integration Garage Door BLE found.",
    acknowledge: "Acknowledge",
    sensorsOnly: "Sensors only – pair",
    light: "Light",
    settings: "Open-door alarm",
    operating: "Operating data",
    symbol: {
      closed: "Closed",
      open: "Open",
      ventilating: "Ventilating",
      opening: "Opening",
      closing: "Closing",
      moving: "Moving",
      unknown: "Unknown",
    },
    level: { closed: "OK", ventilating: "Ventilating", open: "Open", warning: "Warning", alarm: "Alarm" },
  },
  de: {
    title: "Garagentore",
    noDoors: "Keine Tore der Integration Garage Door BLE gefunden.",
    acknowledge: "Quittieren",
    sensorsOnly: "Nur Sensoren – koppeln",
    light: "Licht",
    settings: "Tor-offen-Alarm",
    operating: "Betriebsdaten",
    symbol: {
      closed: "Zu",
      open: "Offen",
      ventilating: "Lüften",
      opening: "Öffnet",
      closing: "Schließt",
      moving: "Fährt",
      unknown: "Unbekannt",
    },
    level: { closed: "OK", ventilating: "Lüften", open: "Offen", warning: "Warnung", alarm: "Alarm" },
  },
};

/** @typedef {typeof TEXTS.en} Texts */

/**
 * @param {string | undefined} language
 * @returns {Texts}
 */
export function texts(language) {
  return language?.split("-", 1)[0] === "de" ? TEXTS.de : TEXTS.en;
}

/** @type {Record<Symbol, string>} */
const ICONS = {
  closed: "mdi:garage",
  open: "mdi:garage-open",
  ventilating: "mdi:garage-open-variant",
  opening: "mdi:arrow-up-bold-box",
  closing: "mdi:arrow-down-bold-box",
  moving: "mdi:swap-vertical-bold",
  unknown: "mdi:garage-alert",
};

/** @type {Record<Level, string>} */
const LEVEL_COLORS = {
  closed: "var(--success-color, #43a047)",
  ventilating: "var(--info-color, #039be5)",
  open: "var(--primary-color, #03a9f4)",
  warning: "var(--warning-color, #ffa600)",
  alarm: "var(--error-color, #db4437)",
};

export const INTEGRATION_PAGE = `/config/integrations/integration/${PLATFORM}`;

/**
 * @param {string} text
 * @returns {string}
 */
export function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (char) => `&#${char.charCodeAt(0)};`);
}

/**
 * @param {DoorView} view
 * @param {Texts} t
 * @returns {string}
 */
function renderDoor(view, t) {
  const color = view.level ? LEVEL_COLORS[view.level] : "var(--disabled-text-color, #999)";
  const state = t.symbol[view.symbol] + (view.position !== null ? ` · ${Math.round(view.position)} %` : "");
  const parts = [
    `<div class="door" data-level="${view.level ?? "unknown"}">`,
    `<button class="main" data-more-info="${escapeHtml(view.moreInfo ?? "")}" ${view.moreInfo ? "" : "disabled"}>`,
    `<ha-icon icon="${ICONS[view.symbol]}" style="color: ${color}"></ha-icon>`,
    `<span class="name">${escapeHtml(view.name)}</span>`,
    `<span class="state">${escapeHtml(state)}</span>`,
    `</button>`,
  ];
  if (view.level) parts.push(`<span class="level" style="background: ${color}">${t.level[view.level]}</span>`);
  if (view.light) {
    const icon = view.light === "on" ? "mdi:lightbulb-on" : "mdi:lightbulb-outline";
    parts.push(`<span class="light" title="${t.light}"><ha-icon icon="${icon}"></ha-icon></span>`);
  }
  if (view.acknowledge) {
    parts.push(`<button class="ack" data-acknowledge="${escapeHtml(view.acknowledge)}">${t.acknowledge}</button>`);
  }
  if (!view.paired) parts.push(`<a class="pair" href="${INTEGRATION_PAGE}">${t.sensorsOnly}</a>`);
  parts.push(`</div>`);
  return parts.join("");
}

const STYLE = `
  ha-card { padding: 12px; }
  .doors { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 8px; }
  .door { display: flex; flex-direction: column; align-items: center; gap: 6px; text-align: center; }
  .main { display: flex; flex-direction: column; align-items: center; gap: 2px; background: none; border: none;
    color: var(--primary-text-color); font: inherit; cursor: pointer; padding: 4px; }
  .main[disabled] { cursor: default; }
  .main ha-icon { --mdc-icon-size: 48px; }
  .name { font-weight: 500; }
  .state { color: var(--secondary-text-color); font-size: 0.9em; }
  .level { color: #fff; border-radius: 10px; padding: 1px 8px; font-size: 0.8em; }
  .light ha-icon { --mdc-icon-size: 20px; color: var(--secondary-text-color); }
  .ack { border: 1px solid var(--primary-color); color: var(--primary-color); background: none;
    border-radius: 6px; padding: 4px 10px; font: inherit; cursor: pointer; }
  .pair { font-size: 0.8em; color: var(--primary-color); }
  .empty { color: var(--secondary-text-color); }
`;

/**
 * The card's whole content.
 * @param {DoorView[]} views
 * @param {Texts} t
 * @returns {string}
 */
export function renderCard(views, t) {
  const body = views.length
    ? `<div class="doors">${views.map((view) => renderDoor(view, t)).join("")}</div>`
    : `<div class="empty">${t.noDoors}</div>`;
  return `<style>${STYLE}</style><ha-card>${body}</ha-card>`;
}

/**
 * @typedef {{ type: string, devices?: string[] }} CardConfig
 */

/**
 * @param {unknown} config
 * @returns {CardConfig}
 */
export function checkConfig(config) {
  if (typeof config !== "object" || config === null) throw new Error("Invalid configuration");
  const { type, devices } = /** @type {Record<string, unknown>} */ (config);
  if (typeof type !== "string") throw new Error("Invalid configuration: type");
  if (devices === undefined) return { type };
  if (!Array.isArray(devices) || !devices.every((id) => typeof id === "string")) {
    throw new Error("devices: a list of device IDs");
  }
  if (devices.length > MAX_DOORS) throw new Error(`devices: at most ${MAX_DOORS}, use a second card for more`);
  return { type, devices };
}

/**
 * A row name without the door's name in front, as the card's title already says which door it is.
 * @param {string | undefined} name
 * @param {string} doorName
 * @returns {string | undefined}
 */
export function shortName(name, doorName) {
  const prefix = `${doorName} `;
  return name?.startsWith(prefix) && name.length > prefix.length ? name.slice(prefix.length) : name;
}

/**
 * The card's visual editor: Home Assistant builds it from this form.
 * @returns {{ schema: Record<string, unknown>[] }}
 */
export function configForm() {
  return { schema: [{ name: "devices", selector: { device: { multiple: true, filter: { integration: PLATFORM } } } }] };
}

/**
 * The dashboard the strategy builds: the card(s) on top, then the alarm settings and operating data per door.
 * @param {Door[]} doors
 * @param {Texts} t
 * @param {Record<string, EntityState>} [states] for row names without the door's name
 * @returns {{ title: string, views: Record<string, unknown>[] }}
 */
export function dashboardConfig(doors, t, states = {}) {
  /** @type {Record<string, unknown>[]} */
  const cards = [];
  if (!doors.length) cards.push({ type: "markdown", content: t.noDoors });
  for (let start = 0; start < doors.length; start += MAX_DOORS) {
    const devices = doors.slice(start, start + MAX_DOORS).map((door) => door.deviceId);
    cards.push({ type: `custom:${CARD_TYPE}`, devices });
  }
  for (const [roles, title] of /** @type {const} */ ([
    [SETTINGS, t.settings],
    [OPERATING, t.operating],
  ])) {
    for (const door of doors) {
      /** @type {(string | { entity: string, name: string })[]} */
      const entities = [];
      for (const role of roles) {
        const entityId = door.entities[role];
        if (!entityId) continue;
        const name = states[entityId]?.attributes["friendly_name"];
        const short = typeof name === "string" ? shortName(name, door.name) : undefined;
        entities.push(short === undefined || short === name ? entityId : { entity: entityId, name: short });
      }
      if (entities.length) cards.push({ type: "entities", title: `${door.name}: ${title}`, entities });
    }
  }
  return { title: t.title, views: [{ title: t.title, path: "garage", icon: "mdi:garage", cards }] };
}

// The custom elements: thin glue, checked in Home Assistant itself.
/* node:coverage disable */
function defineElements() {
  class GarageDoorBleCard extends HTMLElement {
    constructor() {
      super();
      /** @type {CardConfig} */
      this._config = { type: CARD_TYPE };
      /** @type {Hass | undefined} */
      this._hass = undefined;
      this._html = "";
      const root = this.attachShadow({ mode: "open" });
      root.addEventListener("click", (event) => this._click(event));
    }

    /** @param {unknown} config */
    setConfig(config) {
      this._config = checkConfig(config);
      this._render();
    }

    /** @param {Hass} hass */
    set hass(hass) {
      this._hass = hass;
      this._render();
    }

    getCardSize() {
      return 3;
    }

    static getConfigForm() {
      return configForm();
    }

    static getStubConfig() {
      return {};
    }

    _render() {
      const hass = this._hass;
      if (!hass || !this.shadowRoot) return;
      const doors = selectDoors(findDoors(hass.entities, hass.devices), this._config.devices);
      const html = renderCard(
        doors.map((door) => doorView(door, hass.states)),
        texts(hass.language),
      );
      if (html !== this._html) {
        this._html = html;
        this.shadowRoot.innerHTML = html;
      }
    }

    /** @param {Event} event */
    _click(event) {
      const target = event.target instanceof Element ? event.target.closest("button") : null;
      if (!target || !this._hass) return;
      const acknowledge = target.dataset["acknowledge"];
      if (acknowledge) {
        void this._hass.callService("button", "press", { entity_id: acknowledge });
        return;
      }
      const entityId = target.dataset["moreInfo"];
      if (entityId) {
        this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
      }
    }
  }

  class GarageDoorBleStrategy extends HTMLElement {
    /**
     * @param {unknown} _config
     * @param {Hass} hass
     */
    static async generate(_config, hass) {
      return dashboardConfig(findDoors(hass.entities, hass.devices), texts(hass.language), hass.states);
    }
  }

  if (!customElements.get(CARD_TYPE)) customElements.define(CARD_TYPE, GarageDoorBleCard);
  const strategy = `ll-strategy-dashboard-${STRATEGY_TYPE}`;
  if (!customElements.get(strategy)) customElements.define(strategy, GarageDoorBleStrategy);

  const cards = /** @type {{ customCards?: Record<string, unknown>[] }} */ (window);
  cards.customCards ??= [];
  if (!cards.customCards.some((card) => card["type"] === CARD_TYPE)) {
    cards.customCards.push({
      type: CARD_TYPE,
      name: "Garage Door BLE",
      description: "Up to 5 garage doors: state, position, light and open-door alarm.",
      documentationURL: "https://github.com/janssen92/ha-garage-door-ble",
    });
  }
}

if (typeof customElements !== "undefined") defineElements();
/* node:coverage enable */

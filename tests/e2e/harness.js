// @ts-check
// Puts the card on a page with a fake Home Assistant, for the browser tests.
import "../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js";
import { AUTOMATION_ID } from "../../custom_components/garage_door_ble/frontend/garage-door-notify.js";

/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").Hass} Hass */
/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").EntityState} EntityState */

/** @typedef {Pick<Hass, "entities" | "devices" | "states" | "language">} Home */

/**
 * Registry and states of n doors, all closed and paired except the `unpaired` ones (sensors only, no cover);
 * `states` overrides single states.
 * @param {number} n
 * @param {Record<string, EntityState>} states
 * @param {number[]} [unpaired]
 * @returns {Home}
 */
export function fakeHome(n, states, unpaired = []) {
  /** @type {Hass["entities"]} */
  const entities = {};
  /** @type {Hass["devices"]} */
  const devices = {};
  /** @type {Record<string, EntityState>} */
  const all = { "sun.sun": { state: "above_horizon", attributes: {} } };
  for (let i = 1; i <= n; i++) {
    const device = `d${i}`;
    devices[device] = { id: device, name: `Tor ${i}`, config_entries: [`entry_${i}`], primary_config_entry: `entry_${i}` };
    /** @param {string} id @param {string | null} key @param {string} state @param {Record<string, unknown>} [attributes] */
    const add = (id, key, state, attributes = {}) => {
      entities[id] = { entity_id: id, device_id: device, platform: "garage_door_ble", translation_key: key };
      all[id] = { state, attributes };
    };
    if (!unpaired.includes(i)) add(`cover.tor_${i}`, null, "closed", { current_position: 0 });
    add(`light.tor_${i}`, "light", "off");
    add(`sensor.tor_${i}_stufe`, "open_level", "closed", { since: null, acknowledged: false });
    add(`button.tor_${i}_lueften`, "ventilation", "unknown");
    add(`button.tor_${i}_quittieren`, "acknowledge_alarm", "unknown");
    add(`event.tor_${i}_meldung`, "open_alarm", "unknown");
    add(`sensor.tor_${i}_bluetooth`, "bluetooth_path", "heard", { adapters: ["garage-proxy"], heard_by: ["garage-proxy"] });
  }
  return { entities, devices, states: { ...all, ...states }, language: "de" };
}

const win = window;
win.calls = [];
win.events = [];
win.api = [];
win.answers = [];
win.starts = [];
win.app = [];
win.ws = [];

const PAIR = "component.garage_door_ble.config";
/** The integration's texts as `frontend/get_translations` sends them (an excerpt). */
const RESOURCES = {
  [`${PAIR}.step.pair.title`]: "Pair {name}",
  [`${PAIR}.step.pair.description`]: "Put the drive in **pairing mode**: menu `19`, not `04`.{error}",
  [`${PAIR}.error.qr_wrong_drive`]: "This QR code belongs to another drive.",
  [`${PAIR}.abort.paired`]: "Paired.",
};

/** @type {(HTMLElement & { setConfig(config: unknown): void, hass: Hass }) | undefined} */
let card;
/** @type {Home} */
let home;
/** @type {MountOptions} */
let options = {};

/**
 * A fake Home Assistant: services and API calls are recorded; the pairing flow starts with `window.starts`,
 * else a form, and answers with `window.answers`, else it pairs; `{ fail: message }` there rejects.
 * With `app`, the companion app's messages are recorded in `window.app`.
 * @param {Home} value
 * @returns {Hass}
 */
const hass = (value) => ({
  ...value,
  user: { is_admin: options.admin ?? true },
  callService: async (domain, service, data) => {
    win.calls.push({ domain, service, data });
  },
  callApi: async (method, path, data) => {
    win.api.push({ method, path, data: data ?? null });
    if (path === `config/automation/config/${AUTOMATION_ID}`) {
      if (method === "POST") {
        if (options.holdSave) await new Promise((resolve) => (win.releaseSave = () => resolve(null)));
        options = { ...options, automation: data ?? {} };
        return { result: "ok" };
      }
      // As Home Assistant's callApi rejects: 404 while there is none yet.
      if (options.automation === "unreadable") throw { error: "Response error: 500", status_code: 500, body: null };
      if (!options.automation) throw { error: "Response error: 404", status_code: 404, body: { message: "Resource not found" } };
      return options.automation;
    }
    if (method === "DELETE") return null;
    const answer =
      path === "config/config_entries/flow"
        ? (win.starts.shift() ?? { type: "form", step_id: "pair", flow_id: "f1", errors: null })
        : (win.answers.shift() ?? { type: "abort", reason: "paired" });
    if (typeof answer === "object" && answer !== null && "fail" in answer) throw new Error(String(answer.fail));
    return answer;
  },
  callWS: async (message) => {
    win.ws.push(message);
    if (options.failing?.includes(String(message["type"]))) throw { code: "unknown_error", message: "kaputt" };
    if (options.hanging?.includes(String(message["type"]))) return new Promise(() => {});
    switch (message["type"]) {
      case "garage_door_ble/blueprint":
        if (message["install"]) options = { ...options, blueprint: options.installs ?? "current" };
        return { status: options.blueprint ?? "current", path: "garage_door_ble/tor_offen.yaml" };
      case "config_entries/get":
        return options.chats ? [{ entry_id: "bot", domain: "telegram_bot" }] : [];
      case "config_entries/subentries/list":
        return Object.entries(options.chats ?? {}).map(([unique_id, title]) => ({
          subentry_id: `s${unique_id}`,
          subentry_type: "allowed_chat_ids",
          title,
          unique_id,
        }));
      case "lovelace/dashboards/list":
        return (options.dashboards ?? []).map((url_path) => ({ url_path, mode: "storage" }));
      case "lovelace/dashboards/create":
        return { id: "d1", url_path: message["url_path"], mode: "storage" };
      case "lovelace/config":
        return message["url_path"] === "garage-doors" ? { strategy: { type: "custom:garage-door-ble" } } : { views: [] };
      default:
        return { resources: RESOURCES };
    }
  },
  ...(options.app
    ? { auth: { external: { config: { hasBarCodeScanner: 1 }, fireMessage: (message) => void win.app.push(message) } } }
    : {}),
});

/**
 * @param {number} n doors
 * @param {Record<string, unknown>} [config]
 * @param {Record<string, EntityState>} [states]
 * @param {MountOptions} [mountOptions]
 */
function mount(n, config = {}, states = {}, mountOptions = {}) {
  options = mountOptions;
  card = /** @type {NonNullable<typeof card>} */ (document.createElement("garage-door-ble-card"));
  card.addEventListener("hass-more-info", (event) => {
    win.events.push(/** @type {CustomEvent<{ entityId: string }>} */ (event).detail.entityId);
  });
  card.setConfig({ type: "custom:garage-door-ble-card", ...config });
  home = fakeHome(n, states, options.unpaired);
  card.hass = hass(home);
  document.getElementById("slot")?.replaceChildren(card);
}

/**
 * The notification card alone.
 * @param {number} n doors
 * @param {Record<string, EntityState>} [states]
 * @param {MountOptions} [mountOptions]
 */
function mountNotify(n, states = {}, mountOptions = {}) {
  options = mountOptions;
  card = /** @type {NonNullable<typeof card>} */ (document.createElement("garage-door-ble-notify-card"));
  card.setConfig({ type: "custom:garage-door-ble-notify-card" });
  home = fakeHome(n, states, options.unpaired);
  card.hass = hass(home);
  document.getElementById("slot")?.replaceChildren(card);
}

/** @param {Record<string, EntityState>} states changed states, as Home Assistant sends them */
function update(states) {
  if (!card) throw new Error("mount first");
  home = { ...home, states: { ...home.states, ...states } };
  card.hass = hass(home);
}

win.mount = mount;
win.mountNotify = mountNotify;
win.fakeHass = () => hass(home);
win.update = update;
win.releaseSave = () => {};
win.saveElsewhere = (automation) => {
  options = { ...options, automation };
};

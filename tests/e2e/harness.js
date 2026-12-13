// @ts-check
// Puts the card on a page with a fake Home Assistant, for the browser tests.
import "../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js";

/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").Hass} Hass */
/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").EntityState} EntityState */

/**
 * Registry and states of n doors, all closed and paired; `states` overrides single states.
 * @param {number} n
 * @param {Record<string, EntityState>} states
 * @returns {Omit<Hass, "callService">}
 */
export function fakeHome(n, states) {
  /** @type {Hass["entities"]} */
  const entities = {};
  /** @type {Hass["devices"]} */
  const devices = {};
  /** @type {Record<string, EntityState>} */
  const all = { "sun.sun": { state: "above_horizon", attributes: {} } };
  for (let i = 1; i <= n; i++) {
    const device = `d${i}`;
    devices[device] = { id: device, name: `Tor ${i}` };
    /** @param {string} id @param {string | null} key @param {string} state @param {Record<string, unknown>} [attributes] */
    const add = (id, key, state, attributes = {}) => {
      entities[id] = { entity_id: id, device_id: device, platform: "garage_door_ble", translation_key: key };
      all[id] = { state, attributes };
    };
    add(`cover.tor_${i}`, null, "closed", { current_position: 0 });
    add(`light.tor_${i}`, "light", "off");
    add(`sensor.tor_${i}_stufe`, "open_level", "closed", { since: null, acknowledged: false });
    add(`button.tor_${i}_lueften`, "ventilation", "unknown");
    add(`button.tor_${i}_quittieren`, "acknowledge_alarm", "unknown");
  }
  return { entities, devices, states: { ...all, ...states }, language: "de" };
}

const win = window;
win.calls = [];
win.events = [];

/** @type {(HTMLElement & { setConfig(config: unknown): void, hass: Hass }) | undefined} */
let card;
/** @type {Omit<Hass, "callService">} */
let home;

/** @param {Omit<Hass, "callService">} value @returns {Hass} */
const hass = (value) => ({
  ...value,
  callService: async (domain, service, data) => {
    win.calls.push({ domain, service, data });
  },
});

/**
 * @param {number} n doors
 * @param {Record<string, unknown>} [config]
 * @param {Record<string, EntityState>} [states]
 */
function mount(n, config = {}, states = {}) {
  card = /** @type {NonNullable<typeof card>} */ (document.createElement("garage-door-ble-card"));
  card.addEventListener("hass-more-info", (event) => {
    win.events.push(/** @type {CustomEvent<{ entityId: string }>} */ (event).detail.entityId);
  });
  card.setConfig({ type: "custom:garage-door-ble-card", ...config });
  home = fakeHome(n, states);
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
win.update = update;

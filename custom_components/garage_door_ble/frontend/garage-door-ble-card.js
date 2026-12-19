// @ts-check
/**
 * Lovelace card `custom:garage-door-ble-card` and dashboard strategy `custom:garage-door-ble`.
 *
 * Served and loaded by the integration itself (see card.py), no resource to add by hand.
 * Everything that decides what is shown or called is a pure function, exported for the tests; the custom
 * elements at the end only wire those functions to Home Assistant. The drawing is in garage-door-art.js.
 */

import {
  CONTENTS,
  DOOR_STYLES,
  GAP,
  LIFT,
  WALLS,
  WALL_COLORS,
  chunks,
  facade,
  rowWidth,
} from "./garage-door-art.js";
import { openPairing } from "./garage-door-pairing.js";
import { NOTIFY_CARD_TYPE, defineNotify } from "./garage-door-notify.js";
import {
  PLATFORM,
  STRATEGY_TYPE,
  escapeHtml,
  findDoors,
  texts,
} from "./garage-door-common.js";

export { PLATFORM, STRATEGY_TYPE, escapeHtml, findDoors, texts };
/** @typedef {import("./garage-door-common.js").Role} Role */
/** @typedef {import("./garage-door-common.js").RegistryEntity} RegistryEntity */
/** @typedef {import("./garage-door-common.js").RegistryDevice} RegistryDevice */
/** @typedef {import("./garage-door-common.js").Door} Door */
/** @typedef {import("./garage-door-common.js").Texts} Texts */

export const CARD_TYPE = "garage-door-ble-card";
export const MAX_DOORS = 6;
const STRATEGY_EDITOR = "garage-door-ble-strategy-editor";
/** Below this width (px) the card puts at most 3 doors in a row and stacks its head. */
export const NARROW = 520;

/** @type {readonly Role[]} */
const SETTINGS = ["warning_after", "alarm_after", "repeat", "ventilation_max", "ventilation_hint"];
/** @type {readonly Role[]} */
const OPERATING = ["operating_hours", "cycles", "last_event"];
/** What the logbook under the card shows. */
/** @type {readonly Role[]} */
const LOGGED = ["cover", "open_level", "light"];

/** @typedef {"closed" | "ventilating" | "open" | "warning" | "alarm"} Level */
/** @type {readonly Level[]} */
const LEVELS = ["closed", "ventilating", "open", "warning", "alarm"];
/** The ventilation position of the drive in percent (VENTILATION_POSITION in const.py). */
const VENTILATION = 11;

/**
 * The parts of Home Assistant's frontend objects that are used here.
 * @typedef {{ state: string, attributes: Record<string, unknown> }} EntityState
 * @typedef {{
 *   entities: Record<string, RegistryEntity>,
 *   devices: Record<string, RegistryDevice>,
 *   states: Record<string, EntityState>,
 *   language?: string,
 *   callService: (domain: string, service: string, data: Record<string, unknown>) => Promise<unknown>,
 *   user?: { is_admin?: boolean },
 * } & Omit<import("./garage-door-pairing.js").PairingHass, "language">} Hass
 */

/**
 * One door as the card sees it.
 * @typedef {{
 *   name: string,
 *   paired: boolean,
 *   reachable: boolean,
 *   position: number | null,
 *   moving: boolean,
 *   direction: "up" | "down" | null,
 *   light: "on" | "off" | null,
 *   level: Level | null,
 *   since: number | null,
 *   acknowledged: boolean,
 *   cover: string | null,
 *   lightEntity: string | null,
 *   ventilation: string | null,
 *   acknowledge: string | null,
 *   moreInfo: string | null,
 *   pairEntry: string | null,
 *   heard: boolean,
 *   bluetooth: BluetoothView | null,
 * }} DoorView
 */

/** @typedef {"no_adapter" | "not_heard" | "heard"} Reach */
/** @type {readonly Reach[]} */
const REACHES = ["no_adapter", "not_heard", "heard"];

/**
 * Which Bluetooth adapters and proxies can connect, and which of them hear the door (the bluetooth_path sensor).
 * @typedef {{ reach: Reach, adapters: string[], heardBy: string[] }} BluetoothView
 */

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
 * @param {unknown} value
 * @returns {number | null} milliseconds since the epoch
 */
function time(value) {
  if (typeof value !== "string") return null;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? null : parsed;
}

/**
 * @param {unknown} value
 * @returns {string[]}
 */
function names(value) {
  return Array.isArray(value) ? value.filter((name) => typeof name === "string") : [];
}

/**
 * @param {EntityState | undefined} path
 * @returns {BluetoothView | null}
 */
function bluetoothView(path) {
  const reach = REACHES.find((candidate) => candidate === path?.state);
  if (!path || !reach) return null;
  return { reach, adapters: names(path.attributes["adapters"]), heardBy: names(path.attributes["heard_by"]) };
}

/**
 * What the card knows about one door.
 * @param {Door} door
 * @param {Record<string, EntityState>} states
 * @param {boolean} [admin] whether the user may pair: a door without a cover has no key yet (sensors only)
 * @returns {DoorView}
 */
export function doorView(door, states, admin = false) {
  /** @param {Role} role */
  const state = (role) => {
    const id = door.entities[role];
    return id === undefined ? undefined : states[id];
  };
  const cover = state("cover");
  const paired = cover !== undefined;
  const reachable = paired && cover.state !== "unavailable";
  const position =
    number(cover?.attributes["current_position"]) ??
    number(state("position")?.state) ??
    (cover?.state === "closed" ? 0 : null);
  const openLevel = state("open_level");
  const level = LEVELS.find((candidate) => candidate === openLevel?.state) ?? null;
  const direction = cover?.state === "opening" ? "up" : cover?.state === "closing" ? "down" : null;
  const lightState = state("light")?.state;
  const acknowledge = state("acknowledge_alarm");
  /** @param {Role} role */
  const usable = (role) => (reachable && state(role) && state(role)?.state !== "unavailable" ? door.entities[role] ?? null : null);

  return {
    name: door.name,
    paired,
    reachable,
    position,
    moving: direction !== null || state("moving")?.state === "on",
    direction,
    light: lightState === "on" || lightState === "off" ? lightState : null,
    level,
    since: time(openLevel?.attributes["since"]),
    acknowledged: openLevel?.attributes["acknowledged"] === true,
    cover: reachable ? door.entities.cover ?? null : null,
    lightEntity: usable("light"),
    ventilation: usable("ventilation"),
    acknowledge:
      acknowledge && acknowledge.state !== "unavailable" ? door.entities.acknowledge_alarm ?? null : null,
    moreInfo: door.entities.cover ?? door.entities.position ?? null,
    pairEntry: admin && door.entities.cover === undefined ? door.entryId : null,
    heard: reachable || (state("position") !== undefined && state("position")?.state !== "unavailable"),
    bluetooth: bluetoothView(state("bluetooth_path")),
  };
}

/**
 * Home Assistant names a proxy after its device and address; the address says nothing to the user.
 * @param {string} name
 * @returns {string}
 */
function adapterName(name) {
  return name.replace(/\((?:[0-9A-F]{2}:){5}[0-9A-F]{2}\)$/i, "").trimEnd();
}

/**
 * While no door is heard: whether the Bluetooth adapter or proxy is the cause.
 * @param {DoorView[]} views
 * @param {Texts} t
 * @returns {string | null}
 */
export function bluetoothNote(views, t) {
  if (views.some((view) => view.heard)) return null;
  const paths = views.flatMap((view) => (view.bluetooth === null ? [] : [view.bluetooth]));
  const first = paths[0];
  if (!first) return null;
  // The adapters are those of Home Assistant, the same for every door.
  if (first.reach === "no_adapter") return t.bluetoothNone;
  /** @param {string[]} adapters */
  const list = (adapters) => [...new Set(adapters.map(adapterName))].sort((a, b) => a.localeCompare(b)).join(", ");
  const hearing = paths.filter((path) => path.reach === "heard");
  if (hearing.length === 0) return t.bluetoothNotHeard(list(first.adapters));
  const heardBy = list(hearing.flatMap((path) => path.heardBy));
  return hearing.length === paths.length ? t.bluetoothHeard(heardBy) : t.bluetoothSomeHeard(heardBy);
}

/**
 * What changes with the state of a door, for the drawing and its tile.
 * @typedef {{
 *   cls: "moving" | "alarm" | "warning" | "ventilating" | "open" | "closed" | "unknown",
 *   direction: "up" | "down" | "",
 *   lift: number,
 *   big: string,
 *   small: [string, string],
 *   light: boolean,
 *   canLight: boolean,
 *   canOpen: boolean,
 *   canVentilate: boolean,
 *   canClose: boolean,
 *   canStop: boolean,
 *   canAcknowledge: boolean,
 *   canPair: boolean,
 * }} DoorState
 */

/**
 * @param {DoorView} view
 * @param {Texts} t
 * @param {number} now milliseconds since the epoch
 * @returns {DoorState}
 */
export function doorState(view, t, now) {
  const p = view.position === null ? null : Math.round(view.position);
  const raised = view.level === "warning" || view.level === "alarm";
  const alerting = raised && !view.acknowledged;
  const ventilating = view.level === "ventilating";

  /** @type {DoorState["cls"]} */
  let cls;
  if (view.moving) cls = "moving";
  else if (alerting) cls = view.level === "alarm" ? "alarm" : "warning";
  else if (ventilating) cls = "ventilating";
  else if (p === null) cls = "unknown";
  else cls = p === 0 ? "closed" : "open";

  let big;
  if (p === null) big = t.big.unknown;
  else if (!view.moving && ventilating) big = t.big.ventilating;
  else if (!view.moving && p === 0) big = t.big.closed;
  else if (!view.moving && p === 100) big = t.big.open;
  else big = `${p} %`;

  /** @type {[string, string]} */
  let small = ["", ""];
  if (view.moving) {
    const where = view.direction === "up" ? t.opening : view.direction === "down" ? t.closing : t.moving;
    small = [where, alerting ? t.level[view.level ?? "alarm"] : ""];
  }
  else if (alerting) {
    const minutes = view.since === null ? null : Math.max(0, Math.floor((now - view.since) / 60000));
    small = [t.level[view.level ?? "alarm"], minutes === null ? "" : t.since(minutes)];
  } else if (raised) small = [t.acknowledged, ""];
  else if (ventilating && p !== null) small = [`${p} %`, ""];
  else if (p !== null && p > 0 && p < 100) small = [t.stopped, ""];
  else if (!view.paired) small = [t.notPaired, ""];
  else if (!view.reachable) small = [t.unreachable, ""];

  const idle = view.cover !== null && !view.moving;
  return {
    cls,
    direction: view.moving && view.direction ? view.direction : "",
    lift: Math.round((p ?? 0) * LIFT) / 100,
    big,
    small,
    light: view.light === "on",
    canLight: view.lightEntity !== null,
    canOpen: idle && p !== 100,
    // Ventilating goes up to a threshold; the button still moves the door there from any other position.
    canVentilate: idle && view.ventilation !== null && (p === null || Math.abs(p - VENTILATION) > 1),
    canClose: idle && p !== 0,
    canStop: view.cover !== null && view.moving,
    canAcknowledge: alerting && view.acknowledge !== null,
    canPair: view.pairEntry !== null,
  };
}

/**
 * @typedef {"open" | "ventilate" | "close" | "stop" | "light" | "acknowledge"} Command
 * @typedef {{ domain: string, service: string, data: { entity_id: string | string[] } }} ServiceCall
 */

/**
 * The service call for one button of one door; null when the button does nothing right now.
 * @param {DoorView} view
 * @param {Command} command
 * @param {number} now
 * @returns {ServiceCall | null}
 */
export function serviceCall(view, command, now) {
  const state = doorState(view, texts("en"), now);
  /** @type {Record<Command, [boolean, string | null, string, string]>} */
  const table = {
    open: [state.canOpen, view.cover, "cover", "open_cover"],
    close: [state.canClose, view.cover, "cover", "close_cover"],
    stop: [state.canStop, view.cover, "cover", "stop_cover"],
    ventilate: [state.canVentilate, view.ventilation, "button", "press"],
    light: [state.canLight, view.lightEntity, "light", "toggle"],
    acknowledge: [state.canAcknowledge, view.acknowledge, "button", "press"],
  };
  const [allowed, entityId, domain, service] = table[command];
  return allowed && entityId ? { domain, service, data: { entity_id: entityId } } : null;
}

/**
 * One service call for a button in the card's head, for exactly the doors it concerns: "open all" opens
 * the doors that are not open, and so on. Null when it concerns none.
 * @param {DoorView[]} views
 * @param {Command} command
 * @param {number} now
 * @returns {ServiceCall | null}
 */
export function allCall(views, command, now) {
  const calls = views.flatMap((view) => serviceCall(view, command, now) ?? []);
  const [first] = calls;
  if (!first) return null;
  return { ...first, data: { entity_id: calls.map((call) => /** @type {string} */ (call.data.entity_id)) } };
}

/**
 * The line at the top: alarms and warnings first (also while the door moves), else what moves, else what is
 * open, else what is unknown.
 * @param {DoorView[]} views
 * @param {Texts} t
 * @param {number} now
 * @returns {{ cls: "alarm" | "warning" | "", text: string }}
 */
export function summary(views, t, now) {
  const states = views.map((view) => doorState(view, t, now));
  /** @param {DoorState["cls"]} cls */
  const count = (cls) => states.filter((state) => state.cls === cls).length;
  /** @param {Level} level */
  const alerts = (level) => views.filter((view) => view.level === level && !view.acknowledged).length;
  const alarms = alerts("alarm");
  const warnings = alerts("warning");
  if (alarms || warnings) {
    const text = [alarms ? t.nAlarm(alarms) : "", warnings ? t.nWarning(warnings) : ""].filter(Boolean).join(" · ");
    return { cls: alarms ? "alarm" : "warning", text };
  }
  const moving = count("moving");
  if (moving) return { cls: "", text: t.nMoving(moving) };
  const open = count("open") + count("ventilating");
  const unknown = count("unknown");
  return { cls: "", text: open ? t.nOpen(open) : unknown ? t.nUnknown(unknown) : t.allClosed };
}

/**
 * @typedef {import("./garage-door-art.js").Look} Look
 * @typedef {import("./garage-door-art.js").Content} Content
 * @typedef {{ content?: Content, color?: string | number[] }} SlotConfig
 * @typedef {{
 *   type: string, title?: string, devices?: string[],
 *   wall?: import("./garage-door-art.js").Wall, wall_color?: string | number[], top_color?: string | number[],
 *   floor_color?: string | number[], door_color?: string | number[],
 *   door_style?: import("./garage-door-art.js").DoorStyle,
 * } & Partial<Record<`door_${number}`, SlotConfig>>} CardConfig
 */

const DEFAULT_COLORS = { top: "#c9c9c4", floor: "#4a4f55", door: "#3a4048", content: "#b8bcc2" };

/**
 * A colour from the card's configuration: `#rrggbb` (as typed in YAML) or `[r, g, b]` (from the editor).
 * @param {unknown} value
 * @param {string} name for the error
 * @returns {string} `#rrggbb`, lower case
 */
export function parseColor(value, name) {
  if (typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value)) return value.toLowerCase();
  if (
    Array.isArray(value) &&
    value.length === 3 &&
    value.every((v) => Number.isInteger(v) && v >= 0 && v <= 255)
  ) {
    return `#${value.map((v) => Number(v).toString(16).padStart(2, "0")).join("")}`;
  }
  throw new Error(`${name}: a colour like "#8c4a3c" or [140, 74, 60]`);
}

/**
 * @param {Record<string, unknown>} config
 * @param {string} key
 * @param {readonly string[]} allowed
 */
function checkChoice(config, key, allowed) {
  const value = config[key];
  if (value !== undefined && !allowed.includes(/** @type {string} */ (value))) {
    throw new Error(`${key}: one of ${allowed.join(", ")}`);
  }
}

/**
 * @param {unknown} config
 * @returns {CardConfig}
 */
export function checkConfig(config) {
  if (typeof config !== "object" || config === null) throw new Error("Invalid configuration");
  const raw = /** @type {Record<string, unknown>} */ (config);
  if (typeof raw["type"] !== "string") throw new Error("Invalid configuration: type");
  const devices = raw["devices"];
  if (devices !== undefined) {
    if (!Array.isArray(devices) || !devices.every((id) => typeof id === "string")) {
      throw new Error("devices: a list of device IDs");
    }
    if (devices.length > MAX_DOORS) throw new Error(`devices: at most ${MAX_DOORS}, use a second card for more`);
  }
  if (raw["title"] !== undefined && typeof raw["title"] !== "string") throw new Error("title: a text");
  checkChoice(raw, "wall", WALLS);
  checkChoice(raw, "door_style", DOOR_STYLES);
  for (const key of ["wall_color", "top_color", "floor_color", "door_color"]) {
    if (raw[key] !== undefined) parseColor(raw[key], key);
  }
  for (let i = 1; i <= MAX_DOORS; i++) {
    const slot = raw[`door_${i}`];
    if (slot === undefined) continue;
    if (typeof slot !== "object" || slot === null) throw new Error(`door_${i}: content and color`);
    checkChoice(/** @type {Record<string, unknown>} */ (slot), "content", CONTENTS);
    const color = /** @type {Record<string, unknown>} */ (slot)["color"];
    if (color !== undefined) parseColor(color, `door_${i}.color`);
  }
  return /** @type {CardConfig} */ (raw);
}

/**
 * @param {CardConfig} config
 * @returns {Look}
 */
export function lookOf(config) {
  const wall = config.wall ?? "brick";
  /** @param {string | number[] | undefined} value @param {string} fallback @param {string} name */
  const color = (value, fallback, name) => (value === undefined ? fallback : parseColor(value, name));
  return {
    wall,
    wallColor: color(config.wall_color, WALL_COLORS[wall], "wall_color"),
    topColor: color(config.top_color, DEFAULT_COLORS.top, "top_color"),
    floorColor: color(config.floor_color, DEFAULT_COLORS.floor, "floor_color"),
    doorColor: color(config.door_color, DEFAULT_COLORS.door, "door_color"),
    doorStyle: config.door_style ?? "sectional",
  };
}

/**
 * What stands behind door n (0-based) of the card.
 * @param {CardConfig} config
 * @param {number} index
 * @returns {{ content: Content, color: string }}
 */
export function slotOf(config, index) {
  const slot = config[`door_${index + 1}`];
  return {
    content: slot?.content ?? "none",
    color: slot?.color === undefined ? DEFAULT_COLORS.content : parseColor(slot.color, "color"),
  };
}

const STYLE = `
  :host { display: block; --gd-warn: var(--warning-color, #f0a030); --gd-alarm: var(--error-color, #e5484d);
    --gd-move: var(--info-color, #4aa3ff); --gd-tile: var(--secondary-background-color, #252a30);
    --gd-button: var(--input-fill-color, rgba(127, 127, 127, .18)); }
  [hidden] { display: none !important; }
  ha-card { display: block; padding: 16px; }
  .wrap { container-type: inline-size; }
  .head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; gap: 8px; flex-wrap: wrap; }
  .head h2 { margin: 0; font-size: 20px; font-weight: 500; }
  .sum { margin-right: auto; font-size: 14px; color: var(--secondary-text-color); }
  .sum.warning, .sum.alarm { font-weight: 600; }
  .sum.warning { color: var(--gd-warn); }
  .sum.alarm { color: var(--gd-alarm); }
  button { font: inherit; color: var(--primary-text-color); background: var(--gd-button); border: 0;
    border-radius: 10px; padding: 7px 12px; cursor: pointer; }
  button:hover:not(:disabled) { filter: brightness(1.15); }
  button:disabled { opacity: .3; cursor: default; }
  button.hot { background: var(--gd-alarm); color: #fff; }
  button.pair { background: var(--primary-color, #03a9f4); color: #fff; }
  .all { display: flex; gap: 6px; }
  .all button { padding: 10px 16px; min-height: 42px; flex: 1; display: flex; align-items: center;
    justify-content: center; gap: 6px; white-space: nowrap; }
  .all .ic { font-size: 15px; }
  .ackall { flex: 1 1 100%; order: 4; min-height: 42px; font-weight: 600; }
  @container (max-width: ${NARROW}px) {
    .all { flex: 1 1 100%; order: 3; }
    .all button { flex-direction: column; gap: 1px; padding: 6px 4px; font-size: 13px; }
    .all .ic { font-size: 17px; line-height: 1; }
  }
  .facade { width: 100%; display: block; border-radius: 10px; }
  .door { cursor: pointer; --bc: #555b62; }
  .leaf { transform: translateY(calc(var(--lift, 0) * -1px)); transition: transform 1s linear; }
  .lamp { opacity: 0; transition: opacity .4s; }
  .door.lit .lamp { opacity: .9; }
  .door.flick .lamp { animation: flick .7s linear; }
  @keyframes flick { 0% { opacity: 0; } 12% { opacity: .9; } 22% { opacity: 0; } 38% { opacity: .8; } 48% { opacity: .15; } 62% { opacity: 1; } }
  .dark { opacity: 0; transition: opacity .6s; }
  .night .door:not(.lit) .dark { opacity: .6; }
  .veil { opacity: 0; transition: opacity 1s; }
  .night .veil { opacity: .5; }
  .door.moving { --bc: #ffc83d; } .door.warning { --bc: var(--gd-warn); } .door.alarm { --bc: var(--gd-alarm); }
  .dome { fill: var(--bc); } .halo { fill: var(--bc); opacity: 0; }
  .door.moving .halo { animation: blink 1s ease-in-out infinite; }
  .door.warning .halo { animation: blink 2s ease-in-out infinite; }
  .door.alarm .halo { animation: blink .6s ease-in-out infinite; }
  @keyframes blink { 50% { opacity: .9; } }
  .tint { fill: var(--gd-alarm); opacity: 0; }
  .door.alarm .tint { animation: tint 1.2s ease-in-out infinite; }
  @keyframes tint { 50% { opacity: .22; } }
  .arrow { opacity: 0; fill: var(--gd-move); }
  .door.up .arrow.up { opacity: 1; animation: bob-up 1s ease-in-out infinite; }
  .door.down .arrow.down { opacity: 1; animation: bob-down 1s ease-in-out infinite; }
  @keyframes bob-up { 50% { transform: translateY(-6px); } }
  @keyframes bob-down { 50% { transform: translateY(6px); } }
  .stop { opacity: 0; pointer-events: none; transition: opacity .2s; }
  .stop circle { fill: var(--gd-alarm); }
  .door.stoppable .stop { opacity: 1; pointer-events: auto; }
  @media (prefers-reduced-motion: reduce) { .facade * { animation: none !important; } .leaf { transition: none; } }
  .group { margin: 0 auto; }
  .group + .group { margin-top: 16px; }
  .rows { display: grid; grid-template-columns: repeat(var(--n), 1fr); column-gap: var(--gap); row-gap: 10px;
    padding: 0 var(--gap); margin-top: 8px; }
  .tile { container: tile / inline-size; background: var(--gd-tile); border-radius: 12px; padding: 10px 12px; min-width: 0; }
  .name { font-weight: 600; font-size: 15px; display: flex; justify-content: space-between; align-items: center; gap: 4px; }
  .name .info { font-weight: inherit; background: none; padding: 0; border-radius: 4px; text-align: left; min-width: 0;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .light { background: none; padding: 0 2px; opacity: .25; }
  .light.on { opacity: 1; }
  .light:disabled { opacity: .1; }
  .big { font-size: 28px; font-weight: 700; font-variant-numeric: tabular-nums; margin: 2px 0; white-space: nowrap; }
  .small { font-size: 13px; color: var(--secondary-text-color); line-height: 1.3; height: 2.6em; overflow: hidden; }
  .small span { display: block; }
  .small span + span { opacity: .8; }
  .tile.warning .small { color: var(--gd-warn); } .tile.alarm .small { color: var(--gd-alarm); }
  .tile.moving .small { color: var(--gd-move); }
  .btns { display: flex; gap: 4px; margin-top: 8px; }
  .btns button { flex: 1; padding: 6px 4px; font-size: 13px; }
  .lbl { margin-left: 4px; }
  @container tile (max-width: 150px) {
    .big { font-size: 22px; } .small { font-size: 12px; }
    .lbl { display: none; }
    .cmd button { font-size: 16px; padding: 6px 0; }
  }
  .empty { color: var(--secondary-text-color); }
  .bluetooth { margin-top: 12px; color: var(--warning-color, #c77700); font-size: 0.9em; }
`;

/**
 * @typedef {{ views: DoorView[], config: CardConfig, narrow: boolean, night: boolean, t: Texts, now: number }} CardModel
 */

/**
 * @param {DoorState} state
 * @returns {string}
 */
export function doorClass(state) {
  return ["door", state.cls, state.direction, state.light ? "lit" : "", state.canStop ? "stoppable" : ""]
    .filter(Boolean)
    .join(" ");
}

/**
 * @param {DoorView} view
 * @param {DoorState} state
 * @param {number} index
 * @param {Texts} t
 * @returns {string}
 */
function renderTile(view, state, index, t) {
  /** @param {Command} command @param {string} icon @param {string} label @param {boolean} enabled */
  const button = (command, icon, label, enabled) =>
    `<button data-c="${command}" title="${label}"${enabled ? "" : " disabled"}>${icon}<span class="lbl">${label}</span></button>`;
  return `<div class="tile ${state.cls}" data-i="${index}">
    <div class="name"><button class="info" data-info>${escapeHtml(view.name)}</button><button class="light${state.light ? " on" : ""}" data-c="light" title="${t.light}"${state.canLight ? "" : " disabled"}>💡</button></div>
    <div class="big">${escapeHtml(state.big)}</div>
    <div class="small"><span>${escapeHtml(state.small[0])}</span><span>${escapeHtml(state.small[1])}</span></div>
    <div class="btns cmd"${state.canStop || state.canPair ? " hidden" : ""}>${button("open", "▲", t.open, state.canOpen)}${button("ventilate", "≋", t.ventilate, state.canVentilate)}${button("close", "▼", t.close, state.canClose)}</div>
    <div class="btns stopbtn"${state.canStop ? "" : " hidden"}><button class="hot" data-c="stop">■<span class="lbl">${t.stop}</span></button></div>
    <div class="btns ackbtn"${state.canAcknowledge ? "" : " hidden"}><button class="hot" data-c="acknowledge">${t.acknowledge}</button></div>
    <div class="btns pairbtn"${state.canPair ? "" : " hidden"}><button class="pair" data-pair>🔑<span class="lbl">${t.pair}</span></button></div>
  </div>`;
}

/**
 * The card's whole content. The parts that change with the state are rendered here too, so the first paint is
 * right; afterwards the card only updates them (see `doorState`), so the doors can move smoothly.
 * @param {CardModel} model
 * @returns {string}
 */
export function renderCard(model) {
  const { views, config, t, now } = model;
  if (!views.length) return `<style>${STYLE}</style><ha-card><div class="empty">${t.noDoors}</div></ha-card>`;
  const states = views.map((view) => doorState(view, t, now));
  const look = lookOf(config);
  const rows = chunks(views.length, model.narrow);
  const full = rowWidth(rows[0]?.length ?? 1);
  const groups = rows.map((indexes, row) => {
    const slots = indexes.map((index) => ({ index, ...slotOf(config, index) }));
    let svg = facade(slots, look, `r${row}`);
    for (const index of indexes) {
      const state = /** @type {DoorState} */ (states[index]);
      svg = svg.replace(
        `<g class="door" data-i="${index}"`,
        `<g class="${doorClass(state)}" data-i="${index}" style="--lift:${state.lift}"`,
      );
    }
    const tiles = indexes
      .map((index) => renderTile(/** @type {DoorView} */ (views[index]), /** @type {DoorState} */ (states[index]), index, t))
      .join("");
    const width = (rowWidth(indexes.length) / full) * 100;
    // The tiles sit exactly under their doors: the gaps are the drawing's gaps.
    const gap = (GAP / rowWidth(indexes.length)) * 100;
    return `<div class="group" style="width:${width}%">${svg}<div class="rows" style="--n:${indexes.length};--gap:${gap}%">${tiles}</div></div>`;
  });
  const sum = summary(views, t, now);
  /** @param {Command} command @param {string} icon @param {string} label */
  const all = (command, icon, label) =>
    `<button data-all="${command}"${allCall(views, command, now) ? "" : " disabled"}><span class="ic">${icon}</span><span>${label}</span></button>`;
  const head = `<div class="head"><h2>${escapeHtml(config.title ?? t.title)}</h2>
    <span class="sum ${sum.cls}">${escapeHtml(sum.text)}</span>
    <div class="all">${all("open", "▲", t.openAll)}${all("ventilate", "≋", t.ventilateAll)}${all("close", "▼", t.closeAll)}</div>
    <button class="hot ackall" data-all="acknowledge"${allCall(views, "acknowledge", now) ? "" : " hidden"}>${t.acknowledgeAll}</button></div>`;
  const note = bluetoothNote(views, t);
  const bluetooth = note === null ? "" : `<div class="bluetooth">${escapeHtml(note)}</div>`;
  return `<style>${STYLE}</style><ha-card><div class="wrap${model.night ? " night" : ""}">${head}${groups.join("")}${bluetooth}</div></ha-card>`;
}

/**
 * What decides the card's structure; while it stays the same, only the state is updated.
 * @param {CardModel} model
 * @returns {string}
 */
export function structureKey(model) {
  return JSON.stringify([
    model.views.map((view) => [view.name, view.moreInfo]),
    model.config,
    model.narrow,
    model.t.lang,
    model.t.title,
    bluetoothNote(model.views, model.t),
  ]);
}

/**
 * @param {string | undefined} name
 * @param {string} doorName
 * @returns {string | undefined} a row name without the door's name in front
 */
export function shortName(name, doorName) {
  const prefix = `${doorName} `;
  return name?.startsWith(prefix) && name.length > prefix.length ? name.slice(prefix.length) : name;
}

/**
 * The card's visual editor: Home Assistant builds it from this form. The easter egg is not offered.
 * Every entry has a name: Home Assistant's fallback label splits it and fails without one.
 * @param {Texts} t
 * @param {{ devices?: boolean }} [options] without the door picker for the dashboard, which takes all doors
 * @returns {{ schema: Record<string, unknown>[], computeLabel: (field: { name: string }) => string | undefined }}
 */
export function configForm(t, { devices = true } = {}) {
  /** @param {string} name @param {readonly string[]} values @param {Record<string, string>} labels */
  const select = (name, values, labels) => ({
    name,
    selector: { select: { mode: "dropdown", options: values.map((value) => ({ value, label: labels[value] })) } },
  });
  /** @param {string} name */
  const color = (name) => ({ name, selector: { color_rgb: {} } });
  const doors = Array.from({ length: MAX_DOORS }, (_, i) => ({
    type: "expandable",
    name: `door_${i + 1}`,
    title: `${t.form.door} ${i + 1}`,
    schema: [select("content", CONTENTS.filter((c) => c !== "junk"), t.content), color("color")],
  }));
  /** @type {Record<string, string>} */
  const labels = { ...t.form };
  for (const door of doors) labels[door.name] = door.title;
  return {
    schema: [
      { name: "title", selector: { text: {} } },
      ...(devices ? [{ name: "devices", selector: { device: { multiple: true, filter: { integration: PLATFORM } } } }] : []),
      {
        type: "expandable",
        name: "look",
        flatten: true,
        title: t.form.look,
        schema: [
          select("wall", WALLS, t.wall),
          color("wall_color"),
          color("top_color"),
          color("floor_color"),
          color("door_color"),
          select("door_style", DOOR_STYLES, t.doorStyle),
        ],
      },
      ...doors,
    ],
    computeLabel: (field) => labels[field.name],
  };
}

/**
 * The dashboard the strategy builds: a tab with the card(s) and a logbook of the doors' events, and a tab
 * with the notifications, the alarm settings and operating data per door.
 * @param {Door[]} doors
 * @param {Texts} t
 * @param {Record<string, EntityState>} [states] for row names without the door's name
 * @param {Record<string, unknown>} [options] for the cards: title and look, see cardOptions
 * @returns {{ title: string, views: Record<string, unknown>[] }}
 */
export function dashboardConfig(doors, t, states = {}, options = {}) {
  /** @type {Record<string, unknown>[]} */
  const main = [];
  /** @type {Record<string, unknown>[]} */
  const settings = doors.length ? [{ type: `custom:${NOTIFY_CARD_TYPE}` }] : [];
  if (!doors.length) main.push({ type: "markdown", content: t.noDoors });
  for (let start = 0; start < doors.length; start += MAX_DOORS) {
    const devices = doors.slice(start, start + MAX_DOORS).map((door) => door.deviceId);
    main.push({ type: `custom:${CARD_TYPE}`, ...options, devices });
  }
  const logged = doors.flatMap((door) => LOGGED.flatMap((role) => door.entities[role] ?? []));
  if (logged.length) {
    main.push({ type: "logbook", title: t.log, hours_to_show: 48, target: { entity_id: logged } });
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
      if (entities.length) settings.push({ type: "entities", title: `${door.name}: ${title}`, entities });
    }
  }
  return {
    title: t.title,
    views: [
      { title: t.doorsTab, path: "garage", icon: "mdi:garage", cards: main },
      { title: t.settingsTab, path: "settings", icon: "mdi:cog", cards: settings },
    ],
  };
}

/**
 * The dashboard's own options for its cards: everything but the strategy's type and the doors, which are all of
 * them. The cards check the options themselves and show what is wrong.
 * @param {unknown} config the strategy's configuration
 * @returns {Record<string, unknown>}
 */
export function cardOptions(config) {
  if (typeof config !== "object" || config === null) return {};
  const { type: _type, devices: _devices, ...options } = /** @type {Record<string, unknown>} */ (config);
  return options;
}

// Needs a browser: scripts/e2e-coverage.js makes the Playwright tests run every line of it.
/* node:coverage disable */
function defineElements() {
  /** @type {Command[]} */
  const COMMANDS = ["open", "ventilate", "close", "stop", "light", "acknowledge"];
  /** @param {string | undefined} value @returns {Command | undefined} */
  const commandOf = (value) => COMMANDS.find((command) => command === value);

  class GarageDoorBleCard extends HTMLElement {
    constructor() {
      super();
      /** @type {CardConfig} */
      this._config = { type: CARD_TYPE };
      /** @type {Hass | undefined} */
      this._hass = undefined;
      /** @type {DoorView[]} */
      this._views = [];
      this._key = "";
      this._narrow = false;
      /** @type {boolean[]} */
      this._lit = [];
      /** @type {ReturnType<typeof setInterval> | undefined} */
      this._timer = undefined;
      const root = this.attachShadow({ mode: "open" });
      root.addEventListener("click", (event) => this._click(event));
      this._resize = new ResizeObserver(() => {
        const narrow = this.clientWidth > 0 && this.clientWidth < NARROW;
        if (narrow !== this._narrow) {
          this._narrow = narrow;
          this._render();
        }
      });
    }

    connectedCallback() {
      this._resize.observe(this);
      this._timer = setInterval(() => this._render(), 30000);
    }

    disconnectedCallback() {
      this._resize.disconnect();
      clearInterval(this._timer);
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
      return 7;
    }

    getGridOptions() {
      return { columns: "full", min_columns: 6 };
    }

    static getConfigForm() {
      return configForm(texts(document.documentElement.lang));
    }

    static getStubConfig() {
      return {};
    }

    _render() {
      const hass = this._hass;
      const root = this.shadowRoot;
      if (!hass || !root) return;
      const doors = selectDoors(findDoors(hass.entities, hass.devices), this._config.devices);
      this._views = doors.map((door) => doorView(door, hass.states, hass.user?.is_admin === true));
      /** @type {CardModel} */
      const model = {
        views: this._views,
        config: this._config,
        narrow: this._narrow,
        night: hass.states["sun.sun"]?.state === "below_horizon",
        t: texts(hass.language),
        now: Date.now(),
      };
      const key = structureKey(model);
      if (key !== this._key) {
        this._key = key;
        root.innerHTML = renderCard(model);
        this._lit = model.views.map((view) => view.light === "on");
        return;
      }
      this._update(root, model);
    }

    /**
     * Updates what changes with the state, in place.
     * @param {ShadowRoot} root
     * @param {CardModel} model
     */
    _update(root, model) {
      const { views, t, now } = model;
      root.querySelector(".wrap")?.classList.toggle("night", model.night);
      views.forEach((view, index) => {
        const state = doorState(view, t, now);
        const door = root.querySelector(`.door[data-i="${index}"]`);
        const tile = root.querySelector(`.tile[data-i="${index}"]`);
        if (!(door instanceof SVGElement) || !(tile instanceof HTMLElement)) return;
        const flick = state.light && !this._lit[index];
        this._lit[index] = state.light;
        door.setAttribute("class", doorClass(state) + (flick ? " flick" : ""));
        door.style.setProperty("--lift", String(state.lift));
        if (flick) setTimeout(() => door.classList.remove("flick"), 800);
        tile.className = `tile ${state.cls}`;
        /** @param {string} selector @param {string} value */
        const text = (selector, value) => {
          const element = tile.querySelector(selector);
          if (element && element.textContent !== value) element.textContent = value;
        };
        text(".big", state.big);
        text(".small span:first-child", state.small[0]);
        text(".small span:last-child", state.small[1]);
        /** @param {string} selector @param {boolean} enabled */
        const enable = (selector, enabled) => {
          const button = tile.querySelector(selector);
          if (button instanceof HTMLButtonElement) button.disabled = !enabled;
        };
        enable('[data-c="open"]', state.canOpen);
        enable('[data-c="ventilate"]', state.canVentilate);
        enable('[data-c="close"]', state.canClose);
        enable('[data-c="light"]', state.canLight);
        tile.querySelector(".light")?.classList.toggle("on", state.light);
        /** @param {string} selector @param {boolean} shown */
        const show = (selector, shown) => {
          const element = tile.querySelector(selector);
          if (element instanceof HTMLElement) element.hidden = !shown;
        };
        show(".cmd", !state.canStop && !state.canPair);
        show(".pairbtn", state.canPair);
        show(".stopbtn", state.canStop);
        show(".ackbtn", state.canAcknowledge);
      });
      const sum = summary(views, t, now);
      const pill = root.querySelector(".sum");
      if (pill) {
        pill.className = `sum ${sum.cls}`;
        pill.textContent = sum.text;
      }
      root.querySelectorAll("[data-all]").forEach((button) => {
        if (!(button instanceof HTMLButtonElement)) return;
        const command = commandOf(button.dataset["all"]);
        const call = command ? allCall(views, command, now) : null;
        if (command === "acknowledge") button.hidden = !call;
        else button.disabled = !call;
      });
    }

    /** @param {Event} event */
    _click(event) {
      const hass = this._hass;
      const target = event.target instanceof Element ? event.target : null;
      if (!hass || !target) return;
      const now = Date.now();
      /** @param {ServiceCall | null} call */
      const run = (call) => {
        if (call) void hass.callService(call.domain, call.service, call.data);
      };
      const head = target.closest("[data-all]");
      if (head instanceof HTMLElement) {
        const command = commandOf(head.dataset["all"]);
        if (command) run(allCall(this._views, command, now));
        return;
      }
      const owner = target.closest("[data-i]");
      const view = owner ? this._views[Number(owner.getAttribute("data-i"))] : undefined;
      if (!owner || !view) return;
      if (target.closest("[data-pair]") && view.pairEntry) {
        openPairing(hass, view.pairEntry, view.name);
        return;
      }
      const command = commandOf(target.closest("[data-c]")?.getAttribute("data-c") ?? undefined);
      if (command) {
        run(serviceCall(view, command, now));
        return;
      }
      if ((owner.classList.contains("door") || target.closest("[data-info]")) && view.moreInfo) {
        const entityId = view.moreInfo;
        this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
      }
    }
  }

  class GarageDoorBleStrategy extends HTMLElement {
    /**
     * @param {unknown} config
     * @param {Hass} hass
     */
    static async generate(config, hass) {
      const doors = findDoors(hass.entities, hass.devices);
      return dashboardConfig(doors, texts(hass.language), hass.states, cardOptions(config));
    }

    static getConfigElement() {
      return document.createElement(`${STRATEGY_EDITOR}`);
    }
  }

  /** The dashboard's visual editor: the card's form without the door picker. */
  class GarageDoorBleStrategyEditor extends HTMLElement {
    constructor() {
      super();
      /** @type {Record<string, unknown>} */
      this._config = {};
      /** @type {(HTMLElement & Record<string, unknown>) | null} */
      this._form = null;
      /** @type {Hass | undefined} */
      this._hass = undefined;
    }

    /** @param {Record<string, unknown>} config */
    setConfig(config) {
      this._config = config;
      this._update();
    }

    /** @param {Hass} hass */
    set hass(hass) {
      this._hass = hass;
      this._update();
    }

    _update() {
      if (!this._hass) return;
      if (!this._form) {
        this._form = /** @type {HTMLElement & Record<string, unknown>} */ (document.createElement("ha-form"));
        this._form.addEventListener("value-changed", (event) => {
          event.stopPropagation();
          const config = /** @type {CustomEvent<{ value: Record<string, unknown> }>} */ (event).detail.value;
          this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
        });
        this.append(this._form);
      }
      const form = configForm(texts(this._hass.language), { devices: false });
      Object.assign(this._form, { hass: this._hass, data: this._config, ...form });
    }
  }

  if (!customElements.get(CARD_TYPE)) customElements.define(CARD_TYPE, GarageDoorBleCard);
  const strategy = `ll-strategy-dashboard-${STRATEGY_TYPE}`;
  if (!customElements.get(strategy)) customElements.define(strategy, GarageDoorBleStrategy);
  if (!customElements.get(STRATEGY_EDITOR)) customElements.define(STRATEGY_EDITOR, GarageDoorBleStrategyEditor);

  const cards = /** @type {{ customCards?: Record<string, unknown>[] }} */ (window);
  cards.customCards ??= [];
  if (!cards.customCards.some((card) => card["type"] === CARD_TYPE)) {
    cards.customCards.push({
      type: CARD_TYPE,
      name: "Garage Door BLE",
      description: "Up to 6 garage doors drawn on a wall: state, position, light, open-door alarm and controls.",
      preview: true,
      documentationURL: "https://github.com/janssen92/ha-garage-door-ble",
    });
  }
  defineNotify();
}

if (typeof customElements !== "undefined") defineElements();
/* node:coverage enable */

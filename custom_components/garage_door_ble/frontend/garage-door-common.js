// @ts-check
/**
 * What the door card and the notification card share: no custom elements here, so either can import it without
 * loading the other (the card is loaded with a version query, an import back would load it a second time).
 */

import { TEXTS } from "./garage-door-texts.js";

export const PLATFORM = "garage_door_ble";
export const STRATEGY_TYPE = "garage-door-ble";

/**
 * What an entity of the integration is for. `cover` and `light` by domain, the rest by translation key.
 * @typedef {"cover" | "light" | "position" | "moving" | "open_level" | "acknowledge_alarm" | "ventilation"
 *   | "warning_after" | "alarm_after" | "repeat" | "ventilation_max" | "ventilation_hint"
 *   | "operating_hours" | "cycles" | "last_event" | "open_alarm" | "bluetooth_path"} Role
 */

/** @type {readonly Role[]} */
const KEYED_ROLES = [
  "position",
  "moving",
  "open_level",
  "acknowledge_alarm",
  "ventilation",
  "warning_after",
  "alarm_after",
  "repeat",
  "ventilation_max",
  "ventilation_hint",
  "operating_hours",
  "cycles",
  "last_event",
  "open_alarm",
  "bluetooth_path",
];

/**
 * The parts of Home Assistant's registries that are used here.
 * @typedef {{ entity_id: string, device_id?: string | null, platform?: string, translation_key?: string | null }} RegistryEntity
 * @typedef {{
 *   id: string, name?: string | null, name_by_user?: string | null,
 *   config_entries?: string[], primary_config_entry?: string | null,
 * }} RegistryDevice
 */

/** @typedef {{ deviceId: string, entryId: string | null, name: string, entities: Partial<Record<Role, string>> }} Door */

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
      door = {
        deviceId,
        entryId: device?.primary_config_entry ?? device?.config_entries?.[0] ?? null,
        name: device?.name_by_user || device?.name || deviceId,
        entities: {},
      };
      doors.set(deviceId, door);
    }
    door.entities[role] ??= entity.entity_id;
  }
  return [...doors.values()].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
}

/** @typedef {typeof TEXTS.en} Texts */

/**
 * @param {string | undefined} language
 * @returns {Texts}
 */
export function texts(language) {
  return language?.split("-", 1)[0] === "de" ? TEXTS.de : TEXTS.en;
}

/**
 * @param {string} text
 * @returns {string}
 */
export function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

// @ts-check
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  CARD_TYPE,
  MAX_DOORS,
  allCall,
  bluetoothNote,
  checkConfig,
  cardOptions,
  configForm,
  dashboardConfig,
  doorClass,
  doorState,
  doorView,
  escapeHtml,
  findDoors,
  lookOf,
  parseColor,
  renderCard,
  selectDoors,
  serviceCall,
  shortName,
  slotOf,
  structureKey,
  summary,
  texts,
} from "../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js";
import { LIFT } from "../../custom_components/garage_door_ble/frontend/garage-door-art.js";
import { NOTIFY_CARD_TYPE } from "../../custom_components/garage_door_ble/frontend/garage-door-notify.js";

/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").RegistryEntity} RegistryEntity */
/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").Door} Door */
/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").DoorView} DoorView */
/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").EntityState} EntityState */
/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").CardModel} CardModel */

/**
 * @param {string} entityId
 * @param {string} deviceId
 * @param {string | null} [translationKey]
 * @param {string} [platform]
 * @returns {[string, RegistryEntity]}
 */
function entity(entityId, deviceId, translationKey = null, platform = "garage_door_ble") {
  return [entityId, { entity_id: entityId, device_id: deviceId, platform, translation_key: translationKey }];
}

const ENTITIES = Object.fromEntries([
  entity("cover.tor_1", "d1"),
  entity("light.tor_1_licht", "d1", "light"),
  entity("sensor.tor_1_position", "d1", "position"),
  entity("binary_sensor.tor_1_fahrt", "d1", "moving"),
  entity("sensor.tor_1_stufe", "d1", "open_level"),
  entity("button.tor_1_quittieren", "d1", "acknowledge_alarm"),
  entity("button.tor_1_lueften", "d1", "ventilation"),
  entity("number.tor_1_warnung", "d1", "warning_after"),
  entity("number.tor_1_alarm", "d1", "alarm_after"),
  entity("sensor.tor_1_zyklen", "d1", "cycles"),
  entity("event.tor_1_meldung", "d1", "open_alarm"),
  entity("sensor.tor_1_unbekannt", "d1", "something_else"),
  entity("sensor.tor_1_bluetooth", "d1", "bluetooth_path"),
  entity("sensor.tor_10_position", "d10", "position"),
  entity("sensor.tor_2_position", "d2", "position"),
  entity("sensor.tor_2_stufe", "d2", "open_level"),
  entity("number.tor_2_warnung", "d2", "warning_after"),
  entity("sensor.other_position", "d9", "position", "other_integration"),
  entity("sensor.no_device", "", "position"),
]);

const DEVICES = {
  d1: { id: "d1", name: "Tor 1", name_by_user: null, config_entries: ["e1"], primary_config_entry: "e1" },
  d2: { id: "d2", name: "Tor 2", name_by_user: "Tor 2 (links)", config_entries: ["e2", "other"], primary_config_entry: null },
  d10: { id: "d10", name: "Tor 10" },
};

/**
 * @param {string} state
 * @param {Record<string, unknown>} [attributes]
 * @returns {EntityState}
 */
const s = (state, attributes = {}) => ({ state, attributes });

const NOW = Date.parse("2026-12-13T12:00:00Z");
const en = texts("en");
const de = texts("de-DE");

/**
 * A door the card can work with: paired, closed, all entities there.
 * @param {Partial<DoorView>} [changes]
 * @returns {DoorView}
 */
function view(changes = {}) {
  return {
    name: "Tor 1",
    paired: true,
    reachable: true,
    position: 0,
    moving: false,
    direction: null,
    light: "off",
    level: "closed",
    since: null,
    acknowledged: false,
    cover: "cover.t1",
    lightEntity: "light.t1",
    ventilation: "button.t1_air",
    acknowledge: "button.t1_ack",
    moreInfo: "cover.t1",
    pairEntry: null,
    heard: true,
    bluetooth: { reach: "heard", adapters: ["garage-proxy"], heardBy: ["garage-proxy"] },
    ...changes,
  };
}

/**
 * The doors of the fixture, in order.
 * @returns {[Door, Door, Door]}
 */
function fixtureDoors() {
  const [a, b, c] = findDoors(ENTITIES, DEVICES);
  if (!a || !b || !c) throw new Error("the fixture has three doors");
  return [a, b, c];
}

describe("findDoors", () => {
  const doors = findDoors(ENTITIES, DEVICES);

  it("finds one door per device of the integration, sorted by name like a human would", () => {
    assert.deepEqual(
      doors.map((door) => door.name),
      ["Tor 1", "Tor 2 (links)", "Tor 10"],
    );
  });

  it("knows each entity's role by domain or translation key", () => {
    assert.deepEqual(doors[0]?.entities, {
      cover: "cover.tor_1",
      light: "light.tor_1_licht",
      position: "sensor.tor_1_position",
      moving: "binary_sensor.tor_1_fahrt",
      open_level: "sensor.tor_1_stufe",
      acknowledge_alarm: "button.tor_1_quittieren",
      ventilation: "button.tor_1_lueften",
      warning_after: "number.tor_1_warnung",
      alarm_after: "number.tor_1_alarm",
      cycles: "sensor.tor_1_zyklen",
      open_alarm: "event.tor_1_meldung",
      bluetooth_path: "sensor.tor_1_bluetooth",
    });
  });

  it("falls back to the device ID without a device entry", () => {
    const [door] = findDoors(Object.fromEntries([entity("sensor.x", "dx", "position")]), {});
    assert.equal(door?.name, "dx");
    assert.equal(door?.entryId, null);
  });

  it("knows each door's config entry, the primary one first", () => {
    assert.deepEqual(
      doors.map((door) => door.entryId),
      ["e1", "e2", null],
    );
  });
});

describe("selectDoors", () => {
  /** @type {Door[]} */
  const doors = ["a", "b", "c", "d", "e", "f", "g"].map((id) => ({ deviceId: id, entryId: null, name: id, entities: {} }));

  it("takes the first six without configuration", () => {
    assert.equal(MAX_DOORS, 6);
    assert.deepEqual(
      selectDoors(doors, undefined).map((door) => door.deviceId),
      ["a", "b", "c", "d", "e", "f"],
    );
  });

  it("keeps the configured order and skips unknown devices", () => {
    assert.deepEqual(
      selectDoors(doors, ["f", "gone", "a"]).map((door) => door.deviceId),
      ["f", "a"],
    );
  });
});

describe("doorView", () => {
  const [door1, door2] = fixtureDoors();

  /** @type {[string, Record<string, EntityState>, number | null, "up" | "down" | null, boolean][]} */
  const cases = [
    ["closed by position", { "cover.tor_1": s("closed", { current_position: 0 }) }, 0, null, false],
    ["open", { "cover.tor_1": s("open", { current_position: 100 }) }, 100, null, false],
    ["opening", { "cover.tor_1": s("opening", { current_position: 40 }) }, 40, "up", true],
    ["closing", { "cover.tor_1": s("closing", { current_position: 40 }) }, 40, "down", true],
    [
      "moving, direction unknown",
      { "cover.tor_1": s("open", { current_position: 40 }), "binary_sensor.tor_1_fahrt": s("on") },
      40,
      null,
      true,
    ],
    ["position from the sensor", { "cover.tor_1": s("unknown"), "sensor.tor_1_position": s("55") }, 55, null, false],
    ["closed by state without position", { "cover.tor_1": s("closed") }, 0, null, false],
    ["nothing known", { "cover.tor_1": s("unknown"), "sensor.tor_1_position": s("unknown") }, null, null, false],
    ["an empty position", { "sensor.tor_1_position": s("") }, null, null, false],
    ["a broken position", { "cover.tor_1": s("open", { current_position: Number.NaN }) }, null, null, false],
  ];
  for (const [name, states, position, direction, moving] of cases) {
    it(`reads ${name}`, () => {
      const result = doorView(door1, states);
      assert.deepEqual([result.position, result.direction, result.moving], [position, direction, moving]);
    });
  }

  it("offers the controls of a paired door only", () => {
    const states = {
      "cover.tor_1": s("closed"),
      "light.tor_1_licht": s("on"),
      "button.tor_1_lueften": s("unknown"),
      "button.tor_1_quittieren": s("unknown"),
    };
    const paired = doorView(door1, states);
    assert.deepEqual(
      [paired.paired, paired.cover, paired.lightEntity, paired.ventilation, paired.acknowledge],
      [true, "cover.tor_1", "light.tor_1_licht", "button.tor_1_lueften", "button.tor_1_quittieren"],
    );
    const unreachable = doorView(door1, { ...states, "cover.tor_1": s("unavailable") });
    assert.deepEqual(
      [unreachable.paired, unreachable.reachable, unreachable.cover, unreachable.lightEntity, unreachable.ventilation],
      [true, false, null, null, null],
    );
    const { "cover.tor_1": _, ...sensorsOnly } = states;
    const unpaired = doorView(door1, sensorsOnly);
    assert.deepEqual([unpaired.paired, unpaired.reachable, unpaired.cover], [false, false, null]);
    const noLight = doorView(door1, { ...states, "light.tor_1_licht": s("unavailable") });
    assert.equal(noLight.lightEntity, null);
  });

  it("can acknowledge without a paired door, but not with an unavailable button", () => {
    assert.equal(doorView(door1, { "button.tor_1_quittieren": s("unknown") }).acknowledge, "button.tor_1_quittieren");
    assert.equal(doorView(door1, { "button.tor_1_quittieren": s("unavailable") }).acknowledge, null);
    assert.equal(doorView(door2, {}).acknowledge, null);
  });

  it("reads the open level with its time and acknowledgement", () => {
    const states = { "sensor.tor_1_stufe": s("alarm", { since: "2026-12-13T11:55:00Z", acknowledged: true }) };
    const result = doorView(door1, states);
    assert.deepEqual(
      [result.level, result.since, result.acknowledged],
      ["alarm", NOW - 5 * 60000, true],
    );
    const odd = doorView(door1, { "sensor.tor_1_stufe": s("unknown", { since: "nonsense", acknowledged: "yes" }) });
    assert.deepEqual([odd.level, odd.since, odd.acknowledged], [null, null, false]);
    assert.equal(doorView(door1, { "sensor.tor_1_stufe": s("open", { since: 5 }) }).since, null);
  });

  it("knows the light only when it has a state", () => {
    assert.equal(doorView(door1, { "light.tor_1_licht": s("on") }).light, "on");
    assert.equal(doorView(door1, { "light.tor_1_licht": s("off") }).light, "off");
    assert.equal(doorView(door1, { "light.tor_1_licht": s("unknown") }).light, null);
  });

  it("offers pairing to admins for a door without a cover (sensors only)", () => {
    assert.equal(doorView(door2, {}, true).pairEntry, "e2");
    assert.equal(doorView(door2, {}).pairEntry, null, "not for other users");
    assert.equal(doorView(door1, { "cover.tor_1": s("unavailable") }, true).pairEntry, null, "a paired door out of reach");
    assert.equal(doorView({ deviceId: "x", entryId: null, name: "x", entities: {} }, {}, true).pairEntry, null);
  });

  it("opens the position on click for a sensors-only door", () => {
    assert.equal(doorView(door2, {}).moreInfo, "sensor.tor_2_position");
    assert.equal(doorView(door1, {}).moreInfo, "cover.tor_1");
    assert.equal(doorView({ deviceId: "x", entryId: null, name: "x", entities: {} }, {}).moreInfo, null);
  });
});

describe("doorView: Bluetooth", () => {
  const [door1, door2] = fixtureDoors();

  it("hears a door by its cover or, without a key, by its position", () => {
    assert.equal(doorView(door1, { "cover.tor_1": s("closed") }).heard, true);
    const silent = { "cover.tor_1": s("unavailable"), "sensor.tor_1_position": s("unavailable") };
    assert.equal(doorView(door1, silent).heard, false);
    assert.equal(doorView(door2, { "sensor.tor_2_position": s("0") }).heard, true);
    assert.equal(doorView(door2, { "sensor.tor_2_position": s("unavailable") }).heard, false);
    assert.equal(doorView(door2, {}).heard, false);
  });

  it("reads the Bluetooth path", () => {
    const path = s("not_heard", { adapters: ["garage-proxy", 5], heard_by: "nonsense" });
    assert.deepEqual(doorView(door1, { "sensor.tor_1_bluetooth": path }).bluetooth, {
      reach: "not_heard",
      adapters: ["garage-proxy"],
      heardBy: [],
    });
    assert.equal(doorView(door1, { "sensor.tor_1_bluetooth": s("unknown") }).bluetooth, null);
    assert.equal(doorView(door2, {}).bluetooth, null);
  });
});

describe("bluetoothNote", () => {
  /** @param {Partial<DoorView>} changes */
  const silent = (changes) => view({ reachable: false, heard: false, ...changes });
  /** @param {"no_adapter" | "not_heard" | "heard"} reach @param {string[]} adapters @param {string[]} heardBy */
  const path = (reach, adapters, heardBy) => silent({ bluetooth: { reach, adapters, heardBy } });

  it("says nothing while a door is heard", () => {
    assert.equal(bluetoothNote([path("no_adapter", [], []), view()], de), null);
    const sensorsOnly = view({ paired: false, reachable: false, heard: true });
    assert.equal(bluetoothNote([path("no_adapter", [], []), sensorsOnly], de), null);
    assert.equal(bluetoothNote([], de), null);
  });

  it("names the cause when no door is heard", () => {
    assert.equal(bluetoothNote([path("no_adapter", [], [])], de), de.bluetoothNone);
    assert.equal(
      bluetoothNote([silent({ bluetooth: null }), path("not_heard", ["garage-c6 (AA:BB:CC:DD:EE:FF)", "hci0"], [])], de),
      "Bluetooth über garage-c6, hci0 ist verbunden, hört aber kein Tor.",
    );
    assert.equal(bluetoothNote([path("heard", ["a"], ["a"])], en), "a hears the doors, but they do not answer.");
  });

  it("tells all doors heard from only some heard, whatever their order", () => {
    const heard = path("heard", ["b", "a"], ["b"]);
    const alsoHeard = path("heard", ["b", "a"], ["a"]);
    const notHeard = path("not_heard", ["b", "a"], []);
    assert.equal(bluetoothNote([heard, alsoHeard], de), "a, b hört die Tore, sie antworten aber nicht.");
    const some = "b hört nur einen Teil der Tore, und keins antwortet.";
    assert.equal(bluetoothNote([notHeard, heard], de), some);
    assert.equal(bluetoothNote([heard, notHeard], de), some);
    assert.equal(bluetoothNote([notHeard, heard], en), "b hears only some of the doors, and none answers.");
  });

  it("lists the adapters alphabetically, whatever their case and address", () => {
    const named = path("not_heard", ["Shed proxy (AA:BB:CC:DD:EE:FF)", "garage proxy  (aa:bb:cc:dd:ee:01)"], []);
    assert.equal(bluetoothNote([named], en), en.bluetoothNotHeard("garage proxy, Shed proxy"));
  });

  it("says nothing without the sensor", () => {
    assert.equal(bluetoothNote([silent({ bluetooth: null })], de), null);
  });
});

describe("doorState", () => {
  /**
   * @param {Partial<DoorView>} changes
   * @param {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").Texts} [t]
   */
  const state = (changes, t = de) => doorState(view(changes), t, NOW);

  /** @type {[string, Partial<DoorView>, string, string, [string, string]][]} */
  const cases = [
    ["closed", {}, "closed", "Zu", ["", ""]],
    ["open", { position: 100, level: "open" }, "open", "Offen", ["", ""]],
    ["stopped half way", { position: 41.4, level: "open" }, "open", "41 %", ["angehalten", ""]],
    ["opening", { position: 30, moving: true, direction: "up" }, "moving", "30 %", ["öffnet …", ""]],
    ["closing", { position: 100, moving: true, direction: "down" }, "moving", "100 %", ["schließt …", ""]],
    ["moving somewhere", { position: 0, moving: true }, "moving", "0 %", ["fährt …", ""]],
    ["ventilating", { position: 11, level: "ventilating" }, "ventilating", "Lüften", ["11 %", ""]],
    [
      "a warning",
      { position: 100, level: "warning", since: NOW - 125000 },
      "warning",
      "Offen",
      ["Warnung", "seit 2 min"],
    ],
    ["an alarm of unknown age", { position: 100, level: "alarm" }, "alarm", "Offen", ["Alarm", ""]],
    ["an alarm from the future", { position: 100, level: "alarm", since: NOW + 60000 }, "alarm", "Offen", ["Alarm", "seit 0 min"]],
    ["an acknowledged alarm", { position: 100, level: "alarm", acknowledged: true }, "open", "Offen", ["quittiert", ""]],
    ["nothing known", { position: null, level: null }, "unknown", "–", ["", ""]],
    ["an unpaired door", { paired: false, reachable: false, cover: null, position: null }, "unknown", "–", ["nicht gekoppelt", ""]],
    ["an unreachable door", { reachable: false, cover: null, position: null }, "unknown", "–", ["nicht erreichbar", ""]],
    [
      "an alarm while moving",
      { position: 60, level: "alarm", moving: true, direction: "down" },
      "moving",
      "60 %",
      ["schließt …", "Alarm"],
    ],
    [
      "an acknowledged alarm while moving",
      { position: 60, level: "alarm", acknowledged: true, moving: true, direction: "down" },
      "moving",
      "60 %",
      ["schließt …", ""],
    ],
    ["ventilating, position unknown", { position: null, level: "ventilating" }, "ventilating", "–", ["", ""]],
  ];
  for (const [name, changes, cls, big, small] of cases) {
    it(`shows ${name}`, () => {
      const result = state(changes);
      assert.deepEqual([result.cls, result.big, result.small], [cls, big, small]);
    });
  }

  it("lifts the leaf with the position", () => {
    assert.equal(state({}).lift, 0);
    assert.equal(state({ position: 50 }).lift, LIFT / 2);
    assert.equal(state({ position: null }).lift, 0);
  });

  it("shows the direction only while moving", () => {
    assert.equal(state({ moving: true, direction: "up" }).direction, "up");
    assert.equal(state({ moving: true }).direction, "");
    assert.equal(state({ direction: "down" }).direction, "");
  });

  it("offers each button only where it would do something", () => {
    /** @param {Partial<DoorView>} changes */
    const buttons = (changes) => {
      const r = state(changes);
      return [r.canOpen, r.canVentilate, r.canClose, r.canStop, r.canLight, r.canAcknowledge];
    };
    assert.deepEqual(buttons({}), [true, true, false, false, true, false]);
    assert.deepEqual(buttons({ position: 100, level: "open" }), [false, true, true, false, true, false]);
    assert.deepEqual(buttons({ position: 11, level: "ventilating" }), [true, false, true, false, true, false]);
    assert.deepEqual(buttons({ position: 12, level: "ventilating" }), [true, false, true, false, true, false]);
    // Below the ventilation position the door is "ventilating" too, but airing still raises it there.
    assert.deepEqual(buttons({ position: 5, level: "ventilating" }), [true, true, true, false, true, false]);
    assert.deepEqual(buttons({ position: null }), [true, true, true, false, true, false]);
    assert.deepEqual(buttons({ moving: true }), [false, false, false, true, true, false]);
    assert.deepEqual(buttons({ position: 100, level: "alarm" }), [false, true, true, false, true, true]);
    assert.deepEqual(buttons({ position: 100, level: "alarm", acknowledged: true }), [false, true, true, false, true, false]);
    assert.deepEqual(buttons({ position: 100, level: "alarm", acknowledge: null }), [false, true, true, false, true, false]);
    assert.deepEqual(
      buttons({ paired: false, cover: null, lightEntity: null, ventilation: null }),
      [false, false, false, false, false, false],
    );
    assert.deepEqual(buttons({ ventilation: null }), [true, false, false, false, true, false]);
  });

  it("knows the light", () => {
    assert.equal(state({ light: "on" }).light, true);
    assert.equal(state({ light: null }).light, false);
  });

  it("speaks English too", () => {
    assert.deepEqual(state({ position: 100, level: "warning", since: NOW - 60000 }, en).small, ["Warning", "for 1 min"]);
    assert.equal(state({ moving: true, direction: "up" }, en).small[0], "opening …");
  });
});

describe("doorClass", () => {
  it("puts the state, the direction, the light and the stop on the drawing", () => {
    assert.equal(doorClass(doorState(view(), de, NOW)), "door closed");
    assert.equal(
      doorClass(doorState(view({ moving: true, direction: "down", light: "on" }), de, NOW)),
      "door moving down lit stoppable",
    );
  });
});

describe("serviceCall", () => {
  it("calls the right service for each button", () => {
    const closed = view();
    assert.deepEqual(serviceCall(closed, "open", NOW), {
      domain: "cover",
      service: "open_cover",
      data: { entity_id: "cover.t1" },
    });
    assert.deepEqual(serviceCall(closed, "ventilate", NOW), {
      domain: "button",
      service: "press",
      data: { entity_id: "button.t1_air" },
    });
    assert.deepEqual(serviceCall(closed, "light", NOW), {
      domain: "light",
      service: "toggle",
      data: { entity_id: "light.t1" },
    });
    assert.deepEqual(serviceCall(view({ position: 100 }), "close", NOW)?.service, "close_cover");
    assert.deepEqual(serviceCall(view({ moving: true }), "stop", NOW)?.service, "stop_cover");
    assert.deepEqual(serviceCall(view({ position: 100, level: "alarm" }), "acknowledge", NOW), {
      domain: "button",
      service: "press",
      data: { entity_id: "button.t1_ack" },
    });
  });

  it("calls nothing for a button that does nothing", () => {
    assert.equal(serviceCall(view(), "close", NOW), null);
    assert.equal(serviceCall(view(), "stop", NOW), null);
    assert.equal(serviceCall(view({ moving: true }), "open", NOW), null);
    assert.equal(serviceCall(view(), "acknowledge", NOW), null);
  });
});

describe("allCall", () => {
  const views = [
    view({ cover: "cover.a", position: 0 }),
    view({ cover: "cover.b", position: 100, level: "alarm", acknowledge: "button.b_ack" }),
    view({ cover: "cover.c", position: 40, level: "open" }),
  ];

  it("concerns exactly the doors that need it", () => {
    assert.deepEqual(allCall(views, "open", NOW), {
      domain: "cover",
      service: "open_cover",
      data: { entity_id: ["cover.a", "cover.c"] },
    });
    assert.deepEqual(allCall(views, "close", NOW)?.data.entity_id, ["cover.b", "cover.c"]);
    assert.deepEqual(allCall(views, "acknowledge", NOW)?.data.entity_id, ["button.b_ack"]);
  });

  it("is nothing when it concerns no door", () => {
    assert.equal(allCall(views, "stop", NOW), null);
    assert.equal(allCall([], "open", NOW), null);
  });
});

describe("summary", () => {
  it("names alarms and warnings first", () => {
    const views = [
      view({ position: 100, level: "alarm" }),
      view({ position: 100, level: "warning" }),
      view({ position: 100, level: "warning" }),
    ];
    assert.deepEqual(summary(views, de, NOW), { cls: "alarm", text: "1 Alarm · 2 Warnungen" });
    assert.deepEqual(summary(views.slice(1, 2), de, NOW), { cls: "warning", text: "1 Warnung" });
    assert.deepEqual(summary(views, en, NOW), { cls: "alarm", text: "1 alarm · 2 warnings" });
    assert.deepEqual(summary(views.slice(0, 1), en, NOW).text, "1 alarm");
    assert.deepEqual(summary([views[0], views[0]].flatMap((v) => v ?? []), en, NOW).text, "2 alarms");
    assert.deepEqual(summary(views.slice(1, 2), en, NOW).text, "1 warning");
  });

  it("keeps an alarm while the door moves, but not an acknowledged one", () => {
    const moving = view({ position: 60, level: "alarm", moving: true });
    assert.deepEqual(summary([moving], de, NOW), { cls: "alarm", text: "1 Alarm" });
    assert.deepEqual(summary([{ ...moving, acknowledged: true }], de, NOW), { cls: "", text: "1 fährt" });
  });

  it("then what moves, then what is open", () => {
    assert.deepEqual(summary([view({ moving: true }), view({ moving: true })], de, NOW).text, "2 fahren");
    assert.deepEqual(summary([view({ moving: true })], de, NOW).text, "1 fährt");
    assert.deepEqual(summary([view({ moving: true })], en, NOW).text, "1 moving");
    assert.deepEqual(
      summary([view({ position: 100, level: "open" }), view({ position: 11, level: "ventilating" })], de, NOW),
      { cls: "", text: "2 offen" },
    );
    assert.deepEqual(summary([view({ position: 100 })], en, NOW).text, "1 open");
    assert.deepEqual(summary([view(), view()], de, NOW).text, "Alle zu");
  });

  it("does not call unknown doors closed", () => {
    const unknown = view({ position: null, level: null });
    assert.deepEqual(summary([view(), unknown, unknown], de, NOW), { cls: "", text: "2 unbekannt" });
    assert.deepEqual(summary([unknown], en, NOW).text, "1 unknown");
    assert.deepEqual(summary([view({ position: 100 }), unknown], de, NOW).text, "1 offen");
  });
});

describe("parseColor", () => {
  it("takes a hex colour from YAML and an RGB list from the editor", () => {
    assert.equal(parseColor("#8C4A3C", "x"), "#8c4a3c");
    assert.equal(parseColor([140, 74, 6], "x"), "#8c4a06");
  });

  for (const bad of ["red", "#fff", [1, 2], [1, 2, 300], [1, 2, 1.5], 5, null]) {
    it(`rejects ${JSON.stringify(bad)}`, () => assert.throws(() => parseColor(bad, "wall_color"), /wall_color/));
  }
});

describe("checkConfig", () => {
  it("accepts a minimal and a full configuration", () => {
    assert.deepEqual(checkConfig({ type: "x" }), { type: "x" });
    const full = {
      type: "x",
      title: "Garage",
      devices: ["a"],
      wall: "wood",
      wall_color: [1, 2, 3],
      top_color: "#ffffff",
      floor_color: "#000000",
      door_color: "#123456",
      door_style: "cassette",
      door_1: { content: "junk", color: "#ff0000" },
      door_6: { content: "bikes" },
    };
    assert.deepEqual(checkConfig(full), full);
  });

  for (const bad of [
    null,
    "x",
    {},
    { type: "x", devices: "a" },
    { type: "x", devices: [1] },
    { type: "x", title: 5 },
    { type: "x", wall: "glass" },
    { type: "x", door_style: "roller" },
    { type: "x", top_color: "white" },
    { type: "x", door_2: "car" },
    { type: "x", door_2: null },
    { type: "x", door_2: { content: "boat" } },
    { type: "x", door_2: { color: "blue" } },
  ]) {
    it(`rejects ${JSON.stringify(bad)}`, () => assert.throws(() => checkConfig(bad)));
  }

  it("rejects more than six devices", () => {
    assert.throws(() => checkConfig({ type: "x", devices: ["1", "2", "3", "4", "5", "6", "7"] }), /at most 6/);
  });
});

describe("lookOf and slotOf", () => {
  it("fill in defaults", () => {
    assert.deepEqual(lookOf({ type: "x" }), {
      wall: "brick",
      wallColor: "#8c4a3c",
      topColor: "#c9c9c4",
      floorColor: "#4a4f55",
      doorColor: "#3a4048",
      doorStyle: "sectional",
    });
    assert.deepEqual(slotOf({ type: "x" }, 0), { content: "none", color: "#b8bcc2" });
  });

  it("take what is configured", () => {
    const config = checkConfig({
      type: "x",
      wall: "plaster",
      wall_color: "#010203",
      top_color: [255, 0, 0],
      floor_color: "#00ff00",
      door_color: "#0000ff",
      door_style: "ribbed",
      door_2: { content: "retro", color: [0, 0, 0] },
    });
    assert.deepEqual(lookOf(config), {
      wall: "plaster",
      wallColor: "#010203",
      topColor: "#ff0000",
      floorColor: "#00ff00",
      doorColor: "#0000ff",
      doorStyle: "ribbed",
    });
    assert.deepEqual(slotOf(config, 1), { content: "retro", color: "#000000" });
    assert.equal(lookOf(checkConfig({ type: "x", wall: "wood" })).wallColor, "#7a5a3a");
  });
});

describe("renderCard", () => {
  /** @param {Partial<CardModel>} changes @returns {CardModel} */
  const model = (changes) => ({
    views: [view()],
    config: { type: "x" },
    narrow: false,
    night: false,
    t: de,
    now: NOW,
    ...changes,
  });

  it("shows the Bluetooth note under the doors, escaped", () => {
    const silent = view({
      reachable: false,
      heard: false,
      bluetooth: { reach: "not_heard", adapters: ["<proxy>"], heardBy: [] },
    });
    assert.match(renderCard(model({ views: [silent] })), /<div class="bluetooth">Bluetooth über &#60;proxy&#62; ist/);
    assert.doesNotMatch(renderCard(model({})), /class="bluetooth"/);
  });

  it("escapes names and the title", () => {
    const html = renderCard(model({ views: [view({ name: "<Tor & 1>" })], config: { type: "x", title: "<b>" } }));
    assert.match(html, /&#60;Tor &#38; 1&#62;/);
    assert.doesNotMatch(html, /<Tor|<b>/);
  });

  it("draws one door and one tile per door, in rows", () => {
    const views = Array.from({ length: 4 }, (_, i) => view({ name: `Tor ${i + 1}` }));
    const wide = renderCard(model({ views }));
    assert.equal(wide.match(/<svg/g)?.length, 1);
    assert.equal(wide.match(/class="tile /g)?.length, 4);
    assert.equal(wide.match(/<g class="door /g)?.length, 4);
    const narrow = renderCard(model({ views, narrow: true }));
    assert.equal(narrow.match(/<svg/g)?.length, 2);
    assert.match(narrow, /class="group" style="width:100%"/);
  });

  it("makes a short last row narrower, so all doors are the same size", () => {
    const views = Array.from({ length: 5 }, () => view());
    const html = renderCard(model({ views, narrow: true }));
    assert.match(html, /style="width:100%"/);
    assert.match(html, /style="width:67\.\d+%"/);
  });

  it("offers pairing instead of the controls where an admin can pair", () => {
    const html = renderCard(model({ views: [view({ paired: false, cover: null, pairEntry: "e1" })] }));
    assert.match(html, /class="btns cmd" hidden/);
    assert.match(html, /class="btns pairbtn"><button class="pair" data-pair>🔑<span class="lbl">Koppeln</);
    assert.match(renderCard(model({})), /class="btns pairbtn" hidden/);
    assert.equal(doorState(view({ pairEntry: "e1" }), de, NOW).canPair, true);
    assert.equal(doorState(view(), de, NOW).canPair, false);
  });

  it("puts the state on each door", () => {
    const html = renderCard(model({ views: [view({ position: 50, moving: true, direction: "up" })] }));
    assert.match(html, new RegExp(`<g class="door moving up stoppable" data-i="0" style="--lift:${LIFT / 2}"`));
    assert.match(html, /class="btns cmd" hidden/);
    assert.match(html, /class="btns stopbtn">/);
  });

  it("disables what does nothing and hides acknowledge until needed", () => {
    const html = renderCard(model({}));
    assert.match(html, /data-c="close" title="Zu" disabled/);
    assert.match(html, /data-all="close" disabled/);
    assert.match(html, /data-all="acknowledge" hidden/);
    assert.match(html, /class="btns ackbtn" hidden/);
    const alarm = renderCard(model({ views: [view({ position: 100, level: "alarm" })] }));
    assert.match(alarm, /data-all="acknowledge">/);
    assert.match(alarm, /class="btns ackbtn">/);
  });

  it("shows the light and the night", () => {
    assert.match(renderCard(model({ views: [view({ light: "on" })] })), /class="light on"/);
    assert.match(renderCard(model({ views: [view({ lightEntity: null })] })), /data-c="light" title="Licht" disabled/);
    assert.match(renderCard(model({ night: true })), /class="wrap night"/);
    assert.match(renderCard(model({})), /<h2>Garage<\/h2>/);
  });

  it("says so when there are no doors", () => {
    assert.match(renderCard(model({ views: [], t: en })), /No garage doors/);
  });
});

describe("structureKey", () => {
  const base = { views: [view()], config: { type: "x" }, narrow: false, night: false, t: de, now: NOW };

  it("stays the same when only the state changes", () => {
    assert.equal(
      structureKey(base),
      structureKey({ ...base, views: [view({ position: 50, light: "on" })], night: true, now: NOW + 1 }),
    );
  });

  it("changes with the doors, the configuration, the width and the language", () => {
    const key = structureKey(base);
    assert.notEqual(key, structureKey({ ...base, views: [view({ name: "x" })] }));
    assert.notEqual(key, structureKey({ ...base, config: { type: "x", wall: "wood" } }));
    assert.notEqual(key, structureKey({ ...base, narrow: true }));
    assert.notEqual(key, structureKey({ ...base, t: en }));
  });

  it("changes with the Bluetooth note", () => {
    const silent = view({ reachable: false, heard: false, bluetooth: { reach: "no_adapter", adapters: [], heardBy: [] } });
    assert.notEqual(structureKey(base), structureKey({ ...base, views: [silent] }));
  });
});

describe("dashboardConfig", () => {
  const [first] = fixtureDoors();

  it("puts six doors per card with a logbook, and notifications and settings per door in a second tab", () => {
    /** @type {Door[]} */
    const others = Array.from({ length: 6 }, (_, i) => ({ deviceId: `e${i}`, entryId: null, name: `Tor ${i}`, entities: {} }));
    const config = dashboardConfig([first, ...others], texts("de"));
    assert.equal(config.title, "Garage");
    assert.deepEqual(
      config.views.map((v) => v["title"]),
      ["Tore", "Einstellungen"],
    );
    assert.deepEqual(config.views[0]?.["cards"], [
      { type: `custom:${CARD_TYPE}`, devices: ["d1", "e0", "e1", "e2", "e3", "e4"] },
      { type: `custom:${CARD_TYPE}`, devices: ["e5"] },
      {
        type: "logbook",
        title: "Ereignisse",
        hours_to_show: 48,
        target: { entity_id: ["cover.tor_1", "sensor.tor_1_stufe", "light.tor_1_licht"] },
      },
    ]);
    assert.deepEqual(config.views[1]?.["cards"], [
      { type: `custom:${NOTIFY_CARD_TYPE}` },
      { type: "entities", title: "Tor 1: Tor-offen-Alarm", entities: ["number.tor_1_warnung", "number.tor_1_alarm"] },
      { type: "entities", title: "Tor 1: Betriebsdaten", entities: ["sensor.tor_1_zyklen"] },
    ]);
  });

  it("drops the door's name from the row names", () => {
    /** @type {Record<string, EntityState>} */
    const states = {
      "number.tor_1_warnung": s("2", { friendly_name: "Tor 1 Warnung nach" }),
      "number.tor_1_alarm": s("5", { friendly_name: "Alarm nach" }),
    };
    const cards = dashboardConfig([first], texts("de"), states).views[1]?.["cards"];
    assert.deepEqual(/** @type {unknown[]} */ (cards)[1], {
      type: "entities",
      title: "Tor 1: Tor-offen-Alarm",
      entities: [{ entity: "number.tor_1_warnung", name: "Warnung nach" }, "number.tor_1_alarm"],
    });
  });

  it("gives its cards the dashboard's options", () => {
    const options = cardOptions({ type: "custom:garage-door-ble", devices: ["x"], wall: "wood", door_1: { content: "car" } });
    assert.deepEqual(options, { wall: "wood", door_1: { content: "car" } });
    assert.deepEqual(/** @type {unknown[]} */ (dashboardConfig([first], de, {}, options).views[0]?.["cards"])[0], {
      type: `custom:${CARD_TYPE}`,
      wall: "wood",
      door_1: { content: "car" },
      devices: ["d1"],
    });
    assert.deepEqual(cardOptions(undefined), {});
    assert.deepEqual(cardOptions({ type: "x" }), {});
  });

  it("says so when there are no doors", () => {
    assert.deepEqual(dashboardConfig([], en).views[0]?.["cards"], [{ type: "markdown", content: en.noDoors }]);
    assert.deepEqual(dashboardConfig([], en).views[1]?.["cards"], []);
  });
});

describe("shortName", () => {
  it("drops a leading door name", () => {
    assert.equal(shortName("Tor 1 Lüften bis", "Tor 1"), "Lüften bis");
  });

  it("keeps a name that does not start with the door name, or is nothing but it", () => {
    assert.equal(shortName("Tor 10 Lüften bis", "Tor 1"), "Tor 10 Lüften bis");
    assert.equal(shortName("Tor 1", "Tor 1"), "Tor 1");
    assert.equal(shortName(undefined, "Tor 1"), undefined);
  });
});

describe("configForm", () => {
  const form = configForm(de);

  it("offers the integration's devices, several at once", () => {
    assert.deepEqual(form.schema[1], {
      name: "devices",
      selector: { device: { multiple: true, filter: { integration: "garage_door_ble" } } },
    });
  });

  it("has the look in one section and each door in its own, without the easter egg", () => {
    const text = JSON.stringify(form.schema);
    assert.match(text, /"wall_color"/);
    assert.match(text, /"Klinker"/);
    assert.match(text, /"door_6"/);
    assert.doesNotMatch(text, /"door_7"|junk/);
    assert.match(text, /Retro-Kleinwagen/);
  });

  it("names and labels every entry, also sections, as Home Assistant needs a name for its own label", () => {
    /** @param {Record<string, unknown>[]} schema @returns {Record<string, unknown>[]} */
    const all = (schema) => schema.flatMap((entry) => [entry, ...all(/** @type {Record<string, unknown>[]} */ (entry["schema"] ?? []))]);
    for (const t of [de, en]) {
      const { schema, computeLabel } = configForm(t);
      for (const entry of all(schema)) {
        assert.equal(typeof entry["name"], "string", JSON.stringify(entry).slice(0, 80));
        assert.ok(computeLabel({ name: /** @type {string} */ (entry["name"]) }), String(entry["name"]));
      }
    }
    assert.equal(form.computeLabel({ name: "door_2" }), "Tor 2");
  });

  it("leaves out the door picker for the dashboard", () => {
    const names = configForm(de, { devices: false }).schema.map((entry) => entry["name"]);
    assert.deepEqual(names.slice(0, 3), ["title", "look", "door_1"]);
  });

  it("labels the fields", () => {
    assert.equal(form.computeLabel({ name: "top_color" }), "Leiste oben");
    assert.equal(configForm(en).computeLabel({ name: "content" }), "In the garage");
    assert.equal(form.computeLabel({ name: "nonsense" }), undefined);
  });
});

describe("texts", () => {
  it("picks German for any German locale, English otherwise", () => {
    assert.equal(texts("de-AT").title, "Garage");
    assert.equal(texts("de").doorsTab, "Tore");
    assert.equal(texts("fr").doorsTab, "Doors");
    assert.equal(texts(undefined).doorsTab, "Doors");
  });
});

describe("escapeHtml", () => {
  it("escapes all five characters", () => {
    assert.equal(escapeHtml(`&<>"'`), "&#38;&#60;&#62;&#34;&#39;");
  });
});

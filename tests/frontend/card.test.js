// @ts-check
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  CARD_TYPE,
  INTEGRATION_PAGE,
  checkConfig,
  configForm,
  dashboardConfig,
  doorView,
  escapeHtml,
  findDoors,
  renderCard,
  selectDoors,
  shortName,
  texts,
} from "../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js";

/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").RegistryEntity} RegistryEntity */
/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").Door} Door */
/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").EntityState} EntityState */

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
  entity("number.tor_1_warnung", "d1", "warning_after"),
  entity("number.tor_1_alarm", "d1", "alarm_after"),
  entity("sensor.tor_1_zyklen", "d1", "cycles"),
  entity("button.tor_1_lueften", "d1", "ventilation"),
  entity("sensor.tor_10_position", "d10", "position"),
  entity("sensor.tor_2_position", "d2", "position"),
  entity("sensor.tor_2_stufe", "d2", "open_level"),
  entity("number.tor_2_warnung", "d2", "warning_after"),
  entity("sensor.other_position", "d9", "position", "other_integration"),
  entity("sensor.no_device", "", "position"),
]);

const DEVICES = {
  d1: { id: "d1", name: "Tor 1", name_by_user: null },
  d2: { id: "d2", name: "Tor 2", name_by_user: "Tor 2 (links)" },
  d10: { id: "d10", name: "Tor 10" },
};

/**
 * @param {string} state
 * @param {Record<string, unknown>} [attributes]
 * @returns {EntityState}
 */
const s = (state, attributes = {}) => ({ state, attributes });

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
      warning_after: "number.tor_1_warnung",
      alarm_after: "number.tor_1_alarm",
      cycles: "sensor.tor_1_zyklen",
    });
  });

  it("falls back to the device ID without a device entry", () => {
    const [door] = findDoors(Object.fromEntries([entity("sensor.x", "dx", "position")]), {});
    assert.equal(door?.name, "dx");
  });
});

describe("selectDoors", () => {
  /** @type {Door[]} */
  const doors = ["a", "b", "c", "d", "e", "f"].map((id) => ({ deviceId: id, name: id, entities: {} }));

  it("takes the first five without configuration", () => {
    assert.deepEqual(
      selectDoors(doors, undefined).map((door) => door.deviceId),
      ["a", "b", "c", "d", "e"],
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
  const [door1, door2] = findDoors(ENTITIES, DEVICES);
  assert.ok(door1 && door2);

  /** @type {[string, Record<string, EntityState>, string, number | null][]} */
  const cases = [
    ["closed by position", { "cover.tor_1": s("closed", { current_position: 0 }) }, "closed", 0],
    ["open", { "cover.tor_1": s("open", { current_position: 100 }) }, "open", 100],
    ["opening", { "cover.tor_1": s("opening", { current_position: 40 }) }, "opening", 40],
    ["closing", { "cover.tor_1": s("closing", { current_position: 40 }) }, "closing", 40],
    [
      "moving, direction unknown",
      { "cover.tor_1": s("open", { current_position: 40 }), "binary_sensor.tor_1_fahrt": s("on") },
      "moving",
      40,
    ],
    [
      "ventilating",
      { "cover.tor_1": s("open", { current_position: 11 }), "sensor.tor_1_stufe": s("ventilating") },
      "ventilating",
      11,
    ],
    ["position from the sensor", { "cover.tor_1": s("unknown"), "sensor.tor_1_position": s("55") }, "open", 55],
    ["closed by state without position", { "cover.tor_1": s("closed") }, "closed", null],
    ["nothing known", { "cover.tor_1": s("unknown"), "sensor.tor_1_position": s("unknown") }, "unknown", null],
    ["empty position", { "sensor.tor_1_position": s("") }, "unknown", null],
  ];
  for (const [name, states, symbol, position] of cases) {
    it(`shows ${name}`, () => {
      const view = doorView(door1, states);
      assert.equal(view.symbol, symbol);
      assert.equal(view.position, position);
    });
  }

  it("offers to acknowledge a warning or an alarm, nothing else", () => {
    for (const [level, offered] of /** @type {const} */ ([
      ["warning", true],
      ["alarm", true],
      ["open", false],
      ["closed", false],
      ["unknown", false],
    ])) {
      const view = doorView(door1, { "sensor.tor_1_stufe": s(level) });
      assert.equal(view.acknowledge, offered ? "button.tor_1_quittieren" : null, level);
    }
  });

  it("does not offer an unavailable acknowledge button", () => {
    const states = { "sensor.tor_1_stufe": s("alarm"), "button.tor_1_quittieren": s("unavailable") };
    assert.equal(doorView(door1, states).acknowledge, null);
  });

  it("knows the light only when it has a state", () => {
    assert.equal(doorView(door1, { "light.tor_1_licht": s("on") }).light, "on");
    assert.equal(doorView(door1, { "light.tor_1_licht": s("off") }).light, "off");
    assert.equal(doorView(door1, { "light.tor_1_licht": s("unknown") }).light, null);
  });

  it("tells a sensors-only door apart and opens the position on click", () => {
    const view = doorView(door2, { "sensor.tor_2_position": s("0"), "sensor.tor_2_stufe": s("closed") });
    assert.equal(view.paired, false);
    assert.equal(view.moreInfo, "sensor.tor_2_position");
    assert.equal(view.level, "closed");
    assert.equal(doorView(door1, {}).paired, true);
    assert.equal(doorView(door1, {}).moreInfo, "cover.tor_1");
  });
});

describe("renderCard", () => {
  const en = texts("en");

  it("escapes names and shows level, light, acknowledge and the pairing hint", () => {
    const html = renderCard(
      [
        {
          name: "<Tor & 1>",
          symbol: "open",
          position: 99.6,
          light: "on",
          level: "alarm",
          acknowledge: "button.ack",
          paired: false,
          moreInfo: "sensor.p",
        },
      ],
      en,
    );
    assert.match(html, /&#60;Tor &#38; 1&#62;/);
    assert.doesNotMatch(html, /<Tor/);
    assert.match(html, /Open · 100 %/);
    assert.match(html, />Alarm</);
    assert.match(html, /mdi:lightbulb-on/);
    assert.match(html, /data-acknowledge="button.ack"/);
    assert.ok(html.includes(`href="${INTEGRATION_PAGE}"`));
  });

  it("leaves out what is not there", () => {
    const html = renderCard(
      [
        {
          name: "Tor",
          symbol: "unknown",
          position: null,
          light: null,
          level: null,
          acknowledge: null,
          paired: true,
          moreInfo: null,
        },
      ],
      texts("de-DE"),
    );
    assert.match(html, />Unbekannt</);
    assert.doesNotMatch(html, /class="(level|light|ack|pair)"/);
    assert.match(html, /disabled/);
  });

  it("drops the door's name from the row names", () => {
    const [door] = findDoors(ENTITIES, DEVICES);
    assert.ok(door);
    /** @type {Record<string, EntityState>} */
    const states = {
      "number.tor_1_warnung": { state: "2", attributes: { friendly_name: "Tor 1 Warnung nach" } },
      "number.tor_1_alarm": { state: "5", attributes: { friendly_name: "Alarm nach" } },
    };
    const cards = dashboardConfig([door], texts("de"), states).views[0]?.["cards"];
    assert.deepEqual(/** @type {unknown[]} */ (cards)[1], {
      type: "entities",
      title: "Tor 1: Tor-offen-Alarm",
      entities: [{ entity: "number.tor_1_warnung", name: "Warnung nach" }, "number.tor_1_alarm"],
    });
  });

  it("says so when there are no doors", () => {
    assert.match(renderCard([], en), /No garage doors/);
  });
});

describe("checkConfig", () => {
  it("accepts no devices or a list of up to five", () => {
    assert.deepEqual(checkConfig({ type: "x" }), { type: "x" });
    assert.deepEqual(checkConfig({ type: "x", devices: ["a"] }), { type: "x", devices: ["a"] });
  });

  for (const bad of [null, "x", {}, { type: "x", devices: "a" }, { type: "x", devices: [1] }]) {
    it(`rejects ${JSON.stringify(bad)}`, () => assert.throws(() => checkConfig(bad)));
  }

  it("rejects more than five devices", () => {
    assert.throws(() => checkConfig({ type: "x", devices: ["1", "2", "3", "4", "5", "6"] }), /at most 5/);
  });
});

describe("dashboardConfig", () => {
  it("puts five doors per card, then settings and operating data per door", () => {
    const [first] = findDoors(ENTITIES, DEVICES);
    assert.ok(first);
    /** @type {Door[]} */
    const others = Array.from({ length: 5 }, (_, i) => ({ deviceId: `e${i}`, name: `Tor ${i}`, entities: {} }));
    const doors = [first, ...others];
    const config = dashboardConfig(doors, texts("de"));
    const cards = config.views[0]?.["cards"];
    assert.deepEqual(cards, [
      { type: `custom:${CARD_TYPE}`, devices: ["d1", "e0", "e1", "e2", "e3"] },
      { type: `custom:${CARD_TYPE}`, devices: ["e4"] },
      { type: "entities", title: "Tor 1: Tor-offen-Alarm", entities: ["number.tor_1_warnung", "number.tor_1_alarm"] },
      { type: "entities", title: "Tor 1: Betriebsdaten", entities: ["sensor.tor_1_zyklen"] },
    ]);
    assert.equal(config.title, "Garagentore");
  });

  it("says so when there are no doors", () => {
    assert.deepEqual(dashboardConfig([], texts("en")).views[0]?.["cards"], [
      { type: "markdown", content: texts("en").noDoors },
    ]);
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
  it("offers the integration's devices, several at once", () => {
    const [field] = configForm().schema;
    assert.deepEqual(field, {
      name: "devices",
      selector: { device: { multiple: true, filter: { integration: "garage_door_ble" } } },
    });
  });
});

describe("escapeHtml", () => {
  it("escapes all five characters", () => {
    assert.equal(escapeHtml(`&<>"'`), "&#38;&#60;&#62;&#34;&#39;");
  });
});

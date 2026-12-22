// @ts-check
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { texts } from "../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js";
import {
  AUTOMATION_ID,
  BLUEPRINT_PATH,
  automationConfig,
  automationOf,
  errorText,
  inputProblem,
  inputsOf,
  installMessage,
  dashboardState,
  isGarageDashboard,
  newDashboard,
  notifyForm,
  renderNotify,
  savedAutomation,
  statusText,
  telegramChats,
} from "../../custom_components/garage_door_ble/frontend/garage-door-notify.js";

/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-notify.js").NotifyModel} NotifyModel */

const en = texts("en").notify;
const de = texts("de").notify;
const NOW = Date.parse("2026-12-14T12:00:00Z");
const DOORS = ["event.tor_1_meldung", "event.tor_2_meldung"];

/**
 * @param {Partial<NotifyModel>} [changes]
 * @returns {NotifyModel}
 */
function model(changes = {}) {
  return {
    t: de,
    admin: true,
    automation: null,
    setup: { blueprint: "current", dashboard: "present", saved: "none" },
    problem: null,
    busy: false,
    message: null,
    now: NOW,
    ...changes,
  };
}

describe("inputsOf", () => {
  it("starts with all doors and nobody to notify", () => {
    assert.deepEqual(inputsOf(null, DOORS), { doors: DOORS, mobile_devices: [], telegram_chat: "" });
    assert.deepEqual(inputsOf({ use_blueprint: "broken" }, DOORS).doors, DOORS);
  });

  it("reads the saved automation, texts only when set", () => {
    const config = {
      use_blueprint: {
        path: BLUEPRINT_PATH,
        input: { doors: ["event.tor_2_meldung", 3], mobile_devices: ["phone"], telegram_chat: 4711, text_alarm: "Alarm!", text_hint: "" },
      },
    };
    assert.deepEqual(inputsOf(config, DOORS), {
      doors: ["event.tor_2_meldung"],
      mobile_devices: ["phone"],
      telegram_chat: "4711",
      text_alarm: "Alarm!",
    });
    assert.deepEqual(inputsOf({ use_blueprint: { input: {} } }, DOORS), { doors: [], mobile_devices: [], telegram_chat: "" });
  });
});

describe("inputProblem", () => {
  it("needs a door and a recipient", () => {
    assert.equal(inputProblem({ doors: [], mobile_devices: ["p"], telegram_chat: "" }), "doors");
    assert.equal(inputProblem({ doors: DOORS, mobile_devices: [], telegram_chat: "  " }), "recipient");
    assert.equal(inputProblem({ doors: DOORS, mobile_devices: ["p"], telegram_chat: "" }), null);
    assert.equal(inputProblem({ doors: DOORS, mobile_devices: [], telegram_chat: "4711" }), null);
  });
});

describe("automationConfig", () => {
  it("uses the installed blueprint and leaves out empty texts for its defaults", () => {
    const input = { doors: DOORS, mobile_devices: ["p"], telegram_chat: " 4711 ", text_alarm: " Alarm! ", text_hint: " " };
    assert.deepEqual(automationConfig(input, de), {
      alias: de.alias,
      description: de.description,
      use_blueprint: {
        path: BLUEPRINT_PATH,
        input: { doors: DOORS, mobile_devices: ["p"], telegram_chat: "4711", text_alarm: "Alarm!" },
      },
    });
  });

  it("keeps the name and description given in the editor", () => {
    const config = automationConfig({ doors: DOORS, mobile_devices: [], telegram_chat: "1" }, en, {
      alias: "Mine",
      description: "My text",
    });
    assert.equal(config["alias"], "Mine");
    assert.equal(config["description"], "My text");
  });

  it("keeps what the form does not manage", () => {
    const existing = { id: AUTOMATION_ID, alias: "Mine", mode: "queued", use_blueprint: { path: BLUEPRINT_PATH, input: {} } };
    const config = automationConfig({ doors: DOORS, mobile_devices: [], telegram_chat: "1" }, en, existing);
    assert.equal(config["mode"], "queued");
    assert.equal(config["id"], AUTOMATION_ID);
    assert.deepEqual(config["use_blueprint"], { path: BLUEPRINT_PATH, input: { doors: DOORS, mobile_devices: [], telegram_chat: "1" } });
  });

  it("keeps inputs a changed blueprint added and drops a text the user cleared", () => {
    const existing = { use_blueprint: { path: BLUEPRINT_PATH, input: { quiet_hours: "22:00", text_alarm: "Old", doors: ["x"] } } };
    const config = automationConfig({ doors: DOORS, mobile_devices: [], telegram_chat: "1", text_alarm: " " }, en, existing);
    assert.deepEqual(config["use_blueprint"], {
      path: BLUEPRINT_PATH,
      input: { quiet_hours: "22:00", doors: DOORS, mobile_devices: [], telegram_chat: "1" },
    });
  });
});

describe("installMessage", () => {
  it("confirms only an installed blueprint", () => {
    assert.equal(installMessage({ status: "current" }, de), de.created);
    assert.equal(installMessage({ status: "modified" }, de), de.kept);
    assert.equal(installMessage({ status: "missing" }, en), en.failed("missing"));
    assert.equal(installMessage(null, en), en.failed("undefined"));
  });
});

describe("automationOf", () => {
  it("finds the automation by its id", () => {
    const states = {
      "automation.other": { state: "on", attributes: { id: "other" } },
      "sensor.x": { state: "1", attributes: { id: AUTOMATION_ID } },
      "automation.garagentore": { state: "on", attributes: { id: AUTOMATION_ID, last_triggered: "2026-12-14T11:55:00Z" } },
    };
    assert.deepEqual(automationOf(states), { entityId: "automation.garagentore", on: true, lastTriggered: NOW - 300000 });
  });

  it("knows a switched-off or never-triggered one, and none", () => {
    assert.deepEqual(automationOf({ "automation.a": { state: "off", attributes: { id: AUTOMATION_ID, last_triggered: null } } }), {
      entityId: "automation.a",
      on: false,
      lastTriggered: null,
    });
    assert.equal(automationOf({}), null);
  });
});

describe("dashboard", () => {
  it("recognises the strategy's dashboard", () => {
    assert.equal(isGarageDashboard({ strategy: { type: "custom:garage-door-ble" } }), true);
    assert.equal(isGarageDashboard({ strategy: { type: "custom:other" } }), false);
    assert.equal(isGarageDashboard({ views: [] }), false);
    assert.equal(isGarageDashboard(null), false);
  });

  it("is missing only when every dashboard could be read", () => {
    /** @type {PromiseSettledResult<unknown>} */
    const garage = { status: "fulfilled", value: { strategy: { type: "custom:garage-door-ble" } } };
    /** @type {PromiseSettledResult<unknown>} */
    const other = { status: "fulfilled", value: { views: [] } };
    /** @type {PromiseSettledResult<unknown>} */
    const failed = { status: "rejected", reason: new Error("x") };
    assert.equal(dashboardState([other, garage]), "present");
    assert.equal(dashboardState([failed, garage]), "present");
    assert.equal(dashboardState([other]), "missing");
    assert.equal(dashboardState([]), "missing");
    assert.equal(dashboardState([other, failed]), "unknown");
  });

  it("creates it at a free URL with the strategy", () => {
    const [create, save] = newDashboard(["lovelace", "garage-doors", "garage-doors-2"], "Garage");
    assert.deepEqual(create, {
      type: "lovelace/dashboards/create",
      url_path: "garage-doors-3",
      title: "Garage",
      icon: "mdi:garage",
      show_in_sidebar: true,
      require_admin: false,
      mode: "storage",
    });
    assert.deepEqual(save, {
      type: "lovelace/config/save",
      url_path: "garage-doors-3",
      config: { strategy: { type: "custom:garage-door-ble" } },
    });
    assert.equal(newDashboard([], "Garage")[0]["url_path"], "garage-doors");
  });
});

describe("notifyForm", () => {
  it("edits the blueprint's inputs, texts folded away", () => {
    const form = notifyForm(de, []);
    assert.deepEqual(
      form.schema.map((field) => field["name"]),
      ["doors", "mobile_devices", "telegram_chat", "texts"],
    );
    const texts = /** @type {{ schema: { name: string }[] }} */ (form.schema[3]);
    assert.deepEqual(
      texts.schema.map((field) => field.name),
      ["text_hint", "text_warning", "text_alarm", "text_closed", "text_not_closed"],
    );
    assert.equal(form.computeLabel({ name: "doors" }), "Tore");
    assert.equal(form.computeHelper({ name: "texts" }), de.textsHelp);
    assert.equal(form.computeHelper({ name: "telegram_chat" }), de.help.telegram_chat);
    assert.equal(form.computeHelper({ name: "doors" }), undefined);
  });
});

describe("telegramChats", () => {
  const chat = (/** @type {unknown} */ unique_id, /** @type {unknown} */ title) => ({ subentry_type: "allowed_chat_ids", unique_id, title });

  it("offers each allowed chat once, by name", () => {
    assert.deepEqual(telegramChats([chat("1", "Anna"), chat("-2", "Family"), chat("1", "Anna"), chat("3", "")]), [
      { value: "1", label: "Anna" },
      { value: "-2", label: "Family" },
      { value: "3", label: "3" },
    ]);
  });

  it("ignores everything else", () => {
    assert.deepEqual(telegramChats([null, chat(null, "x"), chat("", "x"), { subentry_type: "other", unique_id: "4", title: "x" }]), []);
  });

  it("is a dropdown that also takes another ID; without chats a text field", () => {
    const selector = (/** @type {import("../../custom_components/garage_door_ble/frontend/garage-door-notify.js").ChatOption[]} */ chats) =>
      notifyForm(de, chats).schema.find((field) => field["name"] === "telegram_chat")?.["selector"];
    const options = [{ value: "1", label: "Anna" }];
    assert.deepEqual(selector(options), { select: { options, mode: "dropdown", custom_value: true } });
    assert.deepEqual(selector([]), { text: {} });
  });
});

describe("statusText", () => {
  it("tells everyone whether notifications are on", () => {
    assert.equal(statusText(model()), "Noch nicht eingerichtet.");
    assert.equal(statusText(model({ admin: false })), "Noch nicht eingerichtet. Ein Administrator kann sie hier einrichten.");
    const automation = { entityId: "automation.a", on: true, lastTriggered: NOW - 125000 };
    assert.equal(statusText(model({ automation })), "Aktiv · zuletzt ausgelöst vor 2 min");
    assert.equal(statusText(model({ automation: { ...automation, lastTriggered: NOW + 5000 } })), "Aktiv · zuletzt ausgelöst vor 0 min");
    assert.equal(statusText(model({ automation: { ...automation, lastTriggered: null } })), "Aktiv · noch nie ausgelöst");
    assert.equal(statusText(model({ automation: { ...automation, on: false } })), "Ausgeschaltet");
  });
});

describe("renderNotify", () => {
  it("shows only the status to users", () => {
    const parts = renderNotify(model({ admin: false }));
    assert.match(parts.status, /Noch nicht eingerichtet/);
    assert.deepEqual([parts.setup, parts.actions, parts.showForm], ["", "", false]);
  });

  it("offers to create what is missing", () => {
    const parts = renderNotify(model({ setup: { blueprint: "missing", dashboard: "missing", saved: "none" } }));
    assert.match(parts.setup, /Blueprint<\/span><span class="state">fehlt<\/span><button data-create="blueprint">Anlegen/);
    assert.match(parts.setup, /Garage-Dashboard<\/span><span class="state">fehlt<\/span><button data-create="dashboard">/);
    // without the blueprint the automation cannot be saved
    assert.match(parts.actions, /<button class="primary" data-save disabled>Einrichten/);
    assert.doesNotMatch(parts.actions, /automation\/edit/);
  });

  it("shows what is there, and while loading neither form nor buttons", () => {
    const ready = renderNotify(model({ setup: { blueprint: "modified", dashboard: "present", saved: "none" } }));
    assert.match(ready.setup, /von dir geändert/);
    assert.match(ready.setup, /vorhanden/);
    assert.doesNotMatch(ready.setup, /data-create/);
    assert.match(ready.actions, /data-save>Einrichten/);
    assert.equal(ready.showForm, true);

    const loading = renderNotify(model({ setup: { blueprint: "loading", dashboard: "loading", saved: "loading" } }));
    assert.equal((loading.setup.match(/lädt/g) ?? []).length, 2);
    assert.match(loading.actions, /data-save disabled/);
    assert.equal(loading.showForm, false);

    const unknown = renderNotify(model({ setup: { blueprint: "unknown", dashboard: "unknown", saved: "none" } }));
    assert.equal((unknown.setup.match(/unbekannt/g) ?? []).length, 2);
  });

  it("saves an existing automation, links to its editor, and tells what went wrong", () => {
    const automation = { entityId: "automation.a", on: true, lastTriggered: null };
    const parts = renderNotify(model({ automation, problem: "recipient", message: "Fehlgeschlagen: <nein>" }));
    assert.match(parts.actions, /Ein Handy wählen/);
    assert.match(parts.actions, /data-save disabled>Speichern/);
    assert.match(parts.actions, new RegExp(`href="/config/automation/edit/${AUTOMATION_ID}"`));
    assert.match(parts.actions, /Fehlgeschlagen: &#60;nein&#62;/);

    const saved = renderNotify(model({ setup: { blueprint: "current", dashboard: "present", saved: {} }, busy: true }));
    assert.match(saved.actions, /data-save disabled>Speichern/);
    assert.match(saved.setup, /^<div class="setup"><h3>Einrichtung<\/h3>/);
  });
});

describe("savedAutomation", () => {
  it("takes only a 404 as no automation yet; anything else must not let the defaults overwrite it", () => {
    const ours = { alias: "a", use_blueprint: { path: BLUEPRINT_PATH, input: {} } };
    assert.deepEqual(savedAutomation({ status: "fulfilled", value: ours }), ours);
    assert.equal(savedAutomation({ status: "rejected", reason: { error: "Response error: 404", status_code: 404 } }), "none");
    assert.equal(savedAutomation({ status: "rejected", reason: { error: "Response error: 500", status_code: 500 } }), "unreadable");
    assert.equal(savedAutomation({ status: "rejected", reason: { error: "Request error" } }), "unreadable");
    assert.equal(savedAutomation({ status: "rejected", reason: new Error("offline") }), "unreadable");
    assert.equal(savedAutomation({ status: "fulfilled", value: "not json" }), "unreadable");
  });

  it("does not take over another automation that has the card's id", () => {
    assert.equal(savedAutomation({ status: "fulfilled", value: { alias: "a", triggers: [] } }), "foreign");
    const other = { use_blueprint: { path: "someone/else.yaml", input: {} } };
    assert.equal(savedAutomation({ status: "fulfilled", value: other }), "foreign");
    const parts = renderNotify(model({ setup: { blueprint: "current", dashboard: "present", saved: "foreign" } }));
    assert.equal(parts.showForm, false);
    assert.match(parts.actions, /data-save disabled/);
    assert.match(parts.actions, /andere Automation, nicht aus dem Blueprint/);
    assert.match(parts.actions, new RegExp(`href="/config/automation/edit/${AUTOMATION_ID}"`));
  });

  it("shows no form and saves nothing after a failed read", () => {
    const parts = renderNotify(model({ setup: { blueprint: "current", dashboard: "present", saved: "unreadable" } }));
    assert.equal(parts.showForm, false);
    assert.match(parts.actions, /data-save disabled/);
    assert.match(parts.actions, /ließen sich nicht lesen/);
  });
});

describe("errorText", () => {
  it("takes the message of what Home Assistant rejects with", () => {
    assert.equal(errorText({ message: "Unauthorized" }), "Unauthorized");
    assert.equal(errorText(new Error("boom")), "boom");
    assert.equal(errorText({ code: 404 }), "[object Object]");
    assert.equal(errorText("plain"), "plain");
  });
});

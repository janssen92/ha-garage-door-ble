// @ts-check
/**
 * Lovelace card `custom:garage-door-ble-notify-card`: sets up the open-door notifications without YAML.
 *
 * The notifications are an automation from the blueprint the integration ships (blueprint.py). For everyone the card
 * shows whether they are set up; an admin also sees what is missing (blueprint, garage dashboard) with a button
 * each, and edits who gets the notifications. Saving writes the automation over Home Assistant's config API, the
 * same as its automation editor; the automation stays editable there.
 * As in the door card, everything that decides is a pure function; the element at the end is thin glue.
 */

import { PLATFORM, STRATEGY_TYPE, escapeHtml, findDoors, texts } from "./garage-door-common.js";

export const NOTIFY_CARD_TYPE = "garage-door-ble-notify-card";
/** The id of the automation the card writes; the automation editor's URL uses it too. */
export const AUTOMATION_ID = "garage_door_ble_tor_offen";
/** Relative to `blueprints/automation/`, where the integration installs it. */
export const BLUEPRINT_PATH = "garage_door_ble/tor_offen.yaml";
export const DASHBOARD_PATH = "garage-doors";

/** @typedef {"text_hint" | "text_warning" | "text_alarm" | "text_closed" | "text_not_closed"} TextInput */
/** @type {readonly TextInput[]} */
const TEXT_INPUTS = ["text_hint", "text_warning", "text_alarm", "text_closed", "text_not_closed"];

/**
 * The blueprint's inputs, as the form edits them.
 * @typedef {{ doors: string[], mobile_devices: string[], telegram_chat: string } & Partial<Record<TextInput, string>>} NotifyInput
 */

/** @typedef {import("./garage-door-common.js").Texts["notify"]} NotifyTexts */
/** @typedef {import("./garage-door-ble-card.js").EntityState} EntityState */
/** @typedef {"current" | "missing" | "modified"} BlueprintStatus */

/**
 * What the card found out about the setup; `undefined` while loading, `null` when it cannot be known (no admin,
 * failed request). `config`: the automation's configuration, `null` when there is none yet, `"failed"` when reading
 * it failed: then nothing may be saved, it would overwrite the automation with the defaults.
 * @typedef {{
 *   blueprint: BlueprintStatus | null | undefined,
 *   dashboard: boolean | null | undefined,
 *   config: Record<string, unknown> | null | undefined | "failed",
 * }} Setup
 */

/** @typedef {{ entityId: string, on: boolean, lastTriggered: number | null }} AutomationState */

/**
 * @param {unknown} value
 * @returns {string[]}
 */
function strings(value) {
  return Array.isArray(value) ? value.filter((item) => typeof item === "string") : [];
}

/**
 * @param {unknown} value
 * @returns {Record<string, unknown> | null}
 */
function record(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? /** @type {Record<string, unknown>} */ (value)
    : null;
}

/**
 * The form's data from the saved automation; without one, all doors and nobody to notify yet.
 * @param {unknown} config the automation's configuration, or null
 * @param {string[]} doors the doors' open-alarm event entities
 * @returns {NotifyInput}
 */
export function inputsOf(config, doors) {
  const input = record(record(record(config)?.["use_blueprint"])?.["input"]);
  if (!input) return { doors, mobile_devices: [], telegram_chat: "" };
  /** @type {NotifyInput} */
  const result = {
    doors: strings(input["doors"]),
    mobile_devices: strings(input["mobile_devices"]),
    telegram_chat: String(input["telegram_chat"] ?? ""),
  };
  for (const name of TEXT_INPUTS) {
    const text = input[name];
    if (typeof text === "string" && text) result[name] = text;
  }
  return result;
}

/**
 * What keeps the form from being saved, or null.
 * @param {NotifyInput} input
 * @returns {"doors" | "recipient" | null}
 */
export function inputProblem(input) {
  if (!input.doors.length) return "doors";
  if (!input.mobile_devices.length && !input.telegram_chat.trim()) return "recipient";
  return null;
}

/**
 * The automation to save. Empty texts are left out, so the blueprint's defaults apply; name and description the
 * user gave it in the editor are kept.
 * @param {NotifyInput} input
 * @param {NotifyTexts} t
 * @param {Record<string, unknown> | null} [existing]
 * @returns {Record<string, unknown>}
 */
export function automationConfig(input, t, existing = null) {
  /** @type {Record<string, unknown>} */
  const blueprintInput = {
    doors: input.doors,
    mobile_devices: input.mobile_devices,
    telegram_chat: input.telegram_chat.trim(),
  };
  for (const name of TEXT_INPUTS) {
    const text = input[name]?.trim();
    if (text) blueprintInput[name] = text;
  }
  return {
    alias: existing?.["alias"] ?? t.alias,
    description: existing?.["description"] ?? t.description,
    use_blueprint: { path: BLUEPRINT_PATH, input: blueprintInput },
  };
}

/**
 * The automation's state, found by its id among the states (every user can see it).
 * @param {Record<string, EntityState>} states
 * @returns {AutomationState | null}
 */
export function automationOf(states) {
  for (const [entityId, state] of Object.entries(states)) {
    if (!entityId.startsWith("automation.") || state.attributes["id"] !== AUTOMATION_ID) continue;
    const last = state.attributes["last_triggered"];
    const time = typeof last === "string" ? Date.parse(last) : Number.NaN;
    return { entityId, on: state.state === "on", lastTriggered: Number.isNaN(time) ? null : time };
  }
  return null;
}

/**
 * The automation's configuration from the config API's answer: only a 404 means there is none yet.
 * (Home Assistant's `callApi` rejects with `{ status_code }`.)
 * @param {PromiseSettledResult<unknown>} result
 * @returns {Record<string, unknown> | null | "failed"}
 */
export function automationResult(result) {
  if (result.status === "fulfilled") return record(result.value) ?? "failed";
  return record(result.reason)?.["status_code"] === 404 ? null : "failed";
}

/**
 * Whether a dashboard's configuration is the one the integration's strategy builds.
 * @param {unknown} config
 * @returns {boolean}
 */
export function isGarageDashboard(config) {
  return record(record(config)?.["strategy"])?.["type"] === `custom:${STRATEGY_TYPE}`;
}

/**
 * The messages that create the garage dashboard, at a URL that is still free.
 * @param {string[]} taken the URL paths of the existing dashboards
 * @param {string} title
 * @returns {[Record<string, unknown>, Record<string, unknown>]}
 */
export function newDashboard(taken, title) {
  let path = DASHBOARD_PATH;
  for (let n = 2; taken.includes(path); n++) path = `${DASHBOARD_PATH}-${n}`;
  return [
    {
      type: "lovelace/dashboards/create",
      url_path: path,
      title,
      icon: "mdi:garage",
      show_in_sidebar: true,
      require_admin: false,
      mode: "storage",
    },
    { type: "lovelace/config/save", url_path: path, config: { strategy: { type: `custom:${STRATEGY_TYPE}` } } },
  ];
}

/**
 * The form for the blueprint's inputs (Home Assistant's ha-form).
 * @param {NotifyTexts} t
 * @returns {{
 *   schema: Record<string, unknown>[],
 *   computeLabel: (field: { name: string }) => string | undefined,
 *   computeHelper: (field: { name: string }) => string | undefined,
 * }}
 */
export function notifyForm(t) {
  return {
    schema: [
      {
        name: "doors",
        required: true,
        selector: { entity: { multiple: true, filter: { integration: PLATFORM, domain: "event" } } },
      },
      { name: "mobile_devices", selector: { device: { multiple: true, filter: { integration: "mobile_app" } } } },
      { name: "telegram_chat", selector: { text: {} } },
      {
        type: "expandable",
        name: "texts",
        flatten: true,
        title: t.form.texts,
        schema: TEXT_INPUTS.map((name) => ({ name, selector: { text: {} } })),
      },
    ],
    computeLabel: (field) => /** @type {Record<string, string>} */ (t.form)[field.name],
    computeHelper: (field) => (field.name === "texts" ? t.textsHelp : /** @type {Record<string, string>} */ (t.help)[field.name]),
  };
}

/**
 * @typedef {{
 *   t: NotifyTexts,
 *   admin: boolean,
 *   automation: AutomationState | null,
 *   setup: Setup,
 *   problem: "doors" | "recipient" | null,
 *   busy: boolean,
 *   message: string | null,
 *   now: number,
 * }} NotifyModel
 */

/**
 * The status line, for everyone.
 * @param {NotifyModel} model
 * @returns {string}
 */
export function statusText(model) {
  const { t, automation, now } = model;
  if (!automation) return model.admin ? t.notSetUp : `${t.notSetUp} ${t.askAdmin}`;
  if (!automation.on) return t.off;
  if (automation.lastTriggered === null) return `${t.active} · ${t.never}`;
  return `${t.active} · ${t.lastTriggered(Math.max(0, Math.round((now - automation.lastTriggered) / 60000)))}`;
}

/**
 * The card's parts around the form: status, the setup list (admins), and the actions under the form.
 * @param {NotifyModel} model
 * @returns {{ status: string, setup: string, actions: string, showForm: boolean }}
 */
export function renderNotify(model) {
  const { t, setup, busy } = model;
  const status = `<div class="status">${escapeHtml(statusText(model))}</div>`;
  if (!model.admin) return { status, setup: "", actions: "", showForm: false };
  /** @param {string} label @param {string} state @param {string | null} button */
  const row = (label, state, button) =>
    `<div class="row"><span class="label">${label}</span><span class="state">${state}</span>${
      button ? `<button data-create="${button}"${busy ? " disabled" : ""}>${t.create}</button>` : ""
    }</div>`;
  const blueprint =
    setup.blueprint === undefined ? t.loading : setup.blueprint === null ? t.unknown : t.blueprintStatus[setup.blueprint];
  const dashboard =
    setup.dashboard === undefined ? t.loading : setup.dashboard === null ? t.unknown : setup.dashboard ? t.present : t.missing;
  const rows = [
    row(t.blueprint, blueprint, setup.blueprint === "missing" ? "blueprint" : null),
    row(t.dashboard, dashboard, setup.dashboard === false ? "dashboard" : null),
  ].join("");
  const loading = setup.config === undefined;
  const failed = setup.config === "failed";
  const exists = Boolean(model.automation || setup.config);
  const blocked = busy || loading || failed || model.problem || setup.blueprint === "missing";
  const save = `<button class="primary" data-save${blocked ? " disabled" : ""}>${
    exists ? t.save : t.setUp
  }</button>`;
  const editor = exists ? `<a href="/config/automation/edit/${AUTOMATION_ID}">${t.openEditor}</a>` : "";
  const problem = failed
    ? `<div class="problem">${t.readFailed}</div>`
    : model.problem
      ? `<div class="problem">${t.problem[model.problem]}</div>`
      : "";
  const message = model.message ? `<div class="message">${escapeHtml(model.message)}</div>` : "";
  return {
    status,
    setup: `<div class="setup"><h3>${t.setup}</h3>${rows}</div>`,
    actions: `${problem}<div class="actions">${editor}${save}</div>${message}`,
    showForm: !loading && !failed,
  };
}

/**
 * The error text of a failed request (Home Assistant rejects with `{ message }` or an Error).
 * @param {unknown} error
 * @returns {string}
 */
export function errorText(error) {
  const message = record(error)?.["message"] ?? (error instanceof Error ? error.message : undefined);
  return typeof message === "string" && message ? message : String(error);
}

// The custom element: thin glue, checked in a browser by the Playwright tests (tests/e2e).
/* node:coverage disable */
const STYLE = `
  ha-card { display: block; padding: 16px; }
  h2 { margin: 0 0 8px; font-size: 20px; font-weight: 500; }
  h3 { margin: 16px 0 4px; font-size: 15px; font-weight: 500; }
  .status { color: var(--secondary-text-color); }
  .row { display: flex; align-items: center; gap: 8px; min-height: 36px; }
  .row .label { flex: 1; }
  .row .state { color: var(--secondary-text-color); }
  .form { margin-top: 16px; }
  .actions { display: flex; justify-content: flex-end; align-items: center; gap: 16px; margin-top: 12px; }
  .actions a { color: var(--primary-color); margin-right: auto; }
  .problem { color: var(--warning-color, #f0a030); margin-top: 8px; }
  .message { margin-top: 8px; color: var(--secondary-text-color); }
  button { font: inherit; border: none; border-radius: 18px; padding: 6px 16px; cursor: pointer;
    background: var(--input-fill-color, rgba(127, 127, 127, .18)); color: var(--primary-text-color); }
  button.primary { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  button:disabled { opacity: .5; cursor: default; }
  [hidden] { display: none !important; }
`;

/**
 * The parts of Home Assistant's frontend object this card uses.
 * @typedef {import("./garage-door-ble-card.js").Hass & {
 *   callApi: (method: "GET" | "POST" | "DELETE", path: string, data?: Record<string, unknown>) => Promise<unknown>,
 * }} NotifyHass
 */

/** Defines the element; the door card's module calls it after its own, so the door card comes first in the picker. */
export function defineNotify() {
  class GarageDoorBleNotifyCard extends HTMLElement {
    constructor() {
      super();
      /** @type {NotifyHass | undefined} */
      this._hass = undefined;
      /** @type {Setup} */
      this._setup = { blueprint: undefined, dashboard: undefined, config: undefined };
      /** @type {NotifyInput | null} */
      this._input = null;
      this._loading = false;
      this._busy = false;
      /** @type {string | null} */
      this._message = null;
      /** @type {(HTMLElement & Record<string, unknown>) | null} */
      this._form = null;
    }

    setConfig() {}

    /** @param {NotifyHass} hass */
    set hass(hass) {
      const first = !this._hass;
      this._hass = hass;
      if (first && hass.user?.is_admin) void this._load();
      this._render();
    }

    getCardSize() {
      return 6;
    }

    static getStubConfig() {
      return {};
    }

    get _t() {
      return texts(this._hass?.language).notify;
    }

    /** The open-alarm event entities of all doors. */
    _doors() {
      const hass = /** @type {NotifyHass} */ (this._hass);
      return findDoors(hass.entities, hass.devices).flatMap((door) => door.entities.open_alarm ?? []);
    }

    async _load() {
      const hass = /** @type {NotifyHass} */ (this._hass);
      this._loading = true;
      const [blueprint, dashboard, config] = await Promise.allSettled([
        hass.callWS({ type: `${PLATFORM}/blueprint` }),
        this._findDashboard(),
        hass.callApi("GET", `config/automation/config/${AUTOMATION_ID}`),
      ]);
      const status = blueprint.status === "fulfilled" ? record(blueprint.value)?.["status"] : null;
      this._setup = {
        blueprint: status === "current" || status === "missing" || status === "modified" ? status : null,
        dashboard: dashboard.status === "fulfilled" ? dashboard.value : null,
        config: automationResult(config),
      };
      // Not from defaults after a failed read: the next load must still get the saved values.
      if (this._setup.config !== "failed") this._input ??= inputsOf(this._setup.config, this._doors());
      this._loading = false;
      this._render();
    }

    /** @returns {Promise<boolean>} */
    async _findDashboard() {
      const hass = /** @type {NotifyHass} */ (this._hass);
      const dashboards = /** @type {{ url_path: string, mode?: string }[]} */ (
        await hass.callWS({ type: "lovelace/dashboards/list" })
      );
      for (const dashboard of dashboards.filter((d) => d.mode === "storage")) {
        const config = await hass.callWS({ type: "lovelace/config", url_path: dashboard.url_path }).catch(() => null);
        if (isGarageDashboard(config)) return true;
      }
      return false;
    }

    /** @param {() => Promise<unknown>} action @param {string} done */
    async _run(action, done) {
      this._busy = true;
      this._message = null;
      this._render();
      try {
        await action();
        this._message = done;
      } catch (error) {
        this._message = this._t.failed(errorText(error));
      }
      this._busy = false;
      await this._load();
    }

    /** @param {string} what */
    _create(what) {
      const hass = /** @type {NotifyHass} */ (this._hass);
      const t = this._t;
      if (what === "blueprint") {
        void this._run(() => hass.callWS({ type: `${PLATFORM}/blueprint`, install: true }), t.created);
        return;
      }
      void this._run(async () => {
        const list = /** @type {{ url_path: string }[]} */ (await hass.callWS({ type: "lovelace/dashboards/list" }));
        const [create, save] = newDashboard(
          list.map((d) => d.url_path),
          texts(hass.language).title,
        );
        await hass.callWS(create);
        await hass.callWS(save);
      }, t.dashboardCreated);
    }

    _save() {
      const hass = /** @type {NotifyHass} */ (this._hass);
      const input = this._input;
      if (!input) return;
      const current = this._setup.config;
      if (current === "failed" || current === undefined) return;
      const config = automationConfig(input, this._t, current);
      void this._run(() => hass.callApi("POST", `config/automation/config/${AUTOMATION_ID}`, config), this._t.saved);
    }

    _render() {
      const hass = this._hass;
      if (!hass) return;
      const t = this._t;
      const root = this.shadowRoot ?? this.attachShadow({ mode: "open" });
      if (!root.querySelector("ha-card")) {
        root.innerHTML = `<style>${STYLE}</style><ha-card><h2></h2><div class="top"></div><div class="form"></div><div class="bottom"></div></ha-card>`;
        root.addEventListener("click", (event) => {
          const target = /** @type {HTMLElement} */ (event.target).closest("button");
          if (!target || target.hasAttribute("disabled")) return;
          const create = target.getAttribute("data-create");
          if (create) this._create(create);
          else if (target.hasAttribute("data-save")) this._save();
        });
      }
      const input = this._input;
      const parts = renderNotify({
        t,
        admin: hass.user?.is_admin === true,
        automation: automationOf(hass.states),
        setup: this._setup,
        problem: input ? inputProblem(input) : null,
        busy: this._busy || this._loading,
        message: this._message,
        now: Date.now(),
      });
      /** @param {string} selector */
      const part = (selector) => /** @type {HTMLElement} */ (root.querySelector(selector));
      part("h2").textContent = t.title;
      part(".top").innerHTML = parts.status + parts.setup;
      part(".bottom").innerHTML = parts.actions;
      const holder = part(".form");
      holder.hidden = !parts.showForm || !input;
      if (holder.hidden || !input) return;
      if (!this._form) {
        this._form = /** @type {HTMLElement & Record<string, unknown>} */ (document.createElement("ha-form"));
        this._form.addEventListener("value-changed", (event) => {
          event.stopPropagation();
          const value = /** @type {CustomEvent<{ value: NotifyInput }>} */ (event).detail.value;
          this._input = { ...value, doors: strings(value.doors), mobile_devices: strings(value.mobile_devices), telegram_chat: value.telegram_chat ?? "" };
          this._render();
        });
        holder.append(this._form);
      }
      Object.assign(this._form, { hass, data: input, ...notifyForm(t) });
    }
  }

  if (!customElements.get(NOTIFY_CARD_TYPE)) customElements.define(NOTIFY_CARD_TYPE, GarageDoorBleNotifyCard);
  const cards = /** @type {{ customCards?: Record<string, unknown>[] }} */ (window);
  cards.customCards ??= [];
  if (!cards.customCards.some((card) => card["type"] === NOTIFY_CARD_TYPE)) {
    cards.customCards.push({
      type: NOTIFY_CARD_TYPE,
      name: "Garage Door BLE: notifications",
      description: "Sets up the open-door notifications: phones, Telegram, texts. Admins edit, everyone sees the status.",
      preview: false,
      documentationURL: "https://github.com/janssen92/ha-garage-door-ble",
    });
  }
}

/* node:coverage enable */

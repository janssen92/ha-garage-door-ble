// @ts-check
/**
 * Pairing from the card: scan the QR code on the drive's nameplate and hand its text to the integration's
 * reconfigure flow (the same step as in the setup dialog, so the integration checks and pairs as always).
 *
 * Scanning, best first: the companion app's own scanner (over its external bus, like Matter and Z-Wave in Home
 * Assistant), the browser's camera with BarcodeDetector (needs HTTPS), else pasting the text.
 * The QR text never goes to a log or the console; the input is a password field.
 */

export const DOMAIN = "garage_door_ble";

/** @typedef {"app" | "camera" | "paste"} Scanner */

/**
 * @param {{ appScanner: boolean, secure: boolean, detector: boolean, camera: boolean }} env
 * @returns {Scanner}
 */
export function scannerOf(env) {
  if (env.appScanner) return "app";
  if (env.secure && env.detector && env.camera) return "camera";
  return "paste";
}

/**
 * A message from the companion app about its scanner, or null for any other message.
 * @param {unknown} message
 * @returns {{ kind: "result", text: string } | { kind: "wrong", format: string } | { kind: "aborted" } | null}
 */
export function scannerMessage(message) {
  if (typeof message !== "object" || message === null) return null;
  const { type, command, payload } = /** @type {{ type?: unknown, command?: unknown, payload?: unknown }} */ (message);
  if (type !== "command") return null;
  const data = /** @type {Record<string, unknown>} */ (typeof payload === "object" && payload !== null ? payload : {});
  if (command === "bar_code/aborted") return { kind: "aborted" };
  if (command !== "bar_code/scan_result" || typeof data["rawValue"] !== "string") return null;
  if (data["format"] !== "qr_code") return { kind: "wrong", format: String(data["format"]) };
  return { kind: "result", text: data["rawValue"] };
}

/**
 * A text of the integration's translations, with its placeholders filled in.
 * @param {Record<string, string>} resources from `frontend/get_translations`, category `config`
 * @param {string} key below `component.garage_door_ble.config.`
 * @param {Record<string, unknown>} [placeholders]
 * @returns {string | undefined}
 */
export function translation(resources, key, placeholders = {}) {
  const text = resources[`component.${DOMAIN}.config.${key}`];
  return text?.replace(/\{(\w+)\}/g, (all, name) => {
    const value = placeholders[name];
    return typeof value === "string" || typeof value === "number" ? String(value) : all;
  });
}

/**
 * What the flow's answer means for the dialog.
 * @param {unknown} result the JSON of `config/config_entries/flow[/<id>]`
 * @param {Record<string, string>} resources
 * @returns {{ kind: "ready", flowId: string } | { kind: "done", message: string } | { kind: "error", message: string, flowId: string | null }}
 */
export function flowOutcome(result, resources) {
  const r = /** @type {Record<string, unknown>} */ (typeof result === "object" && result !== null ? result : {});
  const flowId = typeof r["flow_id"] === "string" ? r["flow_id"] : null;
  const placeholders = /** @type {Record<string, unknown>} */ (r["description_placeholders"] ?? {});
  if (r["type"] === "abort") {
    const reason = String(r["reason"]);
    const message = translation(resources, `abort.${reason}`, placeholders) ?? reason;
    return reason === "paired" ? { kind: "done", message } : { kind: "error", message, flowId: null };
  }
  if (r["type"] === "create_entry") return { kind: "done", message: translation(resources, "abort.paired") ?? "OK" };
  if (r["type"] === "form" && r["step_id"] === "pair" && flowId) {
    const errors = /** @type {Record<string, unknown>} */ (r["errors"] ?? {});
    const base = errors["base"];
    if (typeof base !== "string") return { kind: "ready", flowId };
    return { kind: "error", message: translation(resources, `error.${base}`, placeholders) ?? base, flowId };
  }
  return { kind: "error", message: `Unexpected answer: ${String(r["type"])}`, flowId };
}

/**
 * The bit of Markdown the integration's texts use (bold, code, lists, paragraphs) as HTML; escaped first.
 * @param {string} text
 * @returns {string}
 */
export function markdown(text) {
  return text
    .replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`(.+?)`/g, "<code>$1</code>")
    .split(/\n{2,}/)
    .map((paragraph) => `<p>${paragraph.replace(/\n/g, "<br>")}</p>`)
    .join("");
}

/**
 * @typedef {{
 *   title: string, scan: string, camera: string, paste: string, pair: string, pairing: string, close: string,
 *   cancel: string, noCamera: string, wrongCode: (format: string) => string, scanning: string,
 * }} PairingTexts
 */

/** @type {Record<"en" | "de", PairingTexts>} */
export const PAIRING_TEXTS = {
  en: {
    title: "Pair",
    scan: "Scan QR code",
    camera: "Point the camera at the QR code on the drive's nameplate.",
    paste: "QR text",
    pair: "Pair",
    pairing: "Pairing … (keep the drive in pairing mode)",
    close: "Close",
    cancel: "Cancel",
    noCamera: "No camera available. Scan the code with another app and paste its text.",
    wrongCode: (format) => `That is a ${format}, not a QR code.`,
    scanning: "Scanning in the app …",
  },
  de: {
    title: "Koppeln",
    scan: "QR-Code scannen",
    camera: "Kamera auf den QR-Code auf dem Typenschild des Antriebs halten.",
    paste: "QR-Text",
    pair: "Koppeln",
    pairing: "Koppelt … (Antrieb im Kopplungsmodus lassen)",
    close: "Schließen",
    cancel: "Abbrechen",
    noCamera: "Keine Kamera verfügbar. Den Code mit einer anderen App scannen und den Text einfügen.",
    wrongCode: (format) => `Das ist ein ${format}, kein QR-Code.`,
    scanning: "Scan in der App …",
  },
};

/**
 * @param {string | undefined} language
 * @returns {PairingTexts}
 */
export function pairingTexts(language) {
  return language?.split("-", 1)[0] === "de" ? PAIRING_TEXTS.de : PAIRING_TEXTS.en;
}

/**
 * The parts of Home Assistant's frontend the dialog uses.
 * @typedef {{
 *   language?: string,
 *   callApi: (method: "POST" | "DELETE", path: string, data?: Record<string, unknown>) => Promise<unknown>,
 *   callWS: (message: Record<string, unknown>) => Promise<unknown>,
 *   auth?: { external?: { config?: { hasBarCodeScanner?: number }, fireMessage: (message: Record<string, unknown>) => void } },
 * }} PairingHass
 */

// The dialog: glue, checked in a browser by the Playwright tests (tests/e2e).
/* node:coverage disable */
const STYLE = `
  :host { position: fixed; inset: 0; z-index: 10; display: flex; align-items: center; justify-content: center;
    background: rgba(0, 0, 0, .55); font-family: var(--ha-font-family-body, Roboto, sans-serif); }
  .box { background: var(--card-background-color, #1c1f24); color: var(--primary-text-color, #e1e1e1);
    border-radius: 16px; padding: 20px; width: min(560px, calc(100vw - 24px)); max-height: calc(100vh - 24px);
    overflow: auto; box-sizing: border-box; }
  h2 { margin: 0 0 8px; font-size: 20px; font-weight: 500; }
  .help { font-size: 14px; color: var(--secondary-text-color, #9aa0a6); }
  .help code { background: rgba(127, 127, 127, .2); padding: 0 4px; border-radius: 4px; }
  [hidden] { display: none !important; }
  video { width: 100%; border-radius: 12px; background: #000; margin: 8px 0; }
  .row { display: flex; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
  input { flex: 1; min-width: 0; font: inherit; padding: 10px; border-radius: 10px; border: 1px solid rgba(127, 127, 127, .4);
    background: transparent; color: inherit; }
  button { font: inherit; color: var(--primary-text-color, #e1e1e1); background: rgba(127, 127, 127, .18); border: 0;
    border-radius: 10px; padding: 10px 16px; cursor: pointer; }
  button.main { background: var(--primary-color, #03a9f4); color: #fff; }
  button:disabled { opacity: .4; cursor: default; }
  .msg { margin-top: 12px; font-size: 14px; }
  .msg.error { color: var(--error-color, #e5484d); }
  .msg.done { color: var(--success-color, #4caf50); font-weight: 600; }
  details { margin-top: 8px; }
`;

// Defined on first use: Home Assistant loads this module with the card, the tests load it without a DOM.
function definePairing() {
  class GarageDoorBlePairing extends HTMLElement {
    constructor() {
      super();
      /** @type {PairingHass | undefined} */
      this._hass = undefined;
      this._entryId = "";
      /** @type {string | null} */
      this._flowId = null;
      /** @type {Record<string, string>} */
      this._resources = {};
      /** @type {PairingTexts} */
      this._t = PAIRING_TEXTS.en;
      /** @type {MediaStream | null} */
      this._stream = null;
      /** @type {(() => void) | null} */
      this._stopApp = null;
      this._busy = false;
      this.attachShadow({ mode: "open" });
    }

    /**
     * @param {PairingHass} hass
     * @param {string} entryId
     * @param {string} name
     */
    async start(hass, entryId, name) {
      this._hass = hass;
      this._entryId = entryId;
      this._t = pairingTexts(hass.language);
      const t = this._t;
      const root = /** @type {ShadowRoot} */ (this.shadowRoot);
      root.innerHTML = `<style>${STYLE}</style><div class="box" role="dialog" aria-modal="true">
        <h2></h2>
        <details class="help" open><summary></summary><div class="text"></div></details>
        <video hidden playsinline muted></video>
        <div class="row"><button class="main scan"></button></div>
        <form class="row"><input type="password" autocomplete="off" spellcheck="false"><button class="main pair" type="submit"></button></form>
        <div class="msg" role="status"></div>
        <div class="row"><button class="close"></button></div>
      </div>`;
      /** @param {string} selector @param {string} text */
      const set = (selector, text) => {
        const element = root.querySelector(selector);
        if (element) element.textContent = text;
      };
      set("h2", `${name}: ${t.title}`);
      set(".scan", t.scan);
      set(".pair", t.pair);
      set(".close", t.cancel);
      const input = /** @type {HTMLInputElement} */ (root.querySelector("input"));
      input.placeholder = t.paste;
      input.setAttribute("aria-label", t.paste);
      root.querySelector(".close")?.addEventListener("click", () => this.close());
      root.querySelector(".scan")?.addEventListener("click", () => void this._scan());
      root.querySelector("form")?.addEventListener("submit", (event) => {
        event.preventDefault();
        void this._pair(input.value);
      });
      this.addEventListener("click", (event) => {
        // Only a click on the backdrop itself; clicks in the shadow root reach the host retargeted.
        if (event.composedPath()[0] === this) this.close();
      });
      const scanButton = /** @type {HTMLElement} */ (root.querySelector(".scan"));
      scanButton.hidden = this._scanner() === "paste";

      try {
        const answer = /** @type {{ resources?: Record<string, string> }} */ (
          await hass.callWS({ type: "frontend/get_translations", language: hass.language ?? "en", category: "config", integration: [DOMAIN] })
        );
        this._resources = answer.resources ?? {};
        set(".help summary", translation(this._resources, "step.pair.title", { name }) ?? t.title);
        const help = root.querySelector(".help .text");
        if (help) help.innerHTML = markdown(translation(this._resources, "step.pair.description", { name, error: "" }) ?? "");
        const outcome = flowOutcome(
          await hass.callApi("POST", "config/config_entries/flow", { handler: DOMAIN, entry_id: entryId }),
          this._resources,
        );
        this._show(outcome);
      } catch (error) {
        this._message("error", String(/** @type {{ message?: unknown }} */ (error)?.message ?? error));
      }
    }

    /** @returns {Scanner} */
    _scanner() {
      return scannerOf({
        appScanner: Boolean(this._hass?.auth?.external?.config?.hasBarCodeScanner),
        secure: window.isSecureContext,
        detector: "BarcodeDetector" in window,
        camera: Boolean(navigator.mediaDevices?.getUserMedia),
      });
    }

    /** @param {ReturnType<typeof flowOutcome>} outcome */
    _show(outcome) {
      if (outcome.kind === "ready") {
        this._flowId = outcome.flowId;
        this._message("", "");
      } else if (outcome.kind === "done") {
        this._flowId = null;
        this._message("done", outcome.message);
        const root = /** @type {ShadowRoot} */ (this.shadowRoot);
        for (const selector of [".scan", "form", ".help"]) {
          const element = root.querySelector(selector);
          if (element instanceof HTMLElement) element.hidden = true;
        }
        const close = root.querySelector(".close");
        if (close) close.textContent = this._t.close;
      } else {
        this._flowId = outcome.flowId;
        this._message("error", outcome.message);
      }
    }

    /** @param {"" | "error" | "done"} kind @param {string} text */
    _message(kind, text) {
      const element = this.shadowRoot?.querySelector(".msg");
      if (!element) return;
      element.className = `msg ${kind}`;
      element.textContent = text;
    }

    async _scan() {
      const kind = this._scanner();
      if (kind === "app") this._scanApp();
      else if (kind === "camera") await this._scanCamera();
    }

    _scanApp() {
      const external = this._hass?.auth?.external;
      if (!external) return;
      const bus = /** @type {Window & { externalBus?: ((message: unknown) => void) | undefined }} */ (window);
      const previous = bus.externalBus;
      // Home Assistant hands scan results only to its own scanner element; we listen on the bus while scanning and
      // pass every message on, so Home Assistant still answers the app.
      bus.externalBus = (message) => {
        const scanned = scannerMessage(message);
        previous?.(message);
        if (!scanned) return;
        if (scanned.kind === "wrong") {
          external.fireMessage({ type: "bar_code/notify", payload: { message: this._t.wrongCode(scanned.format) } });
          return;
        }
        this._stopApp?.();
        if (scanned.kind === "result") {
          external.fireMessage({ type: "bar_code/close" });
          void this._pair(scanned.text);
        }
      };
      this._stopApp = () => {
        if (bus.externalBus !== previous) bus.externalBus = previous;
        this._stopApp = null;
        this._message("", "");
      };
      this._message("", this._t.scanning);
      external.fireMessage({
        type: "bar_code/scan",
        payload: { title: this._t.scan, description: this._t.camera, alternative_option_label: this._t.paste },
      });
    }

    async _scanCamera() {
      const root = /** @type {ShadowRoot} */ (this.shadowRoot);
      const video = /** @type {HTMLVideoElement} */ (root.querySelector("video"));
      try {
        this._stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      } catch {
        this._message("error", this._t.noCamera);
        return;
      }
      video.srcObject = this._stream;
      video.hidden = false;
      await video.play();
      this._message("", this._t.camera);
      const Detector = /** @type {any} */ (window)["BarcodeDetector"];
      const detector = new Detector({ formats: ["qr_code"] });
      while (this._stream && this.isConnected) {
        const codes = /** @type {{ rawValue: string }[]} */ (await detector.detect(video).catch(() => []));
        const [code] = codes;
        if (code) {
          this._stopCamera();
          void this._pair(code.rawValue);
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
    }

    _stopCamera() {
      for (const track of this._stream?.getTracks() ?? []) track.stop();
      this._stream = null;
      const video = this.shadowRoot?.querySelector("video");
      if (video) video.hidden = true;
    }

    /** @param {string} text */
    async _pair(text) {
      const hass = this._hass;
      if (!hass || this._busy || !text.trim()) return;
      this._busy = true;
      const root = /** @type {ShadowRoot} */ (this.shadowRoot);
      root.querySelectorAll("button, input").forEach((element) => element.setAttribute("disabled", ""));
      this._message("", this._t.pairing);
      try {
        if (!this._flowId) {
          const fresh = flowOutcome(
            await hass.callApi("POST", "config/config_entries/flow", { handler: DOMAIN, entry_id: this._entryId }),
            this._resources,
          );
          if (fresh.kind !== "ready") return this._show(fresh);
          this._flowId = fresh.flowId;
        }
        this._show(
          flowOutcome(await hass.callApi("POST", `config/config_entries/flow/${this._flowId}`, { qr_text: text.trim() }), this._resources),
        );
      } catch (error) {
        this._message("error", String(/** @type {{ message?: unknown }} */ (error)?.message ?? error));
      } finally {
        this._busy = false;
        root.querySelectorAll("button, input").forEach((element) => element.removeAttribute("disabled"));
        const input = root.querySelector("input");
        if (input) input.value = "";
      }
    }

    close() {
      this._stopApp?.();
      this._stopCamera();
      if (this._flowId && this._hass) void this._hass.callApi("DELETE", `config/config_entries/flow/${this._flowId}`).catch(() => {});
      this._flowId = null;
      this.remove();
    }
  }
  customElements.define("garage-door-ble-pairing", GarageDoorBlePairing);
}

/**
 * Opens the pairing dialog over the whole page.
 * @param {PairingHass} hass
 * @param {string} entryId
 * @param {string} name
 */
export function openPairing(hass, entryId, name) {
  if (!customElements.get("garage-door-ble-pairing")) definePairing();
  const dialog = /** @type {HTMLElement & { start: (hass: PairingHass, entryId: string, name: string) => Promise<void> }} */ (
    document.createElement("garage-door-ble-pairing")
  );
  document.body.append(dialog);
  void dialog.start(hass, entryId, name);
}
/* node:coverage enable */

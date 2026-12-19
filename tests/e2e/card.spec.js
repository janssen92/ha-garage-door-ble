// @ts-check
import { expect, test } from "./fixtures.js";

/** @typedef {import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").EntityState} EntityState */
/** @typedef {Window["calls"][number]} Call */

/**
 * @param {import("@playwright/test").Page} page
 * @param {number} n
 * @param {Record<string, unknown>} [config]
 * @param {Record<string, EntityState>} [states]
 * @param {MountOptions} [options]
 */
async function mount(page, n, config = {}, states = {}, options = {}) {
  /** @type {string[]} */
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  await page.goto("/tests/e2e/harness.html");
  await page.waitForFunction(() => "mount" in window);
  await page.evaluate(
    ([n, config, states, options]) => window.mount(n, config, states, options),
    /** @type {const} */ ([n, config, states, options]),
  );
  await expect(page.locator(".tile")).toHaveCount(n);
  return errors;
}

/**
 * @param {import("@playwright/test").Page} page
 * @param {Record<string, EntityState>} states
 */
async function update(page, states) {
  await page.evaluate((states) => window.update(states), states);
}

/** @param {import("@playwright/test").Page} page @returns {Promise<Call[]>} */
const calls = (page) => page.evaluate(() => window.calls);

/** @param {number} position @param {string} [state] @returns {EntityState} */
const cover = (position, state = position ? "open" : "closed") => ({ state, attributes: { current_position: position } });

const LOOK = {
  door_1: { content: "car", color: "#c0392b" },
  door_2: { content: "retro", color: "#1f6f50" },
  door_3: { content: "bikes", color: "#2c7be5" },
  door_4: { content: "suv", color: "#e0e0e0" },
  door_5: { content: "van", color: "#f2f2ee" },
  door_6: { content: "junk", color: "#d35400" },
};

test.describe("layout", () => {
  for (let n = 1; n <= 6; n++) {
    test(`${n} door${n > 1 ? "s" : ""}`, async ({ page }, info) => {
      const errors = await mount(page, n, LOOK, {
        "cover.tor_1": cover(100),
        "sensor.tor_1_stufe": { state: "warning", attributes: { since: new Date(Date.now() - 125000).toISOString() } },
        "light.tor_1": { state: "on", attributes: {} },
        "cover.tor_2": cover(41, "opening"),
      });
      await expect(page.locator(".door")).toHaveCount(n);

      const width = await page.locator("garage-door-ble-card").evaluate((card) => card.clientWidth);
      const narrow = width < 520;

      // Rows: at most 3 doors side by side on a narrow card, all doors drawn the same size.
      const perRow = await page.locator(".group").evaluateAll((groups) => groups.map((g) => g.querySelectorAll(".door").length));
      expect(perRow.reduce((a, b) => a + b, 0)).toBe(n);
      expect(Math.max(...perRow)).toBeLessThanOrEqual(narrow ? 3 : 6);
      const leaves = await page.locator(".door .leaf").evaluateAll((all) => all.map((leaf) => leaf.getBoundingClientRect().width));
      for (const leaf of leaves) expect(Math.abs(leaf - (leaves[0] ?? 0))).toBeLessThan(1);

      // Tiles line up under their doors.
      const tiles = await page.locator(".tile").evaluateAll((all) => all.map((tile) => tile.getBoundingClientRect().width));
      for (const tile of tiles) expect(Math.abs(tile - (tiles[0] ?? 0))).toBeLessThan(1);

      // Nothing sticks out: texts, buttons and the head fit.
      const overflowing = await page
        .locator(".big, .btns button, .all button, .head, .tile")
        .evaluateAll((all) => all.filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.className || el.tagName));
      expect(overflowing).toEqual([]);
      const card = await page.locator("ha-card").evaluate((el) => ({ scroll: el.scrollWidth, client: el.clientWidth }));
      expect(card.scroll).toBeLessThanOrEqual(card.client + 1);

      // Both small lines keep their height, so tiles in a row stay even.
      const heights = await page
        .locator(".rows")
        .evaluateAll((rows) => rows.map((row) => [...row.children].map((tile) => tile.getBoundingClientRect().height)));
      for (const row of heights) for (const height of row) expect(Math.abs(height - (row[0] ?? 0))).toBeLessThan(1);

      // Each tile sits under its door (within 1.5 % of its width).
      const pairs = await page.locator(".tile").evaluateAll((all) =>
        all.map((tile) => {
          const door = tile.getRootNode() instanceof ShadowRoot
            ? /** @type {ShadowRoot} */ (tile.getRootNode()).querySelector(`.door[data-i="${tile.getAttribute("data-i")}"] .leaf`)
            : null;
          const a = tile.getBoundingClientRect();
          const b = door?.getBoundingClientRect();
          return b ? (Math.abs(a.left - b.left) + Math.abs(a.right - b.right)) / a.width : 1;
        }),
      );
      for (const offset of pairs) expect(offset).toBeLessThan(0.015);

      await page.locator("garage-door-ble-card").screenshot({ path: info.outputPath(`card-${n}.png`), animations: "disabled" });
      expect(errors).toEqual([]);
    });
  }
});

test.describe("controls", () => {
  test("a door's buttons call its services, and the card follows the state without redrawing", async ({ page }) => {
    const errors = await mount(page, 2);
    const tile = page.locator('.tile[data-i="0"]');
    await expect(tile.locator(".big")).toHaveText("Zu");
    await expect(tile.locator('[data-c="close"]')).toBeDisabled();

    await page.locator(".facade").evaluate((svg) => svg.setAttribute("data-same", "yes"));
    await tile.locator('[data-c="open"]').click();
    expect(await calls(page)).toEqual([{ domain: "cover", service: "open_cover", data: { entity_id: "cover.tor_1" } }]);

    await update(page, { "cover.tor_1": cover(30, "opening") });
    await expect(tile.locator(".small span").first()).toHaveText("öffnet …");
    await expect(page.locator('.door[data-i="0"]')).toHaveClass(/moving up stoppable/);
    await expect(page.locator('.door[data-i="0"]')).toHaveAttribute("style", /--lift: ?55\.2;/);
    await expect(page.locator(".facade").first()).toHaveAttribute("data-same", "yes");

    await tile.locator(".stopbtn button").click();
    await page.locator('.door[data-i="0"] .stop').click();
    expect((await calls(page)).slice(1).map((call) => call.service)).toEqual(["stop_cover", "stop_cover"]);

    await update(page, { "cover.tor_1": cover(30) });
    await expect(tile.locator(".small span").first()).toHaveText("angehalten");
    await expect(tile.locator(".big")).toHaveText("30 %");
    expect(errors).toEqual([]);
  });

  test("the head acts on the doors that need it", async ({ page }) => {
    await mount(page, 3, {}, { "cover.tor_2": cover(100) });
    await page.locator('[data-all="open"]').click();
    await page.locator('[data-all="close"]').click();
    await page.locator('[data-all="ventilate"]').click();
    expect(await calls(page)).toEqual([
      { domain: "cover", service: "open_cover", data: { entity_id: ["cover.tor_1", "cover.tor_3"] } },
      { domain: "cover", service: "close_cover", data: { entity_id: ["cover.tor_2"] } },
      {
        domain: "button",
        service: "press",
        data: { entity_id: ["button.tor_1_lueften", "button.tor_2_lueften", "button.tor_3_lueften"] },
      },
    ]);
    await expect(page.locator(".sum")).toHaveText("1 offen");
  });

  test("an alarm can be acknowledged on the door and in the head", async ({ page }) => {
    await mount(page, 2);
    await expect(page.locator('[data-all="acknowledge"]')).toBeHidden();
    const alarm = { state: "alarm", attributes: { since: new Date(Date.now() - 600000).toISOString() } };
    await update(page, { "cover.tor_2": cover(100), "sensor.tor_2_stufe": alarm });
    await expect(page.locator(".sum")).toHaveText("1 Alarm");
    await expect(page.locator(".sum")).toHaveClass(/alarm/);
    const tile = page.locator('.tile[data-i="1"]');
    await expect(tile.locator(".small")).toHaveText(/Alarm\s*seit 10 min/);
    await tile.locator(".ackbtn button").click();
    await page.locator('[data-all="acknowledge"]').click();
    expect(await calls(page)).toEqual([
      { domain: "button", service: "press", data: { entity_id: "button.tor_2_quittieren" } },
      { domain: "button", service: "press", data: { entity_id: ["button.tor_2_quittieren"] } },
    ]);
    await update(page, { "sensor.tor_2_stufe": { ...alarm, attributes: { ...alarm.attributes, acknowledged: true } } });
    await expect(tile.locator(".small span").first()).toHaveText("quittiert");
    await expect(page.locator('[data-all="acknowledge"]')).toBeHidden();
  });

  test("the light switches, flickers on, and the door opens its details", async ({ page }) => {
    await mount(page, 1);
    await page.locator('[data-c="light"]').click();
    expect(await calls(page)).toEqual([{ domain: "light", service: "toggle", data: { entity_id: "light.tor_1" } }]);
    await update(page, { "light.tor_1": { state: "on", attributes: {} } });
    await expect(page.locator(".door")).toHaveClass(/lit flick/);
    await expect(page.locator(".door")).not.toHaveClass(/flick/);
    await page.locator(".door .leaf").click();
    expect(await page.evaluate(() => window.events)).toEqual(["cover.tor_1"]);
  });

  test("night falls with the sun", async ({ page }) => {
    await mount(page, 1);
    await expect(page.locator(".wrap")).not.toHaveClass(/night/);
    await update(page, { "sun.sun": { state: "below_horizon", attributes: {} } });
    await expect(page.locator(".wrap")).toHaveClass(/night/);
  });

  test("the door's name opens its details, also from the keyboard", async ({ page }) => {
    await mount(page, 1);
    await page.locator(".name .info").focus();
    await page.keyboard.press("Enter");
    expect(await page.evaluate(() => window.events)).toEqual(["cover.tor_1"]);
  });

  test("an unreachable door has no controls", async ({ page }) => {
    await mount(page, 1, {}, { "cover.tor_1": { state: "unavailable", attributes: {} } });
    await expect(page.locator(".small span").first()).toHaveText("nicht erreichbar");
    for (const command of ["open", "ventilate", "close", "light"]) {
      await expect(page.locator(`[data-c="${command}"]`)).toBeDisabled();
    }
  });
});

test.describe("Bluetooth note", () => {
  const down = { state: "unavailable", attributes: {} };
  const noProxy = { state: "no_adapter", attributes: { adapters: [], heard_by: [] } };

  test("tells under the doors that no proxy is there, and goes once a door is heard", async ({ page }) => {
    await mount(page, 2, {}, { "cover.tor_1": down, "cover.tor_2": down, "sensor.tor_1_bluetooth": noProxy });
    await expect(page.locator(".bluetooth")).toHaveText(/Kein Bluetooth-Adapter oder -Proxy erreichbar/);
    await update(page, { "cover.tor_2": { state: "closed", attributes: { current_position: 0 } } });
    await expect(page.locator(".bluetooth")).toHaveCount(0);
  });

  test("is not shown while the doors are heard", async ({ page }) => {
    await mount(page, 2);
    await expect(page.locator(".tile")).toHaveCount(2);
    await expect(page.locator(".bluetooth")).toHaveCount(0);
  });
});

test.describe("pairing", () => {
  const QR = "test-qr-text-not-a-real-one";

  test("an admin pairs a sensors-only door by pasting the QR text", async ({ page }, info) => {
    /** @type {string[]} */
    const console = [];
    page.on("console", (message) => console.push(message.text()));
    await mount(page, 2, {}, {}, { unpaired: [2] });
    const tile = page.locator('.tile[data-i="1"]');
    await expect(page.locator('.tile[data-i="0"] .pairbtn')).toBeHidden();
    await expect(tile.locator(".cmd")).toBeHidden();
    await expect(tile.locator(".small span").first()).toHaveText("nicht gekoppelt");
    await tile.locator("[data-pair]").click();

    const dialog = page.locator("garage-door-ble-pairing");
    await expect(dialog.locator("h2")).toHaveText("Tor 2: Koppeln");
    await expect(dialog.locator(".help strong")).toHaveText("pairing mode");
    await expect(dialog.locator(".help code").first()).toHaveText("19");
    await expect.poll(() => page.evaluate(() => window.api)).toEqual([
      { method: "POST", path: "config/config_entries/flow", data: { handler: "garage_door_ble", entry_id: "entry_2" } },
    ]);
    await page.screenshot({ path: info.outputPath("pairing.png") });

    await page.evaluate(() => window.answers.push({ type: "form", step_id: "pair", flow_id: "f1", errors: { base: "qr_wrong_drive" } }));
    const input = dialog.locator("input");
    await expect(input).toHaveAttribute("type", "password");
    await input.fill(` ${QR} `);
    await dialog.locator("button.pair").click();
    await expect(dialog.locator(".msg")).toHaveText("This QR code belongs to another drive.");
    await expect(dialog.locator(".msg")).toHaveClass(/error/);
    await expect(input).toHaveValue("");

    await input.fill(QR);
    await input.press("Enter");
    await expect(dialog.locator(".msg")).toHaveText("Paired.");
    await expect(dialog.locator("form")).toBeHidden();
    await page.screenshot({ path: info.outputPath("paired.png") });
    await dialog.locator("button.close").click();
    await expect(dialog).toHaveCount(0);

    const api = await page.evaluate(() => window.api);
    expect(api.slice(1)).toEqual([
      { method: "POST", path: "config/config_entries/flow/f1", data: { qr_text: QR } },
      { method: "POST", path: "config/config_entries/flow/f1", data: { qr_text: QR } },
    ]);
    expect(console.filter((text) => text.includes(QR))).toEqual([]);
  });

  test("cancelling ends the flow, and only admins can pair", async ({ page }) => {
    await mount(page, 1, {}, {}, { unpaired: [1] });
    await page.locator("[data-pair]").click();
    const dialog = page.locator("garage-door-ble-pairing");
    await expect.poll(() => page.evaluate(() => window.api.length)).toBe(1);
    await dialog.locator("h2").click();
    await expect(dialog).toHaveCount(1);
    await dialog.click({ position: { x: 3, y: 3 } });
    await expect(dialog).toHaveCount(0);
    expect((await page.evaluate(() => window.api)).at(-1)).toEqual({
      method: "DELETE",
      path: "config/config_entries/flow/f1",
      data: null,
    });

    await mount(page, 1, {}, {}, { unpaired: [1], admin: false });
    await expect(page.locator(".pairbtn")).toBeHidden();
    await expect(page.locator(".cmd")).toBeVisible();
  });

  test("in the companion app, its scanner reads the code", async ({ page }) => {
    await mount(page, 1, {}, {}, { unpaired: [1], app: true });
    // Home Assistant's own handler of the app's messages, which has to keep getting them.
    await page.evaluate(() => {
      window.events = [];
      window.externalBus = (message) => void window.events.push(JSON.stringify(message));
    });
    await page.locator("[data-pair]").click();
    const dialog = page.locator("garage-door-ble-pairing");
    await expect.poll(() => page.evaluate(() => window.api.length)).toBe(1);
    await dialog.locator("button.scan").click();
    await expect(dialog.locator(".msg")).toHaveText("Scan in der App …");

    /** @param {string} rawValue @param {string} format */
    const scan = (rawValue, format) =>
      page.evaluate(
        ([rawValue, format]) =>
          window.externalBus?.({ type: "command", id: 7, command: "bar_code/scan_result", payload: { rawValue, format } }),
        [rawValue, format],
      );
    await scan("4006381333931", "ean_13");
    await scan(QR, "qr_code");
    await expect(dialog.locator(".msg")).toHaveText("Paired.");

    const app = await page.evaluate(() => window.app);
    expect(app.map((message) => message["type"])).toEqual(["bar_code/scan", "bar_code/notify", "bar_code/close"]);
    expect((await page.evaluate(() => window.api)).at(-1)).toEqual({
      method: "POST",
      path: "config/config_entries/flow/f1",
      data: { qr_text: QR },
    });
    expect(await page.evaluate(() => window.events.length)).toBe(2);
    await scan("late", "qr_code");
    expect(await page.evaluate(() => window.events.length)).toBe(3);
    expect((await page.evaluate(() => window.api)).length).toBe(2);
  });

  test("a failed or refused start says why, and the next try starts a new flow", async ({ page }) => {
    await mount(page, 1, {}, {}, { unpaired: [1] });
    await page.evaluate(() => window.starts.push({ fail: "Keine Verbindung" }));
    await page.locator("[data-pair]").click();
    const dialog = page.locator("garage-door-ble-pairing");
    const message = dialog.locator(".msg");
    await expect(message).toHaveText("Keine Verbindung");
    await expect(message).toHaveClass(/error/);

    const input = dialog.locator("input");
    /** @param {unknown} start @param {string} text */
    const tryAgain = async (start, text) => {
      await page.evaluate((start) => window.starts.push(start), start);
      await input.fill(QR);
      await input.press("Enter");
      await expect(message).toHaveText(text);
    };
    await tryAgain({ type: "abort", reason: "already_in_progress" }, "already_in_progress");
    await tryAgain({ fail: "Immer noch nicht" }, "Immer noch nicht");
    await expect(input).toBeEnabled();
    await tryAgain({ type: "form", step_id: "pair", flow_id: "f2", errors: null }, "Paired.");

    const api = await page.evaluate(() => window.api);
    expect(api.map((call) => call.path)).toEqual([
      "config/config_entries/flow",
      "config/config_entries/flow",
      "config/config_entries/flow",
      "config/config_entries/flow",
      "config/config_entries/flow/f2",
    ]);
  });

  test("without the app, the browser's camera reads the code", async ({ page }) => {
    await page.addInitScript((qr) => {
      const scan = { detections: 0 };
      window.scan = scan;
      window.BarcodeDetector = class {
        /** @param {{ formats: string[] }} options */
        constructor(options) {
          window.scan = { ...(window.scan ?? scan), formats: options.formats };
        }
        async detect() {
          const seen = { ...window.scan, detections: (window.scan?.detections ?? 0) + 1 };
          window.scan = seen;
          return seen.detections === 1 ? [] : [{ rawValue: qr }];
        }
      };
      navigator.mediaDevices.getUserMedia = async (constraints) => {
        window.scan = { ...(window.scan ?? scan), constraints: constraints ?? {} };
        const canvas = document.createElement("canvas");
        canvas.getContext("2d")?.fillRect(0, 0, 1, 1);
        return canvas.captureStream();
      };
    }, QR);
    await mount(page, 1, {}, {}, { unpaired: [1] });
    await page.locator("[data-pair]").click();
    const dialog = page.locator("garage-door-ble-pairing");
    await dialog.locator("button.scan").click();
    await expect(dialog.locator(".msg")).toHaveText("Paired.");
    await expect(dialog.locator("video")).toBeHidden();
    expect(await page.evaluate(() => window.scan)).toEqual({ formats: ["qr_code"], constraints: { video: { facingMode: "environment" } }, detections: 2 });
    expect((await page.evaluate(() => window.api)).at(-1)).toEqual({
      method: "POST",
      path: "config/config_entries/flow/f1",
      data: { qr_text: QR },
    });
  });

  test("a refused camera leaves pasting", async ({ page }) => {
    await page.addInitScript(() => {
      window.BarcodeDetector = class {};
      navigator.mediaDevices.getUserMedia = async () => {
        throw new DOMException("denied", "NotAllowedError");
      };
    });
    await mount(page, 1, {}, {}, { unpaired: [1] });
    await page.locator("[data-pair]").click();
    const dialog = page.locator("garage-door-ble-pairing");
    await dialog.locator("button.scan").click();
    await expect(dialog.locator(".msg")).toHaveText(
      "Keine Kamera verfügbar. Den Code mit einer anderen App scannen und den Text einfügen.",
    );
    await expect(dialog.locator("input")).toBeVisible();
  });
});

test("the card offers a preview in the card picker, and the dashboard an editor", async ({ page }) => {
  await mount(page, 1);
  const registered = await page.evaluate(async () => {
    const card = /** @type {{ customCards: Record<string, unknown>[] }} */ (/** @type {unknown} */ (window)).customCards[0];
    const strategy = /** @type {{ getConfigElement: () => HTMLElement } | undefined} */ (
      /** @type {unknown} */ (customElements.get("ll-strategy-dashboard-garage-door-ble"))
    );
    return { preview: card?.["preview"], editor: strategy?.getConfigElement().localName };
  });
  expect(registered).toEqual({ preview: true, editor: "garage-door-ble-strategy-editor" });
});

test.describe("Home Assistant's hooks", () => {
  test("the card tells its size, its form and its stub, and stops its clock when removed", async ({ page }) => {
    await mount(page, 1);
    const hooks = await page.evaluate(() => {
      const Card = /** @type {any} */ (customElements.get("garage-door-ble-card"));
      const card = /** @type {any} */ (document.querySelector("garage-door-ble-card"));
      /** @type {unknown[]} */
      const cleared = [];
      const clear = window.clearInterval;
      window.clearInterval = (id) => {
        cleared.push(id);
        clear(id);
      };
      card.remove();
      window.clearInterval = clear;
      const form = Card.getConfigForm();
      return {
        size: card.getCardSize(),
        grid: card.getGridOptions(),
        stub: Card.getStubConfig(),
        fields: form.schema.map((/** @type {{ name: string }} */ field) => field.name),
        stopped: cleared.length === 1 && cleared[0] === card._timer,
      };
    });
    expect(hooks).toEqual({
      size: 7,
      grid: { columns: "full", min_columns: 6 },
      stub: {},
      fields: expect.arrayContaining(["title", "devices"]),
      stopped: true,
    });
  });

  test("the dashboard strategy puts every door on it, and its editor passes the form's changes on", async ({ page }) => {
    await mount(page, 2);
    const result = await page.evaluate(async () => {
      const Strategy = /** @type {any} */ (customElements.get("ll-strategy-dashboard-garage-door-ble"));
      const dashboard = await Strategy.generate({ type: "custom:garage-door-ble", look: "flat" }, window.fakeHass());
      const editor = /** @type {any} */ (Strategy.getConfigElement());
      document.body.append(editor);
      editor.setConfig({ look: "flat" });
      const before = editor.querySelector("ha-form");
      editor.hass = window.fakeHass();
      const form = editor.querySelector("ha-form");
      /** @type {unknown[]} */
      const changes = [];
      document.body.addEventListener("config-changed", (event) => changes.push(/** @type {CustomEvent} */ (event).detail.config));
      form.dispatchEvent(new CustomEvent("value-changed", { detail: { value: { look: "photo" } } }));
      return {
        card: dashboard.views[0].cards[0],
        formBeforeHass: before,
        data: form.data,
        fields: form.schema.map((/** @type {{ name: string }} */ field) => field.name),
        changes,
      };
    });
    expect(result.card).toEqual({ type: "custom:garage-door-ble-card", look: "flat", devices: ["d1", "d2"] });
    expect(result.formBeforeHass).toBeNull();
    expect(result.data).toEqual({ look: "flat" });
    expect(result.fields).toContain("title");
    expect(result.fields).not.toContain("devices");
    expect(result.changes).toEqual([{ look: "photo" }]);
  });
});

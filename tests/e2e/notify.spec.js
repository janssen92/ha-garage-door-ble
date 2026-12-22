// @ts-check
import { expect, test } from "./fixtures.js";

/**
 * @param {import("@playwright/test").Page} page
 * @param {MountOptions} [options]
 * @param {Record<string, import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").EntityState>} [states]
 */
async function mount(page, options = {}, states = {}) {
  /** @type {string[]} */
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/tests/e2e/harness.html");
  await page.waitForFunction(() => "mountNotify" in window);
  await page.evaluate(([states, options]) => window.mountNotify(2, states, options), /** @type {const} */ ([states, options]));
  await expect(page.locator("garage-door-ble-notify-card h2")).toHaveText("Benachrichtigungen");
  return errors;
}

const card = (/** @type {import("@playwright/test").Page} */ page) => page.locator("garage-door-ble-notify-card");

test("an admin creates what is missing", async ({ page }) => {
  const errors = await mount(page, { blueprint: "missing", dashboards: ["lovelace-x"] });
  await expect(card(page).locator(".status")).toHaveText("Noch nicht eingerichtet.");
  await expect(card(page).locator("[data-create]")).toHaveCount(2);

  await card(page).locator('[data-create="dashboard"]').click();
  await expect(card(page).locator(".message")).toHaveText("Dashboard angelegt, siehe Seitenleiste.");
  const ws = await page.evaluate(() => window.ws);
  expect(ws.filter((m) => String(m["type"]).startsWith("lovelace/dashboards/create") || m["type"] === "lovelace/config/save")).toEqual([
    expect.objectContaining({ type: "lovelace/dashboards/create", url_path: "garage-doors", title: "Garage" }),
    { type: "lovelace/config/save", url_path: "garage-doors", config: { strategy: { type: "custom:garage-door-ble" } } },
  ]);

  await card(page).locator('[data-create="blueprint"]').click();
  await expect(card(page).locator(".message")).toHaveText("Blueprint angelegt.");
  expect(await page.evaluate(() => window.ws)).toContainEqual({ type: "garage_door_ble/blueprint", install: true });
  expect(errors).toEqual([]);
});

test("an admin sets up the notifications in the form", async ({ page }) => {
  const errors = await mount(page, { dashboards: ["garage-doors"] });
  await expect(card(page).locator(".setup")).toContainText("vorhanden");
  await expect(card(page).locator("[data-create]")).toHaveCount(0);
  const save = card(page).locator("[data-save]");
  await expect(save).toHaveText("Einrichten");
  await expect(save).toBeDisabled(); // nobody to notify yet
  await expect(card(page).locator(".problem")).toHaveText("Ein Handy wählen oder einen Telegram-Chat eintragen.");
  // All doors are preselected in the form.
  expect(await card(page).locator("ha-form").evaluate((form) => /** @type {Record<string, unknown>} */ (/** @type {unknown} */ (form))["data"])).toEqual({
    doors: ["event.tor_1_meldung", "event.tor_2_meldung"],
    mobile_devices: [],
    telegram_chat: "",
  });

  // What ha-form sends when the user picks a phone.
  await card(page)
    .locator("ha-form")
    .evaluate((form) =>
      form.dispatchEvent(
        new CustomEvent("value-changed", {
          detail: { value: { doors: ["event.tor_1_meldung"], mobile_devices: ["phone"], telegram_chat: "" } },
        }),
      ),
    );
  await expect(save).toBeEnabled();
  await save.click();
  await expect(card(page).locator(".message")).toHaveText("Gespeichert.");
  const posted = (await page.evaluate(() => window.api)).filter((call) => call.method === "POST");
  expect(posted).toEqual([
    {
      method: "POST",
      path: "config/automation/config/garage_door_ble_tor_offen",
      data: {
        alias: "Garagentore: Benachrichtigungen",
        description: "Eingerichtet mit der Benachrichtigungs-Karte von Garage Door BLE.",
        use_blueprint: {
          path: "garage_door_ble/tor_offen.yaml",
          input: { doors: ["event.tor_1_meldung"], mobile_devices: ["phone"], telegram_chat: "" },
        },
      },
    },
  ]);
  expect(errors).toEqual([]);
});

test("an existing automation is loaded and linked", async ({ page }) => {
  const automation = {
    alias: "Meins",
    use_blueprint: { path: "garage_door_ble/tor_offen.yaml", input: { doors: ["event.tor_2_meldung"], telegram_chat: "4711" } },
  };
  const errors = await mount(page, { automation, dashboards: ["garage-doors"] }, {
    "automation.meins": { state: "on", attributes: { id: "garage_door_ble_tor_offen", last_triggered: null } },
  });
  await expect(card(page).locator(".status")).toHaveText("Aktiv · noch nie ausgelöst");
  await expect(card(page).locator("[data-save]")).toHaveText("Speichern");
  await expect(card(page).locator("[data-save]")).toBeEnabled();
  await expect(card(page).locator(".actions a")).toHaveAttribute("href", "/config/automation/edit/garage_door_ble_tor_offen");
  expect(await card(page).locator("ha-form").evaluate((form) => /** @type {Record<string, unknown>} */ (/** @type {unknown} */ (form))["data"])).toEqual({
    doors: ["event.tor_2_meldung"],
    mobile_devices: [],
    telegram_chat: "4711",
  });
  expect(errors).toEqual([]);
});

test("users see only the status", async ({ page }) => {
  const errors = await mount(page, { admin: false });
  await expect(card(page).locator(".status")).toHaveText("Noch nicht eingerichtet. Ein Administrator kann sie hier einrichten.");
  await expect(card(page).locator("button")).toHaveCount(0);
  await expect(card(page).locator(".form")).toBeHidden();
  expect(await page.evaluate(() => window.ws)).toEqual([]);
  expect(errors).toEqual([]);
});

test("a failed read of the automation does not offer the defaults to save", async ({ page }) => {
  const errors = await mount(page, { automation: "unreadable", dashboards: ["garage-doors"] });
  await expect(card(page).locator(".problem")).toHaveText(
    "Die Benachrichtigungs-Einstellungen ließen sich nicht lesen. Seite neu laden, um es nochmal zu versuchen. Hilft das nicht, kann Home Assistant seine automations.yaml nicht lesen (schon ein !secret darin genügt); den Grund nennt das Protokoll.",
  );
  await expect(card(page).locator("[data-save]")).toBeDisabled();
  await expect(card(page).locator("ha-form")).toHaveCount(0);
  expect((await page.evaluate(() => window.api)).filter((call) => call.method === "POST")).toEqual([]);
  expect(errors).toEqual([]);
});

test("a dashboard that cannot be read is not taken as missing", async ({ page }) => {
  const errors = await mount(page, { dashboards: ["lovelace-x"], failing: ["lovelace/config"] });
  await expect(card(page).locator(".setup")).toContainText("Garage-Dashboardunbekannt");
  await expect(card(page).locator('[data-create="dashboard"]')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("a dashboard left without the strategy is removed again", async ({ page }) => {
  const errors = await mount(page, { dashboards: [], failing: ["lovelace/config/save"] });
  await card(page).locator('[data-create="dashboard"]').click();
  await expect(card(page).locator(".message")).toHaveText("Fehlgeschlagen: kaputt");
  expect(await page.evaluate(() => window.ws)).toContainEqual({ type: "lovelace/dashboards/delete", dashboard_id: "d1" });
  expect(errors).toEqual([]);
});

test("another automation with the card's id is not overwritten", async ({ page }) => {
  const errors = await mount(page, { automation: { alias: "Fremd", triggers: [], actions: [] }, dashboards: ["garage-doors"] });
  await expect(card(page).locator(".problem")).toHaveText(
    "Unter der ID dieser Karte liegt schon eine andere Automation, nicht aus dem Blueprint. Sie wird nicht überschrieben.",
  );
  await expect(card(page).locator("[data-save]")).toBeDisabled();
  await expect(card(page).locator(".actions a")).toHaveAttribute("href", "/config/automation/edit/garage_door_ble_tor_offen");
  await expect(card(page).locator("ha-form")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("an untouched form shows what was saved elsewhere; an edited one keeps the edits", async ({ page }) => {
  /** @param {Record<string, unknown>} input */
  const automation = (input) => ({ alias: "Meins", mode: "queued", use_blueprint: { path: "garage_door_ble/tor_offen.yaml", input } });
  const errors = await mount(page, { automation: automation({ doors: ["event.tor_1_meldung"], telegram_chat: "1" }), blueprint: "missing", dashboards: [] });
  const form = card(page).locator("ha-form");
  const data = () => form.evaluate((form) => /** @type {Record<string, unknown>} */ (/** @type {unknown} */ (form))["data"]);
  await expect.poll(data).toEqual({ doors: ["event.tor_1_meldung"], mobile_devices: [], telegram_chat: "1" });

  await page.evaluate(() => window.saveElsewhere({ alias: "Meins", use_blueprint: { path: "garage_door_ble/tor_offen.yaml", input: { doors: ["event.tor_2_meldung"], telegram_chat: "2" } } }));
  await card(page).locator('[data-create="blueprint"]').click(); // any action reads the settings again
  await expect.poll(data).toEqual({ doors: ["event.tor_2_meldung"], mobile_devices: [], telegram_chat: "2" });

  const edited = { doors: ["event.tor_1_meldung"], mobile_devices: ["phone"], telegram_chat: "" };
  await form.evaluate((form, value) => form.dispatchEvent(new CustomEvent("value-changed", { detail: { value } })), edited);
  await page.evaluate(() => window.saveElsewhere({ alias: "Meins", use_blueprint: { path: "garage_door_ble/tor_offen.yaml", input: { doors: [], telegram_chat: "3" } } }));
  await card(page).locator('[data-create="dashboard"]').click();
  await expect(card(page).locator(".message")).toHaveText("Dashboard angelegt, siehe Seitenleiste.");
  await expect.poll(data).toEqual(edited);
  await card(page).locator("[data-save]").click();
  await expect(card(page).locator(".message")).toHaveText("Gespeichert.");
  const posted = (await page.evaluate(() => window.api)).filter((call) => call.method === "POST");
  expect(posted.map((call) => call.data)).toEqual([
    {
      alias: "Meins",
      description: "Eingerichtet mit der Benachrichtigungs-Karte von Garage Door BLE.",
      use_blueprint: { path: "garage_door_ble/tor_offen.yaml", input: edited },
    },
  ]);
  expect(errors).toEqual([]);
});

test("a blueprint file kept by the install is not reported as installed", async ({ page }) => {
  const errors = await mount(page, { blueprint: "missing", installs: "modified" });
  await card(page).locator('[data-create="blueprint"]').click();
  await expect(card(page).locator(".message")).toHaveText("Dort liegt schon eine andere Blueprint-Datei. Sie bleibt unverändert.");
  expect(errors).toEqual([]);
});

test("an edit made while saving is kept", async ({ page }) => {
  const errors = await mount(page, { holdSave: true });
  const form = card(page).locator("ha-form");
  const data = () => form.evaluate((form) => /** @type {Record<string, unknown>} */ (/** @type {unknown} */ (form))["data"]);
  /** @param {Record<string, unknown>} value */
  const edit = (value) => form.evaluate((form, value) => form.dispatchEvent(new CustomEvent("value-changed", { detail: { value } })), value);
  await edit({ doors: ["event.tor_1_meldung"], mobile_devices: [], telegram_chat: "1" });
  await card(page).locator("[data-save]").click();
  await expect.poll(() => page.evaluate(() => window.api.filter((call) => call.method === "POST").length)).toBe(1);
  const later = { doors: ["event.tor_1_meldung"], mobile_devices: [], telegram_chat: "2" };
  await edit(later);
  await page.evaluate(() => window.releaseSave());
  await expect(card(page).locator(".message")).toHaveText("Gespeichert.");
  await expect.poll(data).toEqual(later);
  expect(errors).toEqual([]);
});

test("the card tells Home Assistant its size and its stub", async ({ page }) => {
  await mount(page);
  const hooks = await page.evaluate(() => {
    const card = /** @type {HTMLElement & { getCardSize(): number }} */ (document.querySelector("garage-door-ble-notify-card"));
    const Card = /** @type {{ getStubConfig(): unknown }} */ (/** @type {unknown} */ (customElements.get("garage-door-ble-notify-card")));
    return { size: card.getCardSize(), stub: Card.getStubConfig() };
  });
  expect(hooks).toEqual({ size: 6, stub: {} });
});

test("the Telegram chats of the bot are offered by name; unreadable ones leave the text field", async ({ page }) => {
  const selector = () =>
    card(page)
      .locator("ha-form")
      .evaluate((form) => {
        const { schema } = /** @type {{ schema: { name: string, selector?: unknown }[] }} */ (/** @type {unknown} */ (form));
        return schema.find((field) => field.name === "telegram_chat")?.selector;
      });
  const chats = { 4711: "Anna" };
  const errors = await mount(page, { chats });
  await expect(card(page).locator("[data-save]")).toBeVisible();
  await expect.poll(selector).toEqual({ select: { options: [{ value: "4711", label: "Anna" }], mode: "dropdown", custom_value: true } });
  await mount(page, { chats, failing: ["config_entries/get"] });
  await expect.poll(selector).toEqual({ text: {} });
  expect(errors).toEqual([]);
});

test("a Telegram bot that does not answer does not hold up the form", async ({ page }) => {
  await mount(page, { chats: { 4711: "Anna" }, hanging: ["config_entries/subentries/list"] });
  await expect(card(page).locator("ha-form")).toBeAttached();
});

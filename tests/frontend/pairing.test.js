// @ts-check
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  DOMAIN,
  flowOutcome,
  markdown,
  pairingTexts,
  scannerMessage,
  scannerOf,
  translation,
} from "../../custom_components/garage_door_ble/frontend/garage-door-pairing.js";
import { PAIRING_TEXTS } from "../../custom_components/garage_door_ble/frontend/garage-door-texts.js";

const KEY = `component.${DOMAIN}.config`;
/** @type {Record<string, string>} */
const RESOURCES = {
  [`${KEY}.step.pair.description`]: "Put **{name}** in pairing mode.{error}",
  [`${KEY}.error.qr_wrong_drive`]: "This code belongs to another drive.",
  [`${KEY}.error.registration_rejected`]: "Rejected: {error}",
  [`${KEY}.abort.paired`]: "Paired.",
};

describe("scannerOf", () => {
  /** @type {[boolean, boolean, boolean, boolean, string][]} */
  const cases = [
    [true, false, false, false, "app"],
    [true, true, true, true, "app"],
    [false, true, true, true, "camera"],
    [false, false, true, true, "paste"],
    [false, true, false, true, "paste"],
    [false, true, true, false, "paste"],
  ];
  for (const [appScanner, secure, detector, camera, kind] of cases) {
    it(`uses ${kind} for app ${appScanner}, https ${secure}, detector ${detector}, camera ${camera}`, () => {
      assert.equal(scannerOf({ appScanner, secure, detector, camera }), kind);
    });
  }
});

describe("scannerMessage", () => {
  it("reads a QR code from the app", () => {
    assert.deepEqual(
      scannerMessage({ type: "command", command: "bar_code/scan_result", payload: { rawValue: "abc", format: "qr_code" } }),
      { kind: "result", text: "abc" },
    );
  });

  it("rejects other codes and notices an abort", () => {
    assert.deepEqual(
      scannerMessage({ type: "command", command: "bar_code/scan_result", payload: { rawValue: "1", format: "ean_13" } }),
      { kind: "wrong", format: "ean_13" },
    );
    assert.deepEqual(scannerMessage({ type: "command", command: "bar_code/aborted", payload: { reason: "canceled" } }), {
      kind: "aborted",
    });
  });

  it("ignores everything else", () => {
    for (const message of [
      null,
      "text",
      { type: "result", id: 1 },
      { type: "command", command: "restart" },
      { type: "command", command: "bar_code/scan_result" },
      { type: "command", command: "bar_code/scan_result", payload: { rawValue: 5 } },
    ]) {
      assert.equal(scannerMessage(message), null, JSON.stringify(message));
    }
  });
});

describe("translation", () => {
  it("fills in placeholders and leaves unknown ones", () => {
    assert.equal(translation(RESOURCES, "step.pair.description", { name: "Tor 2", error: "" }), "Put **Tor 2** in pairing mode.");
    assert.equal(translation(RESOURCES, "error.registration_rejected", { error: 3 }), "Rejected: 3");
    assert.equal(translation(RESOURCES, "error.registration_rejected", { error: {} }), "Rejected: {error}");
    assert.equal(translation(RESOURCES, "error.registration_rejected"), "Rejected: {error}");
    assert.equal(translation(RESOURCES, "error.missing"), undefined);
  });
});

describe("flowOutcome", () => {
  it("is ready for the QR text at the pair step", () => {
    assert.deepEqual(flowOutcome({ type: "form", step_id: "pair", flow_id: "f1", errors: null }, RESOURCES), {
      kind: "ready",
      flowId: "f1",
    });
    assert.deepEqual(flowOutcome({ type: "form", step_id: "pair", flow_id: "f1" }, RESOURCES).kind, "ready");
  });

  it("shows the flow's error and keeps the flow for another try", () => {
    assert.deepEqual(
      flowOutcome({ type: "form", step_id: "pair", flow_id: "f1", errors: { base: "qr_wrong_drive" } }, RESOURCES),
      { kind: "error", message: "This code belongs to another drive.", flowId: "f1" },
    );
    const rejected = {
      type: "form",
      step_id: "pair",
      flow_id: "f1",
      errors: { base: "registration_rejected" },
      description_placeholders: { error: "7" },
    };
    assert.deepEqual(flowOutcome(rejected, RESOURCES), { kind: "error", message: "Rejected: 7", flowId: "f1" });
    assert.deepEqual(flowOutcome({ type: "form", step_id: "pair", flow_id: "f1", errors: { base: "odd" } }, {}), {
      kind: "error",
      message: "odd",
      flowId: "f1",
    });
  });

  it("is done when the flow ends paired", () => {
    assert.deepEqual(flowOutcome({ type: "abort", reason: "paired" }, RESOURCES), { kind: "done", message: "Paired." });
    assert.deepEqual(flowOutcome({ type: "create_entry" }, RESOURCES), { kind: "done", message: "Paired." });
    assert.deepEqual(flowOutcome({ type: "create_entry" }, {}), { kind: "done", message: "OK" });
  });

  it("ends with an error on any other abort or answer", () => {
    assert.deepEqual(flowOutcome({ type: "abort", reason: "reconfigure_failed" }, RESOURCES), {
      kind: "error",
      message: "reconfigure_failed",
      flowId: null,
    });
    assert.deepEqual(flowOutcome({ type: "form", step_id: "user", flow_id: "f2" }, RESOURCES), {
      kind: "error",
      message: "Unexpected answer: form",
      flowId: "f2",
    });
    assert.deepEqual(flowOutcome(null, RESOURCES), { kind: "error", message: "Unexpected answer: undefined", flowId: null });
  });
});

describe("markdown", () => {
  it("escapes first, then knows bold, code and paragraphs", () => {
    assert.equal(
      markdown("Menu **19**, not `04`.\nNext <b>\n\nNew"),
      "<p>Menu <strong>19</strong>, not <code>04</code>.<br>Next &#60;b&#62;</p><p>New</p>",
    );
  });
});

describe("pairingTexts", () => {
  it("speaks German or English", () => {
    assert.equal(pairingTexts("de-DE"), PAIRING_TEXTS.de);
    assert.equal(pairingTexts("fr"), PAIRING_TEXTS.en);
    assert.equal(pairingTexts(undefined), PAIRING_TEXTS.en);
    assert.match(PAIRING_TEXTS.en.wrongCode("ean_13"), /ean_13/);
    assert.match(PAIRING_TEXTS.de.wrongCode("ean_13"), /ean_13/);
  });
});

// @ts-check
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  CONTENTS,
  DOOR_STYLES,
  GAP,
  W,
  WALLS,
  WALL_COLORS,
  chunks,
  contentArt,
  facade,
  insideColors,
  luminance,
  rowWidth,
  shade,
} from "../../custom_components/garage_door_ble/frontend/garage-door-art.js";

/** @type {import("../../custom_components/garage_door_ble/frontend/garage-door-art.js").Look} */
const LOOK = {
  wall: "brick",
  wallColor: WALL_COLORS.brick,
  topColor: "#c9c9c4",
  floorColor: "#4a4f55",
  doorColor: "#3a4048",
  doorStyle: "sectional",
};

describe("shade", () => {
  it("lightens, darkens and stays in range", () => {
    assert.equal(shade("#808080", 0), "#808080");
    assert.equal(shade("#808080", 0.5), "#c0c0c0");
    assert.equal(shade("#808080", -0.5), "#404040");
    assert.equal(shade("#ffffff", 1), "#ffffff");
    assert.equal(shade("#000000", -1), "#000000");
  });
});

describe("luminance and insideColors", () => {
  it("knows light from dark", () => {
    assert.equal(luminance("#000000"), 0);
    assert.equal(Math.round(luminance("#ffffff") * 100), 100);
  });

  it("makes the inside contrast with the door", () => {
    const dark = insideColors("#2a2e33");
    const light = insideColors("#f0f0f0");
    assert.ok(luminance(dark.top) > luminance(light.top), "dark door, light inside");
    assert.ok(luminance(dark.tyre) < luminance(dark.top), "tyres visible on a light inside");
    assert.ok(luminance(light.tyre) > luminance(light.bottom), "tyres visible on a dark inside");
  });
});

describe("chunks", () => {
  /** @type {[number, boolean, number[]][]} */
  const cases = [
    [1, true, [1]],
    [3, true, [3]],
    [4, true, [2, 2]],
    [5, true, [3, 2]],
    [6, true, [3, 3]],
    [4, false, [4]],
    [6, false, [6]],
    [0, false, []],
  ];
  for (const [count, narrow, sizes] of cases) {
    it(`puts ${count} doors in rows of ${sizes.join("+") || "nothing"}${narrow ? " when narrow" : ""}`, () => {
      const rows = chunks(count, narrow);
      assert.deepEqual(
        rows.map((row) => row.length),
        sizes,
      );
      assert.deepEqual(rows.flat(), Array.from({ length: count }, (_, i) => i));
    });
  }
});

describe("rowWidth", () => {
  it("has a gap before, between and after the doors", () => {
    assert.equal(rowWidth(2), 3 * GAP + 2 * W);
  });
});

describe("contentArt", () => {
  it("draws nothing for an empty garage and something for each content", () => {
    assert.equal(contentArt("none", "#ff0000", "#000000", "b"), "");
    for (const content of CONTENTS.filter((c) => c !== "none")) {
      const art = contentArt(content, "#ff0000", "#000000", "b");
      assert.match(art, /url\(#b\)/, content);
      assert.match(art, content === "junk" ? /#ff0000/ : /#ff0000|#b20000/, content);
    }
  });
});

describe("facade", () => {
  it("draws each door with its index, its content and ids unique to this SVG", () => {
    const svg = facade(
      [
        { index: 3, content: "car", color: "#123456" },
        { index: 4, content: "none", color: "#123456" },
      ],
      LOOK,
      "r1",
    );
    assert.match(svg, new RegExp(`viewBox="0 0 ${rowWidth(2)} `));
    assert.deepEqual(
      [...svg.matchAll(/<g class="door" data-i="(\d)"/g)].map((m) => m[1]),
      ["3", "4"],
    );
    assert.match(svg, /#123456/);
    const ids = [...svg.matchAll(/ id="([^"]+)"/g)].map((m) => m[1]);
    assert.ok(ids.length > 10);
    assert.ok(ids.every((id) => id?.startsWith("r1-")));
    assert.equal(new Set(ids).size, ids.length);
  });

  it("draws every wall and door style differently", () => {
    const one = [{ index: 0, content: /** @type {const} */ ("none"), color: "#000000" }];
    const walls = WALLS.map((wall) => facade(one, { ...LOOK, wall }, "x"));
    const styles = DOOR_STYLES.map((doorStyle) => facade(one, { ...LOOK, doorStyle }, "x"));
    assert.equal(new Set(walls).size, WALLS.length);
    assert.equal(new Set(styles).size, DOOR_STYLES.length);
  });

  it("uses the colours of the look", () => {
    const svg = facade([], { ...LOOK, topColor: "#abcdef", floorColor: "#fedcba" }, "x");
    assert.match(svg, /fill="#abcdef"/);
    assert.match(svg, /stop-color="#fedcba"/);
  });
});

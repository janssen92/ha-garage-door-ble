// @ts-check
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { either, excludedLines, executed, mergeByFile, missedLines } from "../../scripts/e2e-coverage.js";

describe("executed", () => {
  it("takes the count of the innermost range", () => {
    const ran = executed(10, [
      { ranges: [{ startOffset: 0, endOffset: 10, count: 1 }, { startOffset: 4, endOffset: 6, count: 0 }] },
      { ranges: [{ startOffset: 5, endOffset: 6, count: 2 }] },
    ]);
    assert.deepEqual(ran.map(Number).join(""), "1111011111");
  });
});

describe("either", () => {
  it("counts what any test ran", () => {
    assert.deepEqual(either([true, false, false], [false, false, true]), [true, false, true]);
  });
});

describe("excludedLines", () => {
  it("finds the regions, an open one up to the end", () => {
    const source = ["a", "/* node:coverage disable */", "b", "/* node:coverage enable */", "c", "/* node:coverage disable */", "d"];
    assert.deepEqual(excludedLines(source.join("\n")), [
      [2, 4],
      [6, 7],
    ]);
  });
});

describe("missedLines", () => {
  const source = ["x();", "/* node:coverage disable */", "  // why", "  run();", "  skip();", "", "/* node:coverage enable */"].join("\n");
  const offsetOf = (/** @type {string} */ text) => source.indexOf(text);

  it("reports code lines in a region whose first character did not run, not comments or blanks", () => {
    const ran = Array.from({ length: source.length }, () => false);
    ran.fill(true, offsetOf("run();"), offsetOf("run();") + 6);
    assert.deepEqual(missedLines(source, ran), [5]);
  });

  it("ignores code outside the regions", () => {
    assert.deepEqual(missedLines("x();\ny();", [false]), []);
  });
});

describe("mergeByFile", () => {
  it("joins the tests' runs of a file, whatever the query, and skips entries without source", () => {
    const source = "ab";
    const files = mergeByFile([
      { url: "http://h/x/a.js?v=1", source, functions: [{ ranges: [{ startOffset: 0, endOffset: 1, count: 1 }] }] },
      { url: "http://h/x/a.js", source, functions: [{ ranges: [{ startOffset: 1, endOffset: 2, count: 1 }] }] },
      { url: "http://h/x/b.js", functions: [] },
    ]);
    assert.deepEqual([...files.keys()], ["x/a.js"]);
    assert.deepEqual(files.get("x/a.js")?.ran, [true, true]);
  });
});

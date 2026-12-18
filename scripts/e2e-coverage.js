// @ts-check
// The custom elements are left out of the node coverage (`node:coverage disable`): they need a browser.
// This checks that the Playwright tests run every line of them instead.
import { readFile, readdir } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

export const COVERAGE_DIR = "test-results/e2e-coverage";

/** @typedef {{ startOffset: number, endOffset: number, count: number }} Range */
/** @typedef {{ url: string, source?: string, functions: { ranges: Range[] }[] }} Entry */

/**
 * V8 nests block ranges inside function ranges: the innermost range holds the count.
 * @param {number} length @param {Entry["functions"]} functions @returns {boolean[]}
 */
export function executed(length, functions) {
  const ranges = functions.flatMap((fn) => fn.ranges);
  ranges.sort((a, b) => b.endOffset - b.startOffset - (a.endOffset - a.startOffset));
  /** @type {boolean[]} */
  const ran = Array.from({ length }, () => false);
  for (const range of ranges) ran.fill(range.count > 0, range.startOffset, Math.min(range.endOffset, length));
  return ran;
}

/** @param {boolean[]} a @param {boolean[]} b @returns {boolean[]} */
export function either(a, b) {
  return a.map((ran, i) => ran || b[i] === true);
}

/** @param {string} source @returns {[number, number][]} 1-based line ranges, inclusive */
export function excludedLines(source) {
  const lines = source.split("\n");
  /** @type {[number, number][]} */
  const regions = [];
  let start = 0;
  lines.forEach((line, i) => {
    if (line.includes("node:coverage disable")) start = i + 1;
    if (line.includes("node:coverage enable") && start) {
      regions.push([start, i + 1]);
      start = 0;
    }
  });
  if (start) regions.push([start, lines.length]);
  return regions;
}

/** @param {string} source @param {boolean[]} ran @returns {number[]} 1-based */
export function missedLines(source, ran) {
  /** @type {number[]} */
  const missed = [];
  let offset = 0;
  const regions = excludedLines(source);
  source.split("\n").forEach((line, i) => {
    const code = line.search(/\S/);
    const comment = /^\s*(\/\/|\/\*|\*)/.test(line);
    const inRegion = regions.some(([from, to]) => i + 1 > from && i + 1 < to);
    if (inRegion && code >= 0 && !comment && !ran[offset + code]) missed.push(i + 1);
    offset += line.length + 1;
  });
  return missed;
}

/** @param {Entry[]} entries @returns {Map<string, { source: string, ran: boolean[] }>} by file path */
export function mergeByFile(entries) {
  /** @type {Map<string, { source: string, ran: boolean[] }>} */
  const files = new Map();
  for (const entry of entries) {
    if (entry.source === undefined) continue;
    const path = new URL(entry.url).pathname.replace(/^\//, "");
    const ran = executed(entry.source.length, entry.functions);
    const known = files.get(path);
    files.set(path, { source: entry.source, ran: known ? either(known.ran, ran) : ran });
  }
  return files;
}

async function main() {
  const names = await readdir(COVERAGE_DIR);
  /** @type {Entry[]} */
  const entries = [];
  for (const name of names) entries.push(...JSON.parse(await readFile(join(COVERAGE_DIR, name), "utf8")));
  const files = mergeByFile(entries);
  const frontend = "custom_components/garage_door_ble/frontend";
  let failed = false;
  for (const name of await readdir(frontend)) {
    const path = `${frontend}/${name}`;
    const source = await readFile(path, "utf8");
    if (excludedLines(source).length === 0) continue;
    const measured = files.get(path);
    const missed = measured ? missedLines(source, measured.source === source ? measured.ran : []) : [0];
    if (missed.length === 0) continue;
    failed = true;
    console.error(`${path}: lines not run by the e2e tests: ${missed.join(", ")}`);
  }
  process.exitCode = failed ? 1 : 0;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await main();

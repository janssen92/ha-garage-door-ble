// @ts-check
// Serves the files of the browser tests: ES modules do not load from file:// URLs.
// Only a fixed list of files, read once at start; a request never becomes a path.
import { readFileSync, readdirSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, resolve } from "node:path";

const ROOT = resolve(import.meta.dirname, "../..");
const TYPES = { ".html": "text/html", ".js": "text/javascript" };
const DIRS = ["tests/e2e", "custom_components/garage_door_ble/frontend"];
const port = Number(process.env["PORT"] ?? 4173);

/** @type {Map<string, { type: string, body: Buffer }>} URL path → file */
const FILES = new Map();
for (const dir of DIRS) {
  for (const name of readdirSync(join(ROOT, dir))) {
    const type = TYPES[/** @type {keyof typeof TYPES} */ (extname(name))];
    if (type) FILES.set(`/${dir}/${name}`, { type, body: readFileSync(join(ROOT, dir, name)) });
  }
}

createServer((request, response) => {
  const file = FILES.get((request.url ?? "/").split("?", 1)[0] ?? "");
  if (!file) {
    response.writeHead(404).end();
    return;
  }
  response.writeHead(200, { "content-type": file.type }).end(file.body);
}).listen(port, "127.0.0.1");

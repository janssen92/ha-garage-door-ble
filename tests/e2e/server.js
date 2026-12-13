// @ts-check
// Serves the repository for the browser tests: ES modules do not load from file:// URLs.
import { createReadStream, statSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, normalize, resolve } from "node:path";

const ROOT = resolve(import.meta.dirname, "../..");
const TYPES = { ".html": "text/html", ".js": "text/javascript" };
const port = Number(process.env["PORT"] ?? 4173);

createServer((request, response) => {
  const path = normalize(decodeURIComponent(new URL(request.url ?? "/", "http://x").pathname));
  const file = join(ROOT, path);
  const type = TYPES[/** @type {keyof typeof TYPES} */ (extname(file))];
  if (!file.startsWith(ROOT) || !type || !statSync(file, { throwIfNoEntry: false })?.isFile()) {
    response.writeHead(404).end();
    return;
  }
  response.writeHead(200, { "content-type": type });
  createReadStream(file).pipe(response);
}).listen(port, "127.0.0.1");

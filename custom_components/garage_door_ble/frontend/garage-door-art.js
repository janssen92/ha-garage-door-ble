// @ts-check
/**
 * The drawing of the card: a wall with the doors, as SVG text. Pure functions only, no Home Assistant.
 *
 * Coordinates: each door is W × H, GAP apart; the wall starts at y = 0, the doors at TOP, the floor at BASE.
 * Inside a door y = H is the floor, so whatever stands in the garage is drawn up from there.
 */

export const W = 230;
export const H = 190;
export const GAP = 30;
export const TOP = 44;
export const BASE = TOP + H;
/** How far the leaf goes up at 100 % (a little stays visible under the lintel). */
export const LIFT = H - 6;

/** @typedef {"brick" | "plaster" | "wood"} Wall */
/** @typedef {"sectional" | "ribbed" | "cassette"} DoorStyle */
/** @typedef {"none" | "car" | "retro" | "suv" | "van" | "bikes" | "junk"} Content */

/** @type {readonly Wall[]} */
export const WALLS = ["brick", "plaster", "wood"];
/** @type {readonly DoorStyle[]} */
export const DOOR_STYLES = ["sectional", "ribbed", "cassette"];
/** `junk` is the easter egg: valid in YAML, not offered in the editor. */
/** @type {readonly Content[]} */
export const CONTENTS = ["none", "car", "retro", "suv", "van", "bikes", "junk"];

/** @type {Record<Wall, string>} */
export const WALL_COLORS = { brick: "#8c4a3c", plaster: "#d8d2c4", wood: "#7a5a3a" };

/**
 * @typedef {{
 *   wall: Wall, wallColor: string, topColor: string, floorColor: string, doorColor: string, doorStyle: DoorStyle,
 * }} Look
 * @typedef {{ index: number, content: Content, color: string }} Slot
 */

/**
 * @param {string} hex `#rrggbb`
 * @returns {[number, number, number]}
 */
function rgb(hex) {
  const c = Number.parseInt(hex.slice(1), 16);
  return [c >> 16, (c >> 8) & 255, c & 255];
}

/**
 * Lighter (f > 0) or darker (f < 0) by the fraction f.
 * @param {string} hex `#rrggbb`
 * @param {number} f -1 … 1
 * @returns {string}
 */
export function shade(hex, f) {
  /** @param {number} v */
  const k = (v) => Math.max(0, Math.min(255, Math.round(f < 0 ? v * (1 + f) : v + (255 - v) * f)));
  const [r, g, b] = rgb(hex);
  return `#${((k(r) << 16) | (k(g) << 8) | k(b)).toString(16).padStart(6, "0")}`;
}

/**
 * Relative brightness 0 … 1.
 * @param {string} hex `#rrggbb`
 * @returns {number}
 */
export function luminance(hex) {
  const [r, g, b] = rgb(hex);
  return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
}

/**
 * The inside of the garage contrasts with the leaf, so open and closed are easy to tell apart.
 * @param {string} doorColor
 * @returns {{ top: string, bottom: string, tyre: string }}
 */
export function insideColors(doorColor) {
  return luminance(doorColor) < 0.5
    ? { top: "#9aa1a8", bottom: "#d4d8dc", tyre: "#1d2126" }
    : { top: "#15191e", bottom: "#2a3038", tyre: "#8a9098" };
}

/**
 * The doors in rows: up to 6 side by side, up to 3 on a narrow card; rows as even as possible.
 * @param {number} count
 * @param {boolean} narrow
 * @returns {number[][]} the indexes per row
 */
export function chunks(count, narrow) {
  const per = narrow ? 3 : 6;
  const size = Math.ceil(count / Math.ceil(count / per));
  /** @type {number[][]} */
  const rows = [];
  for (let start = 0; start < count; start += size) {
    rows.push(Array.from({ length: Math.min(size, count - start) }, (_, k) => start + k));
  }
  return rows;
}

/**
 * Width of a row of n doors, in drawing units.
 * @param {number} n
 * @returns {number}
 */
export function rowWidth(n) {
  return GAP + n * (W + GAP);
}

/**
 * @param {string} id
 * @param {Wall} wall
 * @param {string} col
 * @returns {string}
 */
function wallPattern(id, wall, col) {
  const d = shade(col, -0.25);
  const l = shade(col, 0.12);
  if (wall === "brick") {
    return `<pattern id="${id}" width="44" height="18" patternUnits="userSpaceOnUse">
      <rect width="44" height="18" fill="${col}"/><rect x="1" y="1" width="20" height="7" fill="${l}" opacity=".25"/>
      <path d="M0 .5H44M0 9.5H44M22 0V9M0 9V18M44 9V18M11 9V18M33 9V18" stroke="${d}" stroke-width="1.6"/></pattern>`;
  }
  if (wall === "wood") {
    return `<pattern id="${id}" width="200" height="16" patternUnits="userSpaceOnUse">
      <rect width="200" height="16" fill="${col}"/><path d="M0 15.5H200" stroke="${d}" stroke-width="1.5"/>
      <path d="M10 6Q60 3 110 7T200 5" stroke="${l}" stroke-width=".7" fill="none" opacity=".5"/></pattern>`;
  }
  return `<pattern id="${id}" width="60" height="60" patternUnits="userSpaceOnUse">
      <rect width="60" height="60" fill="${col}"/><circle cx="13" cy="17" r=".9" fill="${d}" opacity=".5"/>
      <circle cx="41" cy="44" r=".8" fill="${l}" opacity=".6"/><circle cx="50" cy="9" r=".7" fill="${d}" opacity=".4"/></pattern>`;
}

/**
 * @param {string} id
 * @param {DoorStyle} style
 * @param {string} col
 * @returns {string}
 */
function leafPattern(id, style, col) {
  const d = shade(col, -0.35);
  const l = shade(col, 0.18);
  if (style === "ribbed") {
    return `<pattern id="${id}" width="12" height="38" patternUnits="userSpaceOnUse">
      <rect width="12" height="38" fill="${col}"/><path d="M0 9.5H12M0 19H12M0 28.5H12" stroke="${d}" stroke-width=".9" opacity=".6"/>
      <path d="M0 37H12" stroke="${d}" stroke-width="2"/><path d="M0 1H12" stroke="${l}" stroke-width="1" opacity=".5"/></pattern>`;
  }
  if (style === "cassette") {
    return `<pattern id="${id}" width="47.5" height="38" patternUnits="userSpaceOnUse">
      <rect width="47.5" height="38" fill="${col}"/><rect x="5" y="6" width="37.5" height="25" rx="2" fill="${shade(col, 0.06)}" stroke="${d}" stroke-width="1.2"/>
      <path d="M0 37H47.5" stroke="${d}" stroke-width="2"/></pattern>`;
  }
  return `<pattern id="${id}" width="12" height="38" patternUnits="userSpaceOnUse">
      <rect width="12" height="38" fill="${col}"/><path d="M0 37H12" stroke="${d}" stroke-width="2.2"/><path d="M0 1H12" stroke="${l}" stroke-width="1" opacity=".45"/></pattern>`;
}

/** Front view of a car: width, body and cabin height, half the roof width as a share of the width. */
const CARS = {
  car: { w: 150, body: 36, cabin: 40, roof: 0.3 },
  suv: { w: 168, body: 48, cabin: 46, roof: 0.36 },
  van: { w: 176, body: 60, cabin: 74, roof: 0.44 },
};

/**
 * @param {{ w: number, body: number, cabin: number, roof: number }} c
 * @param {string} col
 * @returns {string}
 */
function car(c, col) {
  const cx = W / 2;
  const d = shade(col, -0.3);
  const l = shade(col, 0.25);
  const x0 = cx - c.w / 2;
  const yb = H - 10 - c.body;
  const yt = yb - c.cabin;
  const rw = c.w * c.roof;
  return `<rect x="${x0 + 8}" y="${H - 16}" width="24" height="15" rx="4" fill="#15181c"/><rect x="${x0 + c.w - 32}" y="${H - 16}" width="24" height="15" rx="4" fill="#15181c"/>
    <path d="M${x0 + 12} ${yb + 2}L${cx - rw} ${yt}Q${cx} ${yt - 4} ${cx + rw} ${yt}L${x0 + c.w - 12} ${yb + 2}Z" fill="${d}"/>
    <path d="M${x0 + 20} ${yb}L${cx - rw + 5} ${yt + 6}H${cx + rw - 5}L${x0 + c.w - 20} ${yb}Z" fill="#2b3a48"/>
    <path d="M${cx - rw + 8} ${yt + 8}L${cx - rw + 22} ${yt + 8}L${x0 + 40} ${yb - 2}L${x0 + 26} ${yb - 2}Z" fill="#fff" opacity=".12"/>
    <rect x="${x0 - 6}" y="${yb - 4}" width="12" height="8" rx="3" fill="${d}"/><rect x="${x0 + c.w - 6}" y="${yb - 4}" width="12" height="8" rx="3" fill="${d}"/>
    <rect x="${x0}" y="${yb}" width="${c.w}" height="${c.body}" rx="10" fill="${col}"/>
    <rect x="${x0}" y="${yb}" width="${c.w}" height="4" rx="2" fill="${l}" opacity=".5"/>
    <rect x="${x0 + 8}" y="${yb + 8}" width="${c.w * 0.2}" height="9" rx="4" fill="#f4f1de"/><rect x="${x0 + c.w * 0.8 - 8}" y="${yb + 8}" width="${c.w * 0.2}" height="9" rx="4" fill="#f4f1de"/>
    <rect x="${cx - c.w * 0.22}" y="${yb + 9}" width="${c.w * 0.44}" height="${Math.min(14, c.body - 22)}" rx="3" fill="${d}"/>
    <rect x="${cx - 20}" y="${yb + c.body - 13}" width="40" height="9" rx="1.5" fill="#f2f2ee" stroke="#333" stroke-width=".8"/>`;
}

/**
 * Small retro car: short and wide, round headlights, white roof, black wheel arches.
 * @param {string} col
 * @returns {string}
 */
function retro(col) {
  const cx = W / 2;
  const w = 138;
  const body = 40;
  const rw = 44;
  const x0 = cx - w / 2;
  const yb = H - 12 - body;
  const yt = yb - 34;
  const d = shade(col, -0.3);
  /** @param {number} x @param {number} dir */
  const arch = (x, dir) =>
    `<path d="M${x - 3 * dir} ${H - 10}V${yb + body - 18}Q${x - 3 * dir} ${yb + body - 26} ${x + 8 * dir} ${yb + body - 26}H${x + 20 * dir}V${H - 10}Z" fill="#1b1e22"/>`;
  /** @param {number} x */
  const lamp = (x) => `<circle cx="${x}" cy="${yb + 14}" r="11" fill="#d8dadc"/><circle cx="${x}" cy="${yb + 14}" r="8" fill="#f8f4dc"/>`;
  return `<rect x="${x0 + 6}" y="${H - 16}" width="22" height="15" rx="4" fill="#15181c"/><rect x="${x0 + w - 28}" y="${H - 16}" width="22" height="15" rx="4" fill="#15181c"/>
    <path d="M${x0 + 10} ${yb + 2}L${cx - rw} ${yt}H${cx + rw}L${x0 + w - 10} ${yb + 2}Z" fill="${d}"/>
    <path d="M${x0 + 18} ${yb}L${cx - rw + 5} ${yt + 5}H${cx + rw - 5}L${x0 + w - 18} ${yb}Z" fill="#2b3a48"/>
    <path d="M${cx - rw + 9} ${yt + 7}H${cx - rw + 20}L${x0 + 34} ${yb - 2}H${x0 + 24}Z" fill="#fff" opacity=".12"/>
    <rect x="${cx - rw - 7}" y="${yt - 7}" width="${2 * rw + 14}" height="9" rx="4.5" fill="#f2f2ee"/>
    <rect x="${x0 - 5}" y="${yb - 3}" width="10" height="7" rx="3" fill="#f2f2ee"/><rect x="${x0 + w - 5}" y="${yb - 3}" width="10" height="7" rx="3" fill="#f2f2ee"/>
    <rect x="${x0}" y="${yb}" width="${w}" height="${body}" rx="14" fill="${col}"/>
    ${arch(x0, 1)}${arch(x0 + w, -1)}${lamp(x0 + 24)}${lamp(x0 + w - 24)}
    <path d="M${cx - 22} ${yb + 8}H${cx + 22}L${cx + 26} ${yb + 16}L${cx + 20} ${yb + 24}H${cx - 20}L${cx - 26} ${yb + 16}Z" fill="#1b1e22" stroke="#c8cacc" stroke-width="1.5"/>
    <rect x="${x0 + 2}" y="${yb + body - 10}" width="${w - 4}" height="4" rx="2" fill="#c8cacc"/>
    <rect x="${cx - 17}" y="${yb + body - 9}" width="34" height="8" rx="1.5" fill="#f2f2ee" stroke="#333" stroke-width=".8"/>`;
}

/**
 * Two bicycles from the side.
 * @param {string} col
 * @param {string} tyre
 * @returns {string}
 */
function bikes(col, tyre) {
  /** @param {number} x @param {number} y @param {number} s @param {string} c */
  const bike = (x, y, s, c) =>
    `<g transform="translate(${x},${y}) scale(${s})" stroke="${c}" stroke-width="3.2" fill="none" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="-26" cy="0" r="19" stroke="${tyre}" stroke-width="4"/><circle cx="26" cy="0" r="19" stroke="${tyre}" stroke-width="4"/>
      <path d="M-26 0L-8 -30H20L26 0M-26 0L2 0L-8 -30M2 0L20 -30M-12 -38H-2M20 -30L17 -42M12 -42H23"/></g>`;
  return bike(W / 2 - 34, H - 22, 0.95, shade(col, -0.15)) + bike(W / 2 + 30, H - 20, 1.05, col);
}

/**
 * Ladder, boxes, a stack of tyres, a paint bucket in the chosen colour, and a cat.
 * @param {string} col
 * @returns {string}
 */
function junk(col) {
  const rungs = [0, 1, 2, 3, 4, 5]
    .map((k) => {
      const y = 176 - k * 22;
      const t = (190 - y) / 130;
      return `M${118 + 20 * t} ${y}H${140 + 20 * t}`;
    })
    .join("");
  const tyres = [0, 1, 2]
    .map((k) => `<rect x="162" y="${176 - k * 14}" width="50" height="14" rx="6" fill="#202326" stroke="#34383d" stroke-width="1.5"/>`)
    .join("");
  return `<g stroke="#9aa0a6" stroke-width="3.5" stroke-linecap="round"><path d="M118 190L138 60M140 190L160 60"/><path d="${rungs}" stroke-width="2.5"/></g>
    <rect x="26" y="140" width="66" height="50" fill="#a9824f"/><path d="M26 152H92M59 140V152" stroke="#d9c28f" stroke-width="5" opacity=".8"/>
    <g transform="rotate(-4 64 122)"><rect x="36" y="104" width="50" height="37" fill="#c29a66"/><path d="M36 113H86" stroke="#e3cf9f" stroke-width="4" opacity=".8"/></g>
    ${tyres}<ellipse cx="187" cy="148" rx="14" ry="3" fill="#34383d"/>
    <rect x="98" y="168" width="24" height="22" rx="2" fill="${col}"/><rect x="96" y="165" width="28" height="5" rx="2" fill="${shade(col, -0.3)}"/>
    <path d="M100 168Q110 156 120 168" stroke="#777" stroke-width="1.5" fill="none"/>
    <g transform="translate(70 101)" fill="#17191c"><ellipse cx="0" cy="-8" rx="13" ry="9"/><circle cx="-12" cy="-18" r="7.5"/>
      <path d="M-18 -22L-17 -31L-11 -25ZM-6 -22L-7 -31L-12 -25Z"/><path d="M12 -6Q24 -4 20 -20" stroke="#17191c" stroke-width="3.5" fill="none" stroke-linecap="round"/>
      <circle cx="-15" cy="-18" r="1.8" fill="#c6f04a"/><circle cx="-9" cy="-18" r="1.8" fill="#c6f04a"/></g>`;
}

/**
 * What stands in the garage, with its shadow; nothing for `none`.
 * @param {Content} content
 * @param {string} col
 * @param {string} tyre
 * @param {string} blur id of the blur filter
 * @returns {string}
 */
export function contentArt(content, col, tyre, blur) {
  if (content === "none") return "";
  const shadow = `<ellipse cx="${W / 2}" cy="${H - 2}" rx="${W * 0.36}" ry="5" fill="#000" opacity=".35" filter="url(#${blur})"/>`;
  if (content === "retro") return shadow + retro(col);
  if (content === "bikes") return shadow + bikes(col, tyre);
  if (content === "junk") return shadow + junk(col);
  return shadow + car(CARS[content], col);
}

/**
 * One row of doors as an SVG. The parts that change with the state are driven by CSS classes and the custom
 * property `--lift` on each `.door` (see the card's style), so the SVG itself only changes with the look.
 * @param {Slot[]} slots
 * @param {Look} look
 * @param {string} id unique prefix for the ids inside this SVG
 * @returns {string}
 */
export function facade(slots, look, id) {
  const width = rowWidth(slots.length);
  const inside = insideColors(look.doorColor);
  const ids = {
    wall: `${id}-wall`,
    leaf: `${id}-leaf`,
    inside: `${id}-inside`,
    floor: `${id}-floor`,
    cone: `${id}-cone`,
    pool: `${id}-pool`,
    glow: `${id}-glow`,
    drop: `${id}-drop`,
    blur: `${id}-blur`,
    shine: `${id}-shine`,
  };
  const defs = `<defs>${wallPattern(ids.wall, look.wall, look.wallColor)}${leafPattern(ids.leaf, look.doorStyle, look.doorColor)}
    <linearGradient id="${ids.inside}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${inside.top}"/><stop offset="1" stop-color="${inside.bottom}"/></linearGradient>
    <linearGradient id="${ids.floor}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${look.floorColor}"/><stop offset="1" stop-color="${shade(look.floorColor, -0.4)}"/></linearGradient>
    <linearGradient id="${ids.cone}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff3c4" stop-opacity=".55"/><stop offset="1" stop-color="#fff3c4" stop-opacity=".05"/></linearGradient>
    <radialGradient id="${ids.pool}"><stop offset="0" stop-color="#fff3c4" stop-opacity=".45"/><stop offset="1" stop-color="#fff3c4" stop-opacity="0"/></radialGradient>
    <radialGradient id="${ids.glow}"><stop offset="0" stop-color="#ffe08a" stop-opacity=".55"/><stop offset="1" stop-color="#ffe08a" stop-opacity="0"/></radialGradient>
    <linearGradient id="${ids.drop}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#000" stop-opacity=".45"/><stop offset="1" stop-color="#000" stop-opacity="0"/></linearGradient>
    <filter id="${ids.blur}" x="-1" y="-1" width="3" height="3"><feGaussianBlur stdDeviation="4"/></filter>
    <linearGradient id="${ids.shine}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".10"/><stop offset=".5" stop-color="#fff" stop-opacity="0"/></linearGradient>
  </defs>`;
  const wall = `<rect x="0" y="22" width="${width}" height="${BASE - 22}" fill="url(#${ids.wall})"/>
  <rect x="0" y="12" width="${width}" height="12" fill="${look.topColor}"/><rect x="0" y="22" width="${width}" height="4" fill="#000" opacity=".25"/>
  <rect x="0" y="${BASE}" width="${width}" height="26" fill="url(#${ids.floor})"/>
  <rect class="veil" x="0" y="0" width="${width}" height="${BASE + 26}" fill="#0a1428"/>`;
  const doors = slots.map((slot, k) => {
    const x = GAP + k * (W + GAP);
    const clip = `${id}-c${slot.index}`;
    return `<g class="door" data-i="${slot.index}" transform="translate(${x},${TOP})">
      <rect x="-8" y="-8" width="${W + 16}" height="${H + 8}" fill="${shade(look.wallColor, -0.45)}" opacity=".55"/>
      <clipPath id="${clip}"><rect width="${W}" height="${H}"/></clipPath>
      <g clip-path="url(#${clip})">
        <rect width="${W}" height="${H}" fill="url(#${ids.inside})"/>
        <path d="M0 0H${W}L${W - 16} 12H16Z" fill="#000" opacity=".28"/>
        <path d="M0 0L16 12V${H - 8}L0 ${H}Z M${W} 0L${W - 16} 12V${H - 8}L${W} ${H}Z" fill="#000" opacity=".14"/>
        <path d="M16 ${H - 8}H${W - 16}L${W} ${H}H0Z" fill="#000" opacity=".1"/>
        <ellipse class="lamp" cx="${W / 2}" cy="10" rx="${W * 0.6}" ry="${H * 0.7}" fill="url(#${ids.glow})"/>
        <ellipse class="lamp" cx="${W / 2}" cy="${H - 2}" rx="${W * 0.42}" ry="14" fill="url(#${ids.pool})"/>
        ${contentArt(slot.content, slot.color, inside.tyre, ids.blur)}
        <rect class="dark" width="${W}" height="${H}" fill="#05080d"/>
        <rect class="tint" width="${W}" height="${H}"/>
        <path class="lamp" d="M${W / 2 - 14} 8L${W / 2 + 14} 8L${W * 0.9} ${H}L${W * 0.1} ${H}Z" fill="url(#${ids.cone})"/>
        <rect class="lamp" x="${W / 2 - 16}" y="4" width="32" height="5" rx="2" fill="#ffe08a"/>
        <g class="leaf"><rect y="${H}" width="${W}" height="14" fill="url(#${ids.drop})"/>
          <rect width="${W}" height="${H}" fill="url(#${ids.leaf})"/><rect width="${W}" height="${H}" fill="url(#${ids.shine})"/>
          <rect class="veil" width="${W}" height="${H}" fill="#0a1428"/>
          <rect x="${W / 2 - 18}" y="${H - 16}" width="36" height="5" rx="2.5" fill="#000" opacity=".35"/></g>
      </g>
      <g class="beacon"><circle class="halo" cx="${W - 16}" cy="-12" r="14" filter="url(#${ids.blur})"/>
        <rect x="${W - 24}" y="-9" width="16" height="3" rx="1" fill="#2a2e33"/><path class="dome" d="M${W - 22} -9A6 6 0 0 1 ${W - 10} -9Z"/></g>
      <text class="arrow up" x="${W / 2}" y="${H - 12}" text-anchor="middle" font-size="40">▲</text>
      <text class="arrow down" x="${W / 2}" y="42" text-anchor="middle" font-size="40">▼</text>
      <g class="stop" data-c="stop"><circle cx="${W / 2}" cy="${H / 2}" r="50" stroke="#fff" stroke-width="4"/>
        <rect x="${W / 2 - 18}" y="${H / 2 - 18}" width="36" height="36" rx="3" fill="#fff"/></g>
    </g>`;
  });
  return `<svg class="facade" viewBox="0 0 ${width} ${BASE + 26}" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">${defs}${wall}${doors.join("")}</svg>`;
}

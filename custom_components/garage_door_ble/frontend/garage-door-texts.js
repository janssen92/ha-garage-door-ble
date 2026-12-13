// @ts-check
/**
 * The card's texts, in English and German. The languages have the same shape by nature, so this file is left out
 * of the duplication check (.sonarcloud.properties).
 */

export const TEXTS = {
  en: {
    lang: "en",
    title: "Garage",
    doorsTab: "Doors",
    settingsTab: "Settings",
    noDoors: "No garage doors of the integration Garage Door BLE found.",
    acknowledge: "Acknowledge",
    acknowledgeAll: "Acknowledge all",
    stop: "Stop",
    light: "Light",
    open: "Open",
    ventilate: "Air",
    close: "Close",
    openAll: "Open all",
    ventilateAll: "Air all",
    closeAll: "Close all",
    settings: "Open-door alarm",
    operating: "Operating data",
    log: "Events",
    big: { closed: "Closed", open: "Open", ventilating: "Airing", unknown: "–" },
    opening: "opening …",
    closing: "closing …",
    moving: "moving …",
    stopped: "stopped",
    acknowledged: "acknowledged",
    pair: "Pair",
    notPaired: "not paired",
    unreachable: "not reachable",
    level: { closed: "OK", ventilating: "Airing", open: "Open", warning: "Warning", alarm: "Alarm" },
    /** @param {number} minutes */
    since: (minutes) => `for ${minutes} min`,
    /** @param {number} n */
    nAlarm: (n) => `${n} alarm${n > 1 ? "s" : ""}`,
    /** @param {number} n */
    nWarning: (n) => `${n} warning${n > 1 ? "s" : ""}`,
    /** @param {number} n */
    nMoving: (n) => `${n} moving`,
    /** @param {number} n */
    nOpen: (n) => `${n} open`,
    /** @param {number} n */
    nUnknown: (n) => `${n} unknown`,
    allClosed: "All closed",
    form: {
      title: "Title",
      devices: "Doors (up to 6)",
      look: "Look",
      wall: "Wall",
      wall_color: "Wall colour",
      top_color: "Top strip",
      floor_color: "Floor",
      door_color: "Door colour",
      door_style: "Door type",
      door: "Door",
      content: "In the garage",
      color: "Colour",
    },
    wall: { brick: "Brick", plaster: "Plaster", wood: "Wood" },
    doorStyle: { sectional: "Sectional (panels)", ribbed: "Sectional (ribbed)", cassette: "Cassettes" },
    content: {
      none: "empty",
      car: "Small car",
      retro: "Retro small car",
      suv: "SUV / estate",
      van: "Van",
      bikes: "Bicycles",
      junk: "Junk",
    },
  },
  de: {
    lang: "de",
    title: "Garage",
    doorsTab: "Tore",
    settingsTab: "Einstellungen",
    noDoors: "Keine Tore der Integration Garage Door BLE gefunden.",
    acknowledge: "Quittieren",
    acknowledgeAll: "Alle quittieren",
    stop: "Stopp",
    light: "Licht",
    open: "Auf",
    ventilate: "Lüften",
    close: "Zu",
    openAll: "Alle öffnen",
    ventilateAll: "Alle lüften",
    closeAll: "Alle schließen",
    settings: "Tor-offen-Alarm",
    operating: "Betriebsdaten",
    log: "Ereignisse",
    big: { closed: "Zu", open: "Offen", ventilating: "Lüften", unknown: "–" },
    opening: "öffnet …",
    closing: "schließt …",
    moving: "fährt …",
    stopped: "angehalten",
    acknowledged: "quittiert",
    pair: "Koppeln",
    notPaired: "nicht gekoppelt",
    unreachable: "nicht erreichbar",
    level: { closed: "OK", ventilating: "Lüften", open: "Offen", warning: "Warnung", alarm: "Alarm" },
    /** @param {number} minutes */
    since: (minutes) => `seit ${minutes} min`,
    /** @param {number} n */
    nAlarm: (n) => `${n} Alarm`,
    /** @param {number} n */
    nWarning: (n) => `${n} Warnung${n > 1 ? "en" : ""}`,
    /** @param {number} n */
    nMoving: (n) => `${n} ${n > 1 ? "fahren" : "fährt"}`,
    /** @param {number} n */
    nOpen: (n) => `${n} offen`,
    /** @param {number} n */
    nUnknown: (n) => `${n} unbekannt`,
    allClosed: "Alle zu",
    form: {
      title: "Titel",
      devices: "Tore (bis zu 6)",
      look: "Aussehen",
      wall: "Wand",
      wall_color: "Wandfarbe",
      top_color: "Leiste oben",
      floor_color: "Boden",
      door_color: "Torfarbe",
      door_style: "Torart",
      door: "Tor",
      content: "In der Garage",
      color: "Farbe",
    },
    wall: { brick: "Klinker", plaster: "Putz", wood: "Holz" },
    doorStyle: { sectional: "Sektionaltor (Paneele)", ribbed: "Sektionaltor (Sicke)", cassette: "Kassetten" },
    content: {
      none: "leer",
      car: "Kleinwagen",
      retro: "Retro-Kleinwagen",
      suv: "SUV/Kombi",
      van: "Transporter",
      bikes: "Fahrräder",
      junk: "Gerümpel",
    },
  },
};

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

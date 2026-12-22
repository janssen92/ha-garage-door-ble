// What harness.js puts on the test page.
type Hass = import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").Hass;
type EntityState = import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").EntityState;

interface MountOptions {
  /** The user is an admin (default true). */
  admin?: boolean;
  /** Doors (from 1) without a key yet: sensors only. */
  unpaired?: number[];
  /** The page runs in the companion app with its QR scanner. */
  app?: boolean;
  /** Notification card: the saved automation (none: the API answers 404, "unreadable": 500). */
  automation?: Record<string, unknown> | "unreadable";
  /** Notification card: what the integration says about its blueprint (default "current"). */
  blueprint?: "current" | "missing" | "modified";
  /** Notification card: URL paths of the storage dashboards; "garage-doors" is the strategy's. */
  dashboards?: string[];
  /** Notification card: what installing the blueprint answers (default "current"). */
  installs?: "current" | "modified";
  /** Notification card: saving the automation waits for `releaseSave()`. */
  holdSave?: boolean;
  /** Notification card: the chats of a Telegram bot, name by chat ID (default: no bot). */
  chats?: Record<string, string>;
  /** WebSocket message types that fail. */
  failing?: string[];
  /** WebSocket message types that never answer. */
  hanging?: string[];
}

interface Window {
  calls: { domain: string; service: string; data: Record<string, unknown> }[];
  events: string[];
  api: { method: string; path: string; data: Record<string, unknown> | null }[];
  answers: unknown[];
  starts: unknown[];
  app: Record<string, unknown>[];
  ws: Record<string, unknown>[];
  externalBus?: ((message: unknown) => void) | undefined;
  mount(n: number, config?: Record<string, unknown>, states?: Record<string, EntityState>, options?: MountOptions): void;
  mountNotify(n: number, states?: Record<string, EntityState>, options?: MountOptions): void;
  update(states: Record<string, EntityState>): void;
  /** Notification card: the automation as another tab saved it. */
  saveElsewhere(automation: Record<string, unknown>): void;
  /** Notification card: lets a held save finish. */
  releaseSave(): void;
  fakeHass(): Hass;
  /** What a test's fake camera saw. */
  scan?: { formats?: string[]; constraints?: MediaStreamConstraints; detections: number };
  BarcodeDetector?: unknown;
}

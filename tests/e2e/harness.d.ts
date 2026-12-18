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
}

interface Window {
  calls: { domain: string; service: string; data: Record<string, unknown> }[];
  events: string[];
  api: { method: string; path: string; data: Record<string, unknown> | null }[];
  answers: unknown[];
  starts: unknown[];
  app: Record<string, unknown>[];
  externalBus?: ((message: unknown) => void) | undefined;
  mount(n: number, config?: Record<string, unknown>, states?: Record<string, EntityState>, options?: MountOptions): void;
  update(states: Record<string, EntityState>): void;
  fakeHass(): Hass;
  /** What a test's fake camera saw. */
  scan?: { formats?: string[]; constraints?: MediaStreamConstraints; detections: number };
  BarcodeDetector?: unknown;
}

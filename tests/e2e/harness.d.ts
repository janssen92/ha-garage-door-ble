// What harness.js puts on the test page.
type Hass = import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").Hass;
type EntityState = import("../../custom_components/garage_door_ble/frontend/garage-door-ble-card.js").EntityState;

interface Window {
  calls: { domain: string; service: string; data: Record<string, unknown> }[];
  events: string[];
  mount(n: number, config?: Record<string, unknown>, states?: Record<string, EntityState>): void;
  update(states: Record<string, EntityState>): void;
}

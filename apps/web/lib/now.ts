import { MOCK_MODE } from "./env";

/** Mock mode pins "now" next to the fixture timestamps so relative times stay stable. */
export function now(): Date {
  return MOCK_MODE ? new Date("2026-12-19T11:00:00Z") : new Date();
}

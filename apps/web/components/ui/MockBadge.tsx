import { MOCK_MODE } from "@/lib/env";

/** Says plainly that the screen shows fixture data, not a server's. */
export function MockBadge() {
  if (!MOCK_MODE) return null;
  return (
    <span
      title="NEXT_PUBLIC_STACKWEIGHT_MOCK=1: the web app is not connected to a server yet, so it shows fixture data."
      className="mockbadge"
    >
      Mock data
    </span>
  );
}

import { MOCK_MODE } from "@/lib/env";

/** Says plainly that the screen shows fixture data, not a server's. */
export function MockBadge() {
  if (!MOCK_MODE) return null;
  return (
    <span
      title="NEXT_PUBLIC_STACKWEIGHT_MOCK=1: the web app is not connected to a server yet, so it shows fixture data."
      className="inline-flex items-center gap-1.5 rounded-chip border border-dashed border-band-mid px-2 py-0.5 text-micro font-semibold text-band-mid"
    >
      <span aria-hidden className="size-1.5 rounded-full bg-band-mid" />
      Mock data
    </span>
  );
}

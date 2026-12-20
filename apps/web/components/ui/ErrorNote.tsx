"use client";

import { errorMessage } from "@/lib/api/errors";

/** The server's sentence for a failed change, under the control that made it. */
export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="text-caption font-medium text-band-high">
      {errorMessage(error)}
    </p>
  );
}

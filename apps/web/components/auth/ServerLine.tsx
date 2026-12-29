"use client";

import { useAuthConfig } from "@/lib/api/hooks/auth";
import { APP_VERSION } from "@/lib/env";

/** Whether the server answered, and the release the web app was built for. */
export function ServerLine() {
  const config = useAuthConfig();
  const state = config.isSuccess ? "ok" : config.isError ? "down" : "wait";
  return (
    <p className="absolute inset-x-0 bottom-6 flex items-center justify-center gap-2.5 text-caption text-ink-3">
      <span
        aria-hidden
        className={
          state === "ok"
            ? "size-[7px] rounded-full bg-band-low"
            : state === "down"
              ? "size-[7px] rounded-full bg-band-mid"
              : "size-[7px] rounded-full bg-line-strong"
        }
      />
      <span className="mono">
        {state === "ok"
          ? "server answering"
          : state === "down"
            ? "server not answering"
            : "checking the server"}
      </span>
      {APP_VERSION ? (
        <>
          <span aria-hidden>·</span>
          <span className="mono">v{APP_VERSION}</span>
        </>
      ) : null}
    </p>
  );
}

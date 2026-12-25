import { useSyncExternalStore } from "react";

const never = () => () => undefined;

/** This site's address, as somebody would type it into a terminal. */
export function useOrigin(): string {
  return useSyncExternalStore(
    never,
    () => window.location.origin,
    () => "https://stackweight.example",
  );
}

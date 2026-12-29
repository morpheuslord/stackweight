import { useCallback, useEffect, useRef, type RefObject } from "react";

/**
 * A change can take away the very button that made it: "Enter a price" goes once the line has
 * one. The focus would then be lost, so after a call of the second value it moves to the element
 * that has the first as its ref.
 */
export function useKeepFocus<T extends HTMLElement>(): [RefObject<T | null>, () => void] {
  const ref = useRef<T>(null);
  const expected = useRef(false);
  useEffect(() => {
    if (!expected.current || document.activeElement !== document.body) return;
    expected.current = false;
    ref.current?.focus({ preventScroll: true });
  });
  const expect = useCallback(() => {
    expected.current = true;
  }, []);
  return [ref, expect];
}

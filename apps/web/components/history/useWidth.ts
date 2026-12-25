import { useCallback, useEffect, useRef, useState } from "react";

/** The width of an element, kept current. 0 until it is on the page. */
export function useWidth(fallback = 0): [(el: HTMLElement | null) => void, number] {
  const [width, setWidth] = useState(fallback);
  const observer = useRef<ResizeObserver | null>(null);
  useEffect(
    () => () => {
      observer.current?.disconnect();
    },
    [],
  );
  const ref = useCallback((el: HTMLElement | null) => {
    observer.current?.disconnect();
    if (!el) return;
    if (el.clientWidth) setWidth(el.clientWidth);
    observer.current = new ResizeObserver(() => {
      if (el.clientWidth) setWidth(el.clientWidth);
    });
    observer.current.observe(el);
  }, []);
  return [ref, width];
}

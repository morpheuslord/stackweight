"use client";

import { gsap } from "gsap";
import {
  useCallback,
  useLayoutEffect,
  useEffect,
  type RefObject,
  type DependencyList,
} from "react";

/**
 * Interface motion with GSAP. Every animation goes through `animate`, which does nothing when
 * the person asks for reduced motion, so the end state is always the plain rendered state:
 * GSAP only ever animates *from* an offset back to where CSS already put the element.
 * GSAP writes element.style from script, which the Content-Security-Policy allows.
 */

export const reducedMotion = (): boolean =>
  typeof window === "undefined" ||
  typeof window.matchMedia !== "function" ||
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export const EASE = "power3.out";

/** Animates targets from the given values to their CSS state. Returns the tween or null. */
export function animateFrom(
  targets: gsap.TweenTarget,
  vars: gsap.TweenVars,
): gsap.core.Tween | null {
  if (reducedMotion()) return null;
  // Clear only what was animated: Radix and React set other inline styles that must stay.
  return gsap.from(targets, {
    duration: 0.32,
    ease: EASE,
    clearProps: "opacity,transform,translate,scale,rotate",
    ...vars,
  });
}

const useIsoLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

/**
 * Runs `setup` in a GSAP context scoped to `scope` (selector text matches inside it only)
 * and reverts every tween on unmount or when the deps change.
 */
export function useGsap(
  scope: RefObject<HTMLElement | SVGElement | null>,
  setup: (self: gsap.Context) => void,
  deps: DependencyList = [],
): void {
  useIsoLayoutEffect(() => {
    if (!scope.current || reducedMotion()) return;
    const ctx = gsap.context(setup, scope.current);
    return () => {
      ctx.revert();
    };
  }, deps);
}

/** A short rise-and-fade for children marked with data-settle, in document order. */
export function useSettle(scope: RefObject<HTMLElement | null>, deps: DependencyList = []): void {
  useGsap(
    scope,
    () => {
      const items = gsap.utils.toArray<HTMLElement>("[data-settle]");
      if (items.length === 0) return;
      gsap.from(items, {
        opacity: 0,
        y: 6,
        duration: 0.36,
        ease: EASE,
        stagger: 0.035,
        clearProps: "opacity,transform",
      });
    },
    deps,
  );
}

const entered = new WeakSet<Element>();

/**
 * A ref callback that plays an entrance once for each element it is attached to, however often
 * the component renders. For floating things: dialogs, menus, toasts, the command palette.
 */
export function useEnter<T extends Element>(vars: gsap.TweenVars): (el: T | null) => void {
  // The vars are a fixed literal at each call site.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useCallback((el: T | null) => {
    if (!el || entered.has(el)) return;
    entered.add(el);
    animateFrom(el, vars);
  }, []);
}

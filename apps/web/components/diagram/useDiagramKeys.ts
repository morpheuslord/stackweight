"use client";

import { useCallback, type KeyboardEvent, type RefObject } from "react";
import type { Rect } from "@/lib/diagram/hull";
import { ARROW_DIRECTION, nextInDirection } from "@/lib/diagram/keyboard";
import type { FlowNode } from "@/lib/diagram/types";

interface Options {
  wrapper: RefObject<HTMLDivElement | null>;
  nodes: FlowNode[];
  rects: Map<string, Rect>;
  selectable: Set<string | undefined>;
  selected: string | null;
  onSelect: (id: string | null) => void;
  onOpen: () => void;
}

/**
 * Keyboard use of the diagram: arrow keys move the selection to the nearest resource in
 * that direction (and focus it), Enter opens the inspector, Escape clears the selection.
 */
export function useDiagramKeys({
  wrapper,
  nodes,
  rects,
  selectable,
  selected,
  onSelect,
  onOpen,
}: Options) {
  const focusNode = useCallback(
    (id: string): boolean => {
      const node = wrapper.current?.querySelector<HTMLElement>(
        `.react-flow__node[data-id="${CSS.escape(id)}"]`,
      );
      node?.focus();
      return node !== null && node !== undefined && document.activeElement === node;
    },
    [wrapper],
  );

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("input, select, textarea, button")) return;
    const dir = ARROW_DIRECTION[e.key];
    if (dir) {
      e.preventDefault();
      e.stopPropagation();
      const boxes = nodes
        .filter((n) => selectable.has(n.type))
        .map((n) => ({ id: n.id, ...(rects.get(n.id) ?? { x: 0, y: 0, width: 0, height: 0 }) }));
      const next = nextInDirection(selected, boxes, dir);
      if (next) {
        onSelect(next);
        focusNode(next);
      }
    } else if (e.key === "Enter" && selected) {
      e.preventDefault();
      onOpen();
    } else if (e.key === "Escape") {
      onSelect(null);
    }
  };

  return { focusNode, onKeyDown };
}

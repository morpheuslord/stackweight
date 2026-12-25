"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useState } from "react";

/**
 * Choices of a screen kept in the address, so a link opens the same view. Changing one
 * doesn't add a step to the browser's history.
 */
export function useUrlState(): [URLSearchParams, (patch: Record<string, string | null>) => void] {
  const search = useSearchParams().toString();
  const [state, setState] = useState({ search, query: search });
  // A link to the same page with other choices wins over what was picked here.
  if (state.search !== search) setState({ search, query: search });
  const query = state.search === search ? state.query : search;
  const set = useCallback(
    (patch: Record<string, string | null>) => {
      const next = new URLSearchParams(query);
      for (const [k, v] of Object.entries(patch))
        if (v === null || v === "") next.delete(k);
        else next.set(k, v);
      const text = next.toString();
      setState({ search, query: text });
      window.history.replaceState(null, "", text ? `?${text}` : window.location.pathname);
    },
    [query, search],
  );
  return [new URLSearchParams(query), set];
}

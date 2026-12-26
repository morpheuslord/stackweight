import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/api/source";
import { ApiError } from "@/lib/api/errors";
import { useScenarioEditor } from "@/lib/scenario/useScenarioEditor";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("useScenarioEditor", () => {
  it("keeps the last result when an edit cannot be evaluated, so that it can be put right", async () => {
    const [scenario] = await api.scenarios("scan_14");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useScenarioEditor("scan_14", scenario, { canSave: true }), {
      wrapper,
    });
    await waitFor(() => {
      expect(result.current.evaluation).toBeDefined();
      expect(result.current.pending).toBe(false);
    });
    const before = result.current.evaluation;

    const refused = new ApiError({
      type: "about:blank",
      title: "Conflict",
      status: 409,
      detail: "1e+300 events a second is more than any system gets",
    });
    vi.spyOn(api, "evaluate").mockRejectedValueOnce(refused);
    act(() => {
      result.current.setDriver("users", 1e300);
    });
    await waitFor(() => {
      expect(result.current.error).toContain("more than any system gets");
    });
    expect(result.current.evaluation).toEqual(before);
    expect(result.current.pending).toBe(false);

    act(() => {
      result.current.setDriver("users", 2000);
    });
    await waitFor(() => {
      expect(result.current.error).toBeNull();
      expect(result.current.pending).toBe(false);
    });
    expect(result.current.evaluation).not.toEqual(before);
  });
});

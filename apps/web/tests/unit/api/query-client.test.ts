import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api/errors";
import { qk } from "@/lib/api/hooks/keys";
import { createQueryClient } from "@/lib/api/query-client";

describe("query client", () => {
  it.each([
    ["mfa_enrolment_required", 1],
    ["agent_key_not_allowed", 0],
  ])("on a refusal with the code %s asks %i times who is signed in", async (code, times) => {
    const client = createQueryClient();
    const spy = vi.spyOn(client, "invalidateQueries");
    const refused = new ApiError({ type: "about:blank", title: "Forbidden", status: 403, code });
    await expect(
      client.query({ queryKey: ["x"], queryFn: () => Promise.reject(refused), retry: false }),
    ).rejects.toBe(refused);
    expect(spy).toHaveBeenCalledTimes(times);
    if (times > 0) expect(spy).toHaveBeenCalledWith({ queryKey: qk.me });
  });
});

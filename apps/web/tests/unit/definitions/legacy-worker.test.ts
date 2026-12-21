import { describe, expect, it, vi } from "vitest";
import { legacyCreateWebWorker } from "@/lib/definitions/legacyWorker";

function fakeWorker() {
  return { postMessage: vi.fn() } as unknown as Worker & { postMessage: ReturnType<typeof vi.fn> };
}

describe("legacyCreateWebWorker", () => {
  it("passes the new option shape through unchanged", () => {
    const create = vi.fn(() => "client");
    const getWorker = vi.fn();
    const w = fakeWorker();
    const result = legacyCreateWebWorker(create, getWorker)({ worker: w, keepIdleModels: true });
    expect(result).toBe("client");
    expect(create).toHaveBeenCalledWith({ worker: w, keepIdleModels: true });
    expect(getWorker).not.toHaveBeenCalled();
  });

  it("starts the labelled worker, then sends its create data", async () => {
    const w = fakeWorker();
    const getWorker = vi.fn(() => w);
    let passed: { worker: Worker | Promise<Worker> } | undefined;
    const create = vi.fn((opts: { worker: Worker | Promise<Worker> }) => {
      passed = opts;
      return "client";
    });
    legacyCreateWebWorker(
      create,
      getWorker,
    )({
      label: "yaml",
      moduleId: "monaco-yaml/yaml.worker",
      createData: { schemas: [] },
    });
    expect(getWorker).toHaveBeenCalledWith("workerMain.js", "yaml");
    await expect(Promise.resolve(passed?.worker)).resolves.toBe(w);
    expect(w.postMessage.mock.calls).toEqual([["ignore"], [{ schemas: [] }]]);
  });
});

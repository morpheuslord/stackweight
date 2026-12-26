import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { DefinitionsEditor } from "@/components/definitions/DefinitionsEditor";
import { mockDefinitionSet } from "@/lib/mocks/definitions";
import { DefinitionsScreen } from "@/components/definitions/DefinitionsScreen";
import { previewTrace } from "@/lib/definitions/preview";
import { parse, readActions } from "@/lib/definitions/yamlDoc";
import { ApiError } from "@/lib/api/errors";
import { api } from "@/lib/api/source";
import { baseline, evaluation as shown } from "../fixtures";
import { renderWithClient } from "../render";

function setup(set = mockDefinitionSet) {
  return renderWithClient(
    <DefinitionsEditor
      projectId="prj_7f3a"
      set={set}
      scanId="scan_14"
      scanLabel="Scan 14"
      baseline={baseline}
      canWrite
    />,
  );
}
const script = () => screen.getByLabelText<HTMLTextAreaElement>("Definition script, YAML");

describe("definitions without figures yet", () => {
  it("opens in a project that has no scan", async () => {
    const real = await api.project("atlas-team", "dating-app");
    vi.spyOn(api, "project").mockResolvedValue({ ...real, latest_scan: null });
    renderWithClient(<DefinitionsScreen org="atlas-team" slug="dating-app" />);
    expect(await screen.findByLabelText("users value")).toBeInTheDocument();
    expect(screen.getByText(/Nothing has been scanned yet/)).toBeInTheDocument();
    expect(screen.queryByText("matches nothing in the scan")).not.toBeInTheDocument();
    vi.restoreAllMocks();
  });

  it("does not show an action that was never saved as 0 a second", () => {
    const [action] = readActions(parse(mockDefinitionSet.source_yaml));
    if (!action) throw new Error("no action");
    const evaluation = { ...shown, load: { ...shown.load, actions: {}, requests: [] } };
    const text = previewTrace(action, [], evaluation, new Set()).map((l) => l.text);
    expect(text.join("\n")).not.toContain("0/s");
    expect(text.at(-1)).toBe("save it to see how often this happens");
  });
});

describe("definitions editor", () => {
  it("form edit keeps a comment in the script", async () => {
    setup();
    const users = screen.getByLabelText("users value");
    await userEvent.clear(users);
    await userEvent.type(users, "2500");
    expect(script().value).toContain("users: {kind: count, value: 2500}");
    expect(script().value).toContain("# sessions cache is planned; not in the stack yet");
  });

  it("script edit updates the form", async () => {
    setup();
    const next = script().value.replace(
      "images_per_user: {kind: rate, value: 1,",
      "images_per_user: {kind: rate, value: 3,",
    );
    await userEvent.clear(script());
    // Paste instead of typing: braces are key descriptors for user-event.
    await userEvent.click(script());
    await userEvent.paste(next);
    expect(screen.getByLabelText("images_per_user value")).toHaveValue("3");
  });

  it("diagnostic at relations[6].to underlines that line", async () => {
    const { container } = setup();
    await waitFor(() => {
      const line = container.querySelector('[data-diagnostic="warning"]');
      expect(line?.textContent).toContain("aws_elasticache_cluster.sessions");
    });
    expect(screen.getByRole("list", { name: "Problems" })).toHaveTextContent(/Warning on line 27/);
  });

  it("relation target picker lists resources from the latest scan", async () => {
    setup();
    const picker = await screen.findByRole("combobox", { name: "Target of db_write" });
    await waitFor(() => {
      expect(within(picker).getAllByRole("option").length).toBeGreaterThan(5);
    });
    const options = within(picker)
      .getAllByRole("option")
      .map((o) => o.textContent);
    expect(options).toContain("aws_instance.api[*]");
    expect(options).toContain("aws_nat_gateway.main");
    expect(options).not.toContain("aws_vpc.main");
  });

  it("preview shows the trace for the selected action", async () => {
    setup();
    await userEvent.selectOptions(
      await screen.findByRole("combobox", { name: "Action to preview" }),
      "upload_image",
    );
    const trace = screen.getByRole("list", { name: "Trace for upload_image" });
    expect(trace).toHaveTextContent("upload_image 500/s");
    expect(trace).toHaveTextContent("object_put 500/s to aws_s3_bucket.media");
  });

  it("save creates a new version", async () => {
    setup();
    await userEvent.click(screen.getByRole("button", { name: "Save as v4" }));
    expect(await screen.findByText(/Saved as version 4/)).toBeInTheDocument();
  });

  it("says that somebody else saved first, and saves on top only when asked again", async () => {
    const refused = new ApiError({
      type: "about:blank",
      title: "Conflict",
      status: 409,
      code: "not_latest",
      latest: 5,
      detail: "Version 5 was saved while you edited version 3.",
    });
    const save = vi.spyOn(api, "saveDefinitions").mockRejectedValueOnce(refused);
    setup({ ...mockDefinitionSet, latest: 3 });
    await userEvent.click(screen.getByRole("button", { name: "Save as v4" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Version 5 was saved while you");
    await userEvent.click(screen.getByRole("button", { name: "Save as v4" }));
    expect(await screen.findByText(/Saved as version/)).toBeInTheDocument();
    expect(save.mock.calls.map((c) => c[4])).toEqual([3, 5]);
    vi.restoreAllMocks();
  });
});

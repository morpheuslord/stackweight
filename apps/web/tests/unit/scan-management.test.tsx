import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { scanAbilities } from "@/components/project/ScanActions";
import { ScansScreen } from "@/components/project/ScansScreen";
import { ScanFilesScreen } from "@/components/scans/ScanFilesScreen";
import { mockScans } from "@/lib/mocks/projects";
import { fileTree, languageOf, sourcePathProblem } from "@/lib/scan-files";
import { renderWithClient } from "./../render";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  useParams: () => ({}),
  usePathname: () => "/",
}));

describe("who may manage a scan", () => {
  const scan = { created_by_user_id: "usr_me" };

  it("gives maintainers everything and viewers nothing", () => {
    expect(
      scanAbilities(
        { my_permissions: ["scan.read", "scan.update", "scan.create", "scan.delete"] },
        scan,
        "usr_other",
      ),
    ).toEqual({ rename: true, edit: true, remove: true });
    expect(scanAbilities({ my_permissions: ["scan.read"] }, scan, "usr_me")).toEqual({
      rename: false,
      edit: false,
      remove: false,
    });
  });

  it("lets an editor delete only the scans they uploaded", () => {
    const editor = { my_permissions: ["scan.read", "scan.update", "scan.create"] as const };
    const perms = { my_permissions: [...editor.my_permissions] };
    expect(scanAbilities(perms, scan, "usr_me").remove).toBe(true);
    expect(scanAbilities(perms, scan, "usr_other").remove).toBe(false);
    expect(scanAbilities(perms, { created_by_user_id: null }, undefined).remove).toBe(false);
  });
});

describe("source paths", () => {
  it("accepts parser files and refuses unsafe paths", () => {
    expect(sourcePathProblem("envs/prod.tfvars")).toBeNull();
    expect(sourcePathProblem("inventory/hosts")).toBeNull();
    expect(sourcePathProblem("group_vars/web.yml")).toBeNull();
    for (const bad of [
      "../x.tf",
      "/etc/x.tf",
      "a\\b.tf",
      "a//b.tf",
      "run.sh",
      "C:/x.tf",
      "a\u202e.tf",
      "",
    ])
      expect(sourcePathProblem(bad), bad).not.toBeNull();
  });

  it("builds a tree with folders first and picks a highlighter", () => {
    const tree = fileTree(["main.tf", "envs/prod.tfvars", "envs/dev.tfvars", "a.yml"]);
    expect(tree.map((n) => n.name)).toEqual(["envs", "a.yml", "main.tf"]);
    expect(tree[0]?.children.map((n) => n.path)).toEqual(["envs/dev.tfvars", "envs/prod.tfvars"]);
    expect(languageOf("main.tf")).toBe("hcl");
    expect(languageOf("site.YML")).toBe("yaml");
    expect(languageOf("app.cfg")).toBe("ini");
  });
});

describe("the scans table menu", () => {
  it("renames a scan and back to its number", async () => {
    renderWithClient(<ScansScreen org="atlas-team" slug="dating-app" />);
    await userEvent.click(await screen.findByRole("button", { name: "Actions for Scan #13" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Rename" }));
    const dialog = await screen.findByRole("dialog", { name: "Rename Scan #13" });
    const field = within(dialog).getByLabelText("Name");
    await userEvent.type(field, "Before the read replica");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save name" }));
    expect(await screen.findByRole("link", { name: "Before the read replica" })).toBeVisible();
    expect(mockScans.find((s) => s.id === "scan_13")?.name).toBe("Before the read replica");
  });

  it("deletes a scan after confirming", async () => {
    renderWithClient(<ScansScreen org="atlas-team" slug="dating-app" />);
    await userEvent.click(await screen.findByRole("button", { name: "Actions for Scan #10" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete Scan #10?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete Scan #10" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Actions for Scan #10" })).toBeNull();
    });
    expect(mockScans.some((s) => s.id === "scan_10")).toBe(false);
  });

  it("offers View files for an agent scan and Edit files for an upload", async () => {
    renderWithClient(<ScansScreen org="atlas-team" slug="dating-app" />);
    await userEvent.click(await screen.findByRole("button", { name: "Actions for Scan #14" }));
    expect(await screen.findByRole("menuitem", { name: "View files" })).toBeVisible();
    await userEvent.keyboard("{Escape}");
    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Mixed stack, before the cache" }),
    );
    await userEvent.click(await screen.findByRole("menuitem", { name: "Edit files" }));
    expect(push).toHaveBeenCalledWith("/atlas-team/p/dating-app/scans/scan_12/files");
  });
});

describe("the files page", () => {
  it("explains that agent scans have no files", async () => {
    renderWithClient(<ScanFilesScreen org="atlas-team" slug="dating-app" scanId="scan_14" />);
    expect(await screen.findByRole("heading", { name: /came from the agent/ })).toBeVisible();
    expect(screen.getByText(/stackweight agent scan/)).toBeVisible();
  });

  it("explains files that were not kept", async () => {
    renderWithClient(<ScanFilesScreen org="atlas-team" slug="dating-app" scanId="scan_11" />);
    expect(await screen.findByRole("heading", { name: /were not kept/ })).toBeVisible();
    expect(screen.getByRole("link", { name: "project settings" })).toHaveAttribute(
      "href",
      "/atlas-team/p/dating-app/settings",
    );
  });

  it("edits, adds and deletes files, then saves a new linked scan", async () => {
    renderWithClient(<ScanFilesScreen org="atlas-team" slug="dating-app" scanId="scan_12" />);
    const files = await screen.findByRole("complementary", { name: "Files" });
    await userEvent.click(within(files).getByRole("button", { name: /prod\.tfvars/ }));
    const editor = await screen.findByRole("textbox", { name: "envs/prod.tfvars, source file" });
    expect(editor).toHaveValue('api_size  = "t3.large"\napi_count = 3\n');
    await userEvent.clear(editor);
    await userEvent.type(editor, 'api_size = "t3.xlarge"');
    expect(within(files).getByRole("button", { name: /prod\.tfvars.*edited/ })).toBeVisible();

    await userEvent.click(within(files).getByRole("button", { name: /network\.tf/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Delete file" }));

    await userEvent.click(within(files).getByRole("button", { name: "New file" }));
    const path = within(files).getByLabelText("New file path");
    await userEvent.type(path, "../evil.tf");
    expect(within(files).getByRole("alert")).toHaveTextContent(/empty, '\.' and '\.\.'/);
    await userEvent.clear(path);
    await userEvent.type(path, "envs/staging.tfvars{Enter}");
    const added = await screen.findByRole("textbox", { name: "envs/staging.tfvars, source file" });
    await userEvent.type(added, "api_count = 1");

    expect(screen.getByText("2 changed, 1 deleted")).toBeVisible();
    await userEvent.type(screen.getByLabelText("New scan's name"), "Bigger API");
    await userEvent.click(screen.getByRole("button", { name: "Save as new scan" }));
    expect(await screen.findByRole("heading", { name: "Bigger API is queued" })).toBeVisible();
    const made = mockScans.find((s) => s.name === "Bigger API");
    expect(made).toMatchObject({ parent_id: "scan_12", status: "queued", source: "upload" });
    expect(screen.getByRole("link", { name: /Compare with/ })).toHaveAttribute(
      "href",
      `/atlas-team/p/dating-app/scans?compare=${made?.id ?? ""}`,
    );
  });

  it("shows a large file as kept, not editable", async () => {
    renderWithClient(<ScanFilesScreen org="atlas-team" slug="dating-app" scanId="scan_12" />);
    const files = await screen.findByRole("complementary", { name: "Files" });
    await userEvent.click(within(files).getByRole("button", { name: /catalog\.tf\.json/ }));
    expect(await screen.findByText(/kept as it is in the new scan/)).toBeVisible();
  });
});

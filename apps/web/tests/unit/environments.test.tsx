import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScanEnvironment } from "@/components/environments/ScanEnvironment";
import { NewScanDialog } from "@/components/history/NewScanDialog";
import { UploadDropzone } from "@/components/upload/UploadDropzone";
import { api } from "@/lib/api/source";
import type { Environment } from "@/lib/api/types";
import { byName, changeText, namesOf, valuesOf } from "@/lib/environments";
import { mockProjects } from "@/lib/mocks/projects";
import { renderWithClient } from "../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({}),
  usePathname: () => "/",
}));

const project = mockProjects.find((p) => p.slug === "dating-app");
if (!project) throw new Error("fixture");

/** A file with the names a zip lists; the sample source reads no more of it. */
const zip = (...names: string[]) =>
  new File([names.join("\n")], "infra.zip", { type: "application/zip" });

const environment = (more: Partial<Environment>): Environment => ({
  name: "prod",
  files: ["env/prod.tfvars"],
  deployment: null,
  status: "unused",
  setting: null,
  unread: null,
  sets: [],
  ...more,
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("environments in words", () => {
  it("names files without their folders while that is clear", () => {
    expect(namesOf(["env/prod.tfvars"])).toBe("prod.tfvars");
    expect(namesOf(["a/values.yaml", "b/values.yaml"])).toBe("a/values.yaml and b/values.yaml");
    expect(namesOf(["a", "b", "c", "d", "e"])).toBe("a, b, c and 2 more");
    expect(valuesOf(environment({ setting: "EnvType" }))).toBe("EnvType=prod");
  });

  it("says what a value would change", () => {
    const base = { address: "aws_autoscaling_group.web", scales: null };
    expect(changeText({ ...base, attribute: "max_size", value: "20", now: "1" })).toBe(
      "sets max_size of aws_autoscaling_group.web to 20 (1 now)",
    );
    expect(changeText({ ...base, attribute: null, value: null, now: null })).toBe(
      "adds aws_autoscaling_group.web",
    );
  });

  it("lists an environment once for all deployments, and none that can't be read", () => {
    const all = [
      environment({ deployment: "base" }),
      environment({ deployment: "feed", files: ["feed/prod.tfvars"] }),
      environment({ name: "live", unread: "Terragrunt works it out" }),
    ];
    expect(byName(all).map((e) => [e.name, e.files])).toEqual([
      ["prod", ["env/prod.tfvars", "feed/prod.tfvars"]],
    ]);
  });
});

describe("an upload", () => {
  it("asks which environment the first scan is for", async () => {
    const upload = vi.spyOn(api, "upload");
    renderWithClient(<UploadDropzone projectId={project.id} current={null} />);
    await userEvent.upload(
      screen.getByLabelText("Choose a .zip file to upload"),
      zip("main.tf", "prod.tfvars", "staging.tfvars"),
    );
    const select = await screen.findByLabelText("Environment");
    expect(select).toHaveAccessibleDescription("prod.tfvars and staging.tfvars will not be used.");
    expect(upload).not.toHaveBeenCalled();
    await userEvent.selectOptions(select, "prod");
    expect(select).toHaveAccessibleDescription("Reads prod.tfvars too.");
    await userEvent.click(screen.getByRole("button", { name: "Scan" }));
    await waitFor(() => {
      expect(upload.mock.calls[0]?.[3]).toEqual({ environment: "prod" });
    });
    expect(screen.queryByLabelText("Environment")).not.toBeInTheDocument();
  });

  it("goes on when the environments can't be listed", async () => {
    vi.spyOn(api, "uploadEnvironments").mockRejectedValue(new Error("away"));
    const upload = vi.spyOn(api, "upload");
    renderWithClient(<UploadDropzone projectId={project.id} current={null} />);
    await userEvent.upload(screen.getByLabelText("Choose a .zip file to upload"), zip("main.tf"));
    await waitFor(() => {
      expect(upload).toHaveBeenCalled();
    });
  });

  it("starts from the environment of the last scan in the new scan form", async () => {
    const upload = vi.spyOn(api, "upload");
    const before = project.latest_scan;
    if (!before) throw new Error("fixture");
    renderWithClient(
      <NewScanDialog
        base="/atlas-team/p/dating-app"
        project={{ ...project, latest_scan: { ...before, environment: "staging" } }}
        branches={[]}
        onClose={() => undefined}
      />,
    );
    const dialog = within(screen.getByRole("dialog"));
    await userEvent.upload(
      dialog.getByLabelText("Choose a .zip file to upload"),
      zip("prod.tfvars", "staging.tfvars"),
    );
    expect(await dialog.findByLabelText("Environment")).toHaveValue("staging");
    await userEvent.click(dialog.getByRole("button", { name: "Scan and save" }));
    await waitFor(() => {
      expect(upload.mock.calls[0]?.[3]).toMatchObject({ environment: "staging" });
    });
  });
});

describe("a scan", () => {
  it("says what was left out and reads the same code for another environment", async () => {
    const revise = vi.spyOn(api, "reviseScan");
    renderWithClient(
      <ScanEnvironment base="/atlas-team/p/dating-app" project={project} scanId="scan_12" />,
    );
    const select = await screen.findByRole("combobox", { name: "Environment" });
    expect(select).toHaveValue("");
    expect(
      screen.getByText("The code was read as it is, without prod.tfvars, staging.tfvars."),
    ).toBeInTheDocument();
    expect(screen.getByRole("listitem")).toHaveTextContent(
      "prod.tfvars makes 6 of aws_instance.api (there are 3 now).",
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    await userEvent.selectOptions(select, "prod");
    await userEvent.click(screen.getByRole("button", { name: "Scan the same code for prod" }));
    expect(revise).toHaveBeenCalledWith("scan_12", {
      changes: [],
      deleted: [],
      name: null,
      environment: "prod",
    });
    expect(await screen.findByRole("status")).toHaveTextContent(/is queued/);
    expect(screen.getByRole("link", { name: "Compare it with this one" })).toHaveAttribute(
      "href",
      expect.stringMatching(/compare\?from=12&to=\d+$/),
    );
  });

  it("sends people to the terminal for a scan that came from one", async () => {
    renderWithClient(<ScanEnvironment base="/b" project={project} scanId="scan_14" />);
    expect(await screen.findByText("stackweight push --env prod")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Environment" })).toBeDisabled();
  });

  it("shows nothing for code without environments, and only reads for a viewer", async () => {
    const { container } = renderWithClient(
      <ScanEnvironment base="/b" project={project} scanId="scan_13" />,
    );
    await new Promise((r) => setTimeout(r, 30));
    expect(container).toBeEmptyDOMElement();
    renderWithClient(
      <ScanEnvironment
        base="/b"
        project={{ ...project, my_permissions: ["scan.read"] }}
        scanId="scan_14"
      />,
    );
    expect(await screen.findByRole("combobox", { name: "Environment" })).toBeDisabled();
  });
});

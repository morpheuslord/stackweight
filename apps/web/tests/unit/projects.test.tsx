import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AgentSetup } from "@/components/agent/AgentSetup";
import { ProjectHome } from "@/components/project/ProjectHome";
import { ProjectsScreen } from "@/components/projects/ProjectsScreen";
import { UploadDropzone } from "@/components/upload/UploadDropzone";
import { mockProjects } from "@/lib/mocks/projects";
import { renderWithClient } from "../render";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  useParams: () => ({}),
  usePathname: () => "/",
}));

const zip = (bytes: number, name = "infra.zip") => {
  const f = new File(["x"], name, { type: "application/zip" });
  Object.defineProperty(f, "size", { value: bytes });
  return f;
};

describe("projects", () => {
  it("project list shows estimate, coverage and top bottleneck", async () => {
    renderWithClient(<ProjectsScreen org="atlas-team" />);
    const row = (await screen.findByRole("link", { name: "dating-app" })).closest("tr");
    expect(row).not.toBeNull();
    const cells = within(row as HTMLElement);
    expect(cells.getByText("$897")).toBeInTheDocument();
    expect(cells.getByRole("img", { name: "Coverage 94%" })).toBeInTheDocument();
    expect(cells.getByText("db primary")).toBeInTheDocument();
    expect(cells.getByText("writes/s saturate at 480 users")).toBeInTheDocument();
    expect(screen.getByText("Upload the first scan")).toBeInTheDocument();
  });

  it("Mine keeps the projects the user created or was granted in their own name", async () => {
    renderWithClient(<ProjectsScreen org="atlas-team" />);
    await screen.findByRole("link", { name: "dating-app" });
    await userEvent.click(screen.getByRole("button", { name: "Mine" }));
    expect(screen.getByRole("button", { name: "Mine" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("link", { name: "dating-app" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "ops-tooling" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "payments-edge" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "analytics-gcp" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Editable" })).not.toBeInTheDocument();
  });

  it("viewer sees no upload control", async () => {
    renderWithClient(<ProjectHome org="atlas-team" slug="analytics-gcp" />);
    expect(await screen.findByText(/You have view access/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Choose file" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create agent key" })).not.toBeInTheDocument();
  });
});

describe("upload", () => {
  it("upload shows byte progress then stage events until done", async () => {
    renderWithClient(<UploadDropzone projectId="prj_7f3a" current={null} />);
    await userEvent.upload(screen.getByLabelText("Choose a .zip file to upload"), zip(4_000_000));
    expect(await screen.findByText("Scan 23 is ready.")).toBeInTheDocument();
    expect(screen.getByText(/4\.0 of 4\.0 MB/)).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
    expect(screen.getByText("Evaluating").closest("li")).toHaveTextContent("done");
  });

  it("upload over limit shows the server's message", async () => {
    renderWithClient(<UploadDropzone projectId="prj_7f3a" current={null} />);
    await userEvent.upload(
      screen.getByLabelText("Choose a .zip file to upload"),
      zip(250 * 1024 * 1024, "big.zip"),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This archive is 250 MiB and the limit is 200 MiB.",
    );
  });
});

describe("agent setup", () => {
  it("create agent key shows the key once with copy buttons and the agent commands", async () => {
    const project = mockProjects[0];
    if (!project) throw new Error("fixture");
    renderWithClient(<AgentSetup project={project} canManageKeys />);
    expect(screen.getByLabelText("Agent commands")).toHaveTextContent(
      "stackweight clone dating-app",
    );
    expect(screen.getByRole("button", { name: "Copy commands" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Create agent key" }));
    await userEvent.type(screen.getByLabelText("Key name"), "laptop-asha");
    await userEvent.click(screen.getByRole("button", { name: "Create key" }));
    const key = await screen.findByTestId("new-agent-key");
    expect(key.textContent).toMatch(/^swk_7f3a_[A-Z2-9]{28}$/);
    expect(screen.getByRole("button", { name: "Copy key" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create agent key" })).not.toBeInTheDocument();
  });

  it("rejects a key name with spaces", async () => {
    const project = mockProjects[0];
    if (!project) throw new Error("fixture");
    renderWithClient(<AgentSetup project={project} canManageKeys />);
    await userEvent.click(screen.getByRole("button", { name: "Create agent key" }));
    await userEvent.type(screen.getByLabelText("Key name"), "my key");
    await userEvent.click(screen.getByRole("button", { name: "Create key" }));
    await waitFor(() => {
      expect(screen.getByText(/lowercase letters, digits or hyphens/)).toBeInTheDocument();
    });
  });

  it("creates a project with a slug taken from its name and opens it", async () => {
    renderWithClient(<ProjectsScreen org="atlas-team" />);
    await userEvent.click(await screen.findByRole("button", { name: "New project" }));
    const name = await screen.findByLabelText("Project name");
    await waitFor(() => {
      expect(name).toHaveFocus();
    });
    await userEvent.type(name, "Billing API");
    expect(screen.getByLabelText("Slug")).toHaveValue("billing-api");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/atlas-team/p/billing-api");
    });
  });
});

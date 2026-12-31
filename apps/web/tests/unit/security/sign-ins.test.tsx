import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ScannerPanel } from "@/components/admin/ScannerPanel";
import { CloudSignIns } from "@/components/security/CloudSignIns";
import { SecurityScreen } from "@/components/security/SecurityScreen";
import { KINDS, detailsOf, wrongIn } from "@/components/security/sign-in-forms";
import { admin } from "@/lib/api/admin-source";
import { createJsonClient } from "@/lib/api/json-client";
import { problem } from "@/lib/api/mock-account";
import {
  type CloudSignIn,
  type CloudSignIns as Found,
  createHttpSecurity,
  securitySource,
} from "@/lib/api/security-source";
import { api } from "@/lib/api/source";
import type { Project } from "@/lib/api/types";
import { mockProjects } from "@/lib/mocks/projects";
import { renderWithClient } from "../../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useParams: () => ({ org: "atlas-team", project: "dating-app" }),
  usePathname: () => "/atlas-team/p/dating-app/security",
  useSearchParams: () => new URLSearchParams(),
}));

const project = mockProjects.find((p) => p.id === "prj_7f3a") as Project;
const ROLE = "arn:aws:iam::123456789012:role/reader";
const FOUND: Found = {
  environment: "",
  sign_ins: [],
  issuer: "https://prices.example/api/v1/cloud-identity",
  subject: "project:prj_7f3a",
  oidc_problem: null,
  commands: { aws: "aws iam create-role", azure: "az ad app create", gcp: "gcloud iam" },
};
const kept = (details: object, last_used_at: string | null = null): CloudSignIn =>
  ({ cloud: "aws", details, updated_at: "2026-12-20T00:00:00Z", last_used_at }) as CloudSignIn;

const answer = (found: Partial<Found> = {}) =>
  vi.spyOn(securitySource, "signIns").mockResolvedValue({ ...FOUND, ...found });
const open = (environment = "") =>
  renderWithClient(<CloudSignIns project={project} environment={environment} />);

async function serious(container: HTMLElement) {
  const result = await axe.run(container, {
    rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
  });
  return result.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => v.id);
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("the sign-ins of a project", () => {
  it("shows the commands for a cloud and saves the role without a key", async () => {
    answer();
    const save = vi.spyOn(securitySource, "saveSignIn");
    const user = userEvent.setup();
    const { container } = open();
    await user.click(await screen.findByRole("button", { name: "Set up a sign-in to AWS" }));
    expect(screen.getByLabelText("Commands for AWS")).toHaveTextContent("aws iam create-role");
    expect(screen.getByText(FOUND.issuer)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByText("Role is missing.")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Role"), "reader");
    expect(screen.getByText("A role starts with arn:aws:iam::.")).toBeInTheDocument();
    expect(await serious(container)).toEqual([]);
    await user.clear(screen.getByLabelText("Role"));
    await user.type(screen.getByLabelText("Role"), ` ${ROLE} `);
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(save).toHaveBeenCalledWith("prj_7f3a", "", {
      details: { kind: "aws_role", role_arn: ROLE },
    });
    await waitFor(() => {
      expect(screen.queryByLabelText("Role")).toBeNull();
    });
  });

  it("takes a stored key, hides it, and keeps it until there is another", async () => {
    const save = vi.spyOn(securitySource, "saveSignIn").mockResolvedValue(kept({}));
    answer({ sign_ins: [kept({ kind: "aws_key", access_key_id: "AKIAEXAMPLEEXAMPLE12" })] });
    const user = userEvent.setup();
    open();
    expect(await screen.findByText(/Access key AKIAEXAMPLEEXAMPLE12/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Change the sign-in to AWS" }));
    const secret = screen.getByLabelText("Secret access key");
    expect(secret).toHaveAttribute("type", "password");
    expect(secret).toHaveValue("");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(save).toHaveBeenLastCalledWith("prj_7f3a", "", {
      details: { kind: "aws_key", access_key_id: "AKIAEXAMPLEEXAMPLE12" },
    });
  });

  it("offers a key first where no cloud can reach the server, and says why", async () => {
    answer({ oidc_problem: "It is an address inside." });
    const user = userEvent.setup();
    open();
    await user.click(await screen.findByRole("button", { name: "Set up a sign-in to Azure" }));
    expect(screen.getByRole("radio", { name: /Client secret/ })).toBeChecked();
    await user.click(screen.getByRole("radio", { name: /OpenID Connect/ }));
    expect(screen.getByText(/It is an address inside\./)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("asks before it removes one, and says what is left in the cloud", async () => {
    answer({ sign_ins: [kept({ kind: "aws_role", role_arn: ROLE }, "2026-12-20T00:00:00Z")] });
    const forget = vi.spyOn(securitySource, "forgetSignIn");
    const user = userEvent.setup();
    open("prod");
    expect(await screen.findByText(/Last used/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remove the sign-in to AWS" }));
    expect(screen.getByText(/What AWS trusts or issued is removed there/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remove it" }));
    expect(forget).toHaveBeenCalledWith("prj_7f3a", "prod", "aws");
  });

  it("has one for each environment", async () => {
    const asked = answer();
    const user = userEvent.setup();
    open("prod");
    const choice = await screen.findByLabelText("Used for");
    expect(choice).toHaveValue("prod");
    await user.selectOptions(choice, "every other environment");
    await waitFor(() => {
      expect(asked).toHaveBeenLastCalledWith("prj_7f3a", "");
    });
  });

  it("says what the server refuses", async () => {
    answer();
    vi.spyOn(securitySource, "saveSignIn").mockRejectedValue(
      problem(422, "Unprocessable content", "This is no key file.", "not_a_key_file"),
    );
    const user = userEvent.setup();
    open();
    await user.click(
      await screen.findByRole("button", { name: "Set up a sign-in to Google Cloud" }),
    );
    await user.click(screen.getByRole("radio", { name: /Key file/ }));
    await user.click(screen.getByLabelText("The whole JSON file"));
    await user.paste('{"private_key": "x"}');
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/This is no key file\./)).toBeInTheDocument();
  });

  it("is on the Security page for maintainers only", async () => {
    answer();
    renderWithClient(<SecurityScreen org="atlas-team" slug="dating-app" />);
    expect(
      await screen.findByRole("region", { name: "Sign-in to your clouds" }),
    ).toBeInTheDocument();
  });

  it("is not there for others", async () => {
    vi.spyOn(api, "project").mockResolvedValue({ ...project, my_permissions: ["scan.create"] });
    renderWithClient(<SecurityScreen org="atlas-team" slug="dating-app" />);
    expect(await screen.findByRole("region", { name: "The reading" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Sign-in to your clouds" })).toBeNull();
  });
});

describe("what is sent", () => {
  it("is only what belongs to the way", () => {
    const azure = KINDS.find((k) => k.id === "azure_secret");
    if (!azure) throw new Error("there is one");
    const id = "ABCDEF00-1111-2222-3333-444444444444";
    const entry = { tenant_id: id, client_id: id, subscription_id: id, role_arn: "x", secret: "s" };
    expect(wrongIn(azure, entry, false)).toEqual({});
    expect(detailsOf(azure, entry)).toEqual({
      details: {
        kind: "azure_secret",
        tenant_id: id.toLowerCase(),
        client_id: id.toLowerCase(),
        subscription_id: id.toLowerCase(),
      },
      secret: "s",
    });
    expect(Object.keys(wrongIn(azure, {}, true))).not.toContain("secret");
    const file = KINDS.find((k) => k.id === "google_key_file");
    if (!file) throw new Error("there is one");
    expect(Object.keys(wrongIn(file, {}, true))).toEqual(["secret"]);
  });

  it("goes to the project's address, with the environment", async () => {
    const seen: string[] = [];
    const client = createJsonClient({
      baseUrl: "http://server",
      cookies: () => "",
      fetch: async (r) => {
        seen.push(`${r.method} ${new URL(r.url).pathname}${new URL(r.url).search}`);
        seen.push(await r.text());
        return new Response("{}", { headers: { "Content-Type": "application/json" } });
      },
    });
    const http = createHttpSecurity(client);
    await http.signIns("p", "prod");
    await http.saveSignIn("p", "", { details: { kind: "aws_role", role_arn: ROLE } });
    await http.forgetSignIn("p", "prod", "gcp");
    expect(seen).toEqual([
      "GET /api/v1/projects/p/cloud-sign-ins?environment=prod",
      "",
      "PUT /api/v1/projects/p/cloud-sign-ins",
      JSON.stringify({ details: { kind: "aws_role", role_arn: ROLE } }),
      "DELETE /api/v1/projects/p/cloud-sign-ins/gcp?environment=prod",
      "",
    ]);
  });
});

describe("the scanner key for every project", () => {
  it("is made, shown once and revoked", async () => {
    const user = userEvent.setup();
    const { container } = renderWithClient(<ScannerPanel />);
    expect(await screen.findByText(/There is no key yet/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Create key" }));
    expect(screen.getByText(/Give it a name/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("New key"), "homelab");
    await user.click(screen.getByRole("button", { name: "Create key" }));
    expect(await screen.findByTestId("new-agent-key")).toHaveTextContent(/only_in_memory/);
    expect(screen.getByText("SCANNER_KEYS")).toBeInTheDocument();
    const list = await screen.findByRole("list");
    expect(within(list).getByText("never used")).toBeInTheDocument();
    expect(await serious(container)).toEqual([]);
    const revoke = vi.spyOn(admin, "revokeScannerKey");
    await user.click(screen.getByRole("button", { name: "Revoke homelab" }));
    expect(revoke).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Really revoke homelab" }));
    expect(await screen.findByText(/There is no key yet/)).toBeInTheDocument();
  });
});

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { InstanceAuditPanel } from "@/components/admin/InstanceAuditPanel";
import { MailPanel } from "@/components/admin/MailPanel";
import { CoverageScreen, withFills } from "@/components/coverage/CoverageScreen";
import { admin } from "@/lib/api/admin-source";
import { api } from "@/lib/api/source";
import type { ScenarioInput } from "@/lib/api/types";
import { renderWithClient } from "../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/",
}));

describe("coverage page", () => {
  it("groups what the latest scan could not price and saves fills as a new scenario", async () => {
    const create = vi.spyOn(api, "createScenario");
    renderWithClient(<CoverageScreen org="atlas-team" slug="dating-app" />);
    expect(await screen.findByRole("heading", { name: "Coverage", level: 1 })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Usage figures" })).toBeInTheDocument();
    const apply = screen.getByRole("button", { name: "Apply fills" });
    expect(apply).toBeDisabled();
    const field = screen.getAllByRole("textbox")[0];
    if (!field) throw new Error("no fill field");
    await userEvent.type(field, "30");
    const applyOne = await screen.findByRole("button", { name: "Apply 1 fill" });
    expect(await screen.findByRole("heading", { name: "If you apply 1 fill" })).toBeInTheDocument();
    await userEvent.click(applyOne);
    await waitFor(() => {
      expect(create).toHaveBeenCalled();
    });
    expect(create.mock.calls[0]?.[1]).toMatch(/with 1 fill$/);
    expect(create.mock.calls[0]?.[2].usage).toEqual({
      "aws_db_instance.main": { backup_stored_bytes: 30e9 },
    });
    create.mockRestore();
  });

  it("merges fills over the scenario's own", () => {
    const input = {
      unknown_fills: { attributes: { a: { x: 1 } }, variables: { v: 1 } },
    } as unknown as ScenarioInput;
    const out = withFills(input, {
      attributes: { b: { y: 2 } },
      variables: { w: 3 },
      usage: { c: { z: 4 } },
    });
    expect(out.usage).toEqual({ c: { z: 4 } });
    expect(out.unknown_fills.attributes).toEqual({ a: { x: 1 }, b: { y: 2 } });
    expect(out.unknown_fills.variables).toEqual({ v: 1, w: 3 });
  });
});

describe("admin mail", () => {
  it("shows the provider and sends a test message", async () => {
    const send = vi.spyOn(admin, "sendTestMail");
    renderWithClient(<MailPanel />);
    expect(await screen.findByText("Resend")).toBeInTheDocument();
    expect(screen.getByText(/On: the sign-in page offers Forgot it/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Send to"), "ops@atlas.example");
    await userEvent.click(screen.getByRole("button", { name: "Send test email" }));
    expect(await screen.findByText(/Sent through Resend to/)).toBeInTheDocument();
    expect(send).toHaveBeenCalledWith("ops@atlas.example");
    send.mockRestore();
  });

  it("says why a test message was not sent", async () => {
    renderWithClient(<MailPanel />);
    await userEvent.type(await screen.findByLabelText("Send to"), "x@bounce.example");
    await userEvent.click(screen.getByRole("button", { name: "Send test email" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/address bounced/);
  });

  it("checks the address first", async () => {
    const send = vi.spyOn(admin, "sendTestMail");
    renderWithClient(<MailPanel />);
    await userEvent.type(await screen.findByLabelText("Send to"), "nope");
    await userEvent.click(screen.getByRole("button", { name: "Send test email" }));
    expect(await screen.findByText(/Enter an email address/)).toBeInTheDocument();
    expect(send).not.toHaveBeenCalled();
    send.mockRestore();
  });
});

describe("instance audit log", () => {
  it("lists instance events and filters them by kind", async () => {
    const spy = vi.spyOn(admin, "audit");
    renderWithClient(<InstanceAuditPanel />);
    const table = await screen.findByRole("table", { name: "Instance events, newest first" });
    expect(table).toHaveTextContent("mail.test");
    expect(table).toHaveTextContent("priya@atlas.example");
    await userEvent.selectOptions(screen.getByLabelText("Kind"), "Sign-in and passwords");
    await waitFor(() => {
      expect(spy).toHaveBeenLastCalledWith({
        limit: 50,
        action_prefix: "user.,password_reset.,device.",
      });
    });
    expect(
      await screen.findByText("password_reset.completed", { selector: "code" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("instance.mail.tested", { selector: "code" }),
    ).not.toBeInTheDocument();
    spy.mockRestore();
  });
});

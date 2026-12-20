import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { InviteAccept } from "@/components/auth/InviteAccept";
import { ApiError } from "@/lib/api/errors";
import { api } from "@/lib/api/source";
import { MOCK_INVITE_TOKEN } from "@/lib/mocks/org";
import { renderWithClient } from "../render";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace: push }) }));

const unauthorised = new ApiError({ type: "about:blank", title: "Unauthorized", status: 401 });

describe("InviteAccept", () => {
  beforeEach(() => {
    push.mockReset();
    vi.restoreAllMocks();
  });

  it("a signed-in person joins and lands on the organisation's projects", async () => {
    renderWithClient(<InviteAccept token={MOCK_INVITE_TOKEN} />);
    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/atlas-team/projects");
    });
  });

  it("explains an unknown or used invitation", async () => {
    renderWithClient(<InviteAccept token="nope" />);
    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/does not exist, was already used/);
  });

  it("someone without an account creates one with a password", async () => {
    vi.spyOn(api, "me").mockRejectedValue(unauthorised);
    const accept = vi.spyOn(api, "acceptInvite");
    renderWithClient(<InviteAccept token={MOCK_INVITE_TOKEN} />);
    await userEvent.type(await screen.findByLabelText("Password"), "short");
    await userEvent.click(screen.getByRole("button", { name: "Create account and join" }));
    expect(await screen.findByText("Use at least 12 characters.")).toBeInTheDocument();
    expect(accept).not.toHaveBeenCalled();
    await userEvent.type(screen.getByLabelText("Your name"), "Rohan");
    await userEvent.type(screen.getByLabelText("Password"), "-and-longer-now");
    await userEvent.click(screen.getByRole("button", { name: "Create account and join" }));
    await waitFor(() => {
      expect(accept).toHaveBeenCalledWith(MOCK_INVITE_TOKEN, {
        password: "short-and-longer-now",
        display_name: "Rohan",
      });
    });
  });

  it("asks someone with an account to sign in first", async () => {
    vi.spyOn(api, "me").mockRejectedValue(unauthorised);
    vi.spyOn(api, "acceptInvite").mockRejectedValue(
      new ApiError({
        type: "about:blank",
        title: "Conflict",
        status: 409,
        detail: "An account with this email exists. Sign in, then open the link again.",
        code: "sign_in_to_accept",
      }),
    );
    renderWithClient(<InviteAccept token="tok-1" />);
    await userEvent.type(await screen.findByLabelText("Password"), "a-long-enough-password");
    await userEvent.click(screen.getByRole("button", { name: "Create account and join" }));
    const link = await screen.findByRole("link", { name: "Sign in and come back to this link" });
    expect(link).toHaveAttribute("href", `/sign-in?next=${encodeURIComponent("/invite/tok-1")}`);
  });
});

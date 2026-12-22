import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ForgotPasswordForm, RESET_SENT } from "@/components/auth/ForgotPasswordForm";
import { ResetPasswordForm } from "@/components/auth/ResetPasswordForm";
import { api } from "@/lib/api/source";
import { newPasswordProblem } from "@/lib/auth/password";
import { MOCK_RESET_TOKEN } from "@/lib/mocks/projects";
import { renderWithClient } from "../render";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }));

describe("ForgotPasswordForm", () => {
  it("shows the same message whatever the address", async () => {
    const spy = vi.spyOn(api, "requestPasswordReset");
    for (const email of ["cj@atlas.example", "nobody@nowhere.example"]) {
      const view = renderWithClient(<ForgotPasswordForm />);
      await userEvent.type(await screen.findByLabelText("Email"), email);
      await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
      expect(await screen.findByText(RESET_SENT)).toBeInTheDocument();
      expect(spy).toHaveBeenLastCalledWith(email);
      view.unmount();
    }
    spy.mockRestore();
  });

  it("checks the address before calling the server", async () => {
    const spy = vi.spyOn(api, "requestPasswordReset");
    renderWithClient(<ForgotPasswordForm />);
    await userEvent.type(await screen.findByLabelText("Email"), "not-an-email");
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText(/Enter an email address/)).toBeInTheDocument();
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });

  it("explains what to do when the server cannot send mail", async () => {
    const spy = vi.spyOn(api, "authConfig").mockResolvedValue({
      oidc: { enabled: false, label: "" },
      password_reset: false,
      remember_days: 30,
    });
    renderWithClient(<ForgotPasswordForm />);
    expect(await screen.findByText(/cannot send email/)).toBeInTheDocument();
    spy.mockRestore();
  });
});

describe("ResetPasswordForm", () => {
  it("says early when the link is invalid or expired", async () => {
    renderWithClient(<ResetPasswordForm token="not-a-real-token" />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/invalid, already used or expired/);
    expect(screen.getByRole("link", { name: "Send a new link" })).toHaveAttribute(
      "href",
      "/forgot-password",
    );
  });

  it("asks for the link when there is no token", () => {
    renderWithClient(<ResetPasswordForm token={null} />);
    expect(screen.getByRole("alert")).toHaveTextContent(/needs the link/);
  });

  it("checks the rules and the repeat, then sets the password", async () => {
    const confirm = vi.spyOn(api, "confirmPasswordReset");
    renderWithClient(<ResetPasswordForm token={MOCK_RESET_TOKEN} />);
    const password = await screen.findByLabelText("New password");
    await waitFor(() => {
      expect(password).toBeEnabled();
    });
    await userEvent.type(password, "short");
    await userEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByText("Use at least 12 characters.")).toBeInTheDocument();
    await userEvent.clear(password);
    await userEvent.type(password, "a long new password");
    await userEvent.type(screen.getByLabelText("Repeat the new password"), "a different one!!");
    await userEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByText("The two passwords differ.")).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
    await userEvent.clear(screen.getByLabelText("Repeat the new password"));
    await userEvent.type(screen.getByLabelText("Repeat the new password"), "a long new password");
    await userEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(
      await screen.findByText(/Every session of your account was signed out/),
    ).toBeInTheDocument();
    expect(confirm).toHaveBeenCalledWith(MOCK_RESET_TOKEN, "a long new password");
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/sign-in");
    confirm.mockRestore();
  });
});

describe("newPasswordProblem", () => {
  it("needs 12 characters and a matching repeat", () => {
    expect(newPasswordProblem("x", "x")?.field).toBe("password");
    expect(newPasswordProblem("123456789012", "123456789013")?.field).toBe("confirm");
    expect(newPasswordProblem("123456789012", "123456789012")).toBeNull();
  });
});

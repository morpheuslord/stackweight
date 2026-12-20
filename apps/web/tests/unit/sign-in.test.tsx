import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SignInForm } from "@/components/auth/SignInForm";
import { TotpForm } from "@/components/auth/TotpForm";
import { api } from "@/lib/api/source";
import type { Session } from "@/lib/api/types";
import { MOCK_PASSWORD, MOCK_TOTP } from "@/lib/mocks/projects";
import { TOTP_TOKEN_KEY } from "@/lib/next-path";

const SESSION: Session = {
  user: {
    id: "usr_cj",
    email: "cj@atlas.example",
    display_name: "CJ",
    is_superadmin: false,
    totp_enabled: false,
  },
  csrf_token: "csrf",
  mfa_enrolment_required: false,
};

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace: push }) }));

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("SignInForm", () => {
  beforeEach(() => {
    push.mockReset();
    sessionStorage.clear();
  });

  it("shows error under password field on 401", async () => {
    wrap(<SignInForm />);
    await userEvent.type(screen.getByLabelText("Email"), "cj@atlas.example");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    const password = screen.getByLabelText("Password");
    await waitFor(() => {
      expect(password).toHaveAttribute("aria-invalid", "true");
    });
    expect(password).toHaveAccessibleDescription("Email or password is incorrect.");
    expect(push).not.toHaveBeenCalled();
  });

  it("disables submit while pending", async () => {
    let release: () => void = () => undefined;
    const spy = vi.spyOn(api, "login").mockImplementation(
      () =>
        new Promise((resolve) => {
          release = () => {
            resolve(SESSION);
          };
        }),
    );
    wrap(<SignInForm />);
    await userEvent.type(screen.getByLabelText("Email"), "cj@atlas.example");
    await userEvent.type(screen.getByLabelText("Password"), MOCK_PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Sign in/ })).toBeDisabled();
    });
    release();
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/");
    });
    spy.mockRestore();
  });

  it("validates the email before calling the server", async () => {
    const spy = vi.spyOn(api, "login");
    wrap(<SignInForm />);
    await userEvent.type(screen.getByLabelText("Email"), "not-an-email");
    await userEvent.type(screen.getByLabelText("Password"), "x");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(
      await screen.findByText("Enter an email address, for example name@company.com."),
    ).toBeInTheDocument();
    expect(spy).not.toHaveBeenCalled();
  });

  it("goes to the code step when TOTP is enabled", async () => {
    wrap(<SignInForm />);
    await userEvent.type(screen.getByLabelText("Email"), "totp@atlas.example");
    await userEvent.type(screen.getByLabelText("Password"), MOCK_PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/sign-in/totp");
    });
    expect(sessionStorage.getItem(TOTP_TOKEN_KEY)).toBe("mfa_mock");
  });

  it("shows the SSO button only when OIDC is configured", async () => {
    const spy = vi.spyOn(api, "authConfig");
    spy.mockResolvedValueOnce({ oidc: { enabled: true, label: "Atlas SSO" } });
    const first = wrap(<SignInForm />);
    expect(await screen.findByRole("link", { name: "Sign in with Atlas SSO" })).toBeInTheDocument();
    first.unmount();
    spy.mockResolvedValueOnce({ oidc: { enabled: false, label: "" } });
    wrap(<SignInForm />);
    await waitFor(() => {
      expect(spy).toHaveBeenCalledTimes(2);
    });
    expect(screen.queryByRole("link", { name: /SSO/ })).not.toBeInTheDocument();
    spy.mockRestore();
  });
});

describe("TotpForm", () => {
  it("rejects a wrong code and accepts the right one", async () => {
    sessionStorage.setItem(TOTP_TOKEN_KEY, "mfa_mock");
    wrap(<TotpForm />);
    const input = screen.getByLabelText("Six-digit code");
    await userEvent.type(input, "000000");
    await userEvent.click(screen.getByRole("button", { name: "Verify code" }));
    expect(await screen.findByText(/did not match/)).toBeInTheDocument();
    await userEvent.clear(input);
    await userEvent.type(input, MOCK_TOTP);
    await userEvent.click(screen.getByRole("button", { name: "Verify code" }));
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/");
    });
  });
});

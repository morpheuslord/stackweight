import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SignInForm } from "@/components/auth/SignInForm";
import { TotpForm } from "@/components/auth/TotpForm";
import { ApiError } from "@/lib/api/errors";
import { api } from "@/lib/api/source";
import type { Session } from "@/lib/api/types";
import { MOCK_PASSWORD, MOCK_TOTP } from "@/lib/mocks/projects";
import { clearPendingSignIn, pendingSignIn, setPendingSignIn } from "@/lib/auth/pending-sign-in";
import { safeNext, SSO_ERRORS, ssoErrorMessage } from "@/lib/next-path";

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

const CONFIG = {
  oidc: { enabled: false, label: "" },
  password_reset: true,
  remember_days: 30,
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
    clearPendingSignIn();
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
    expect(pendingSignIn()?.mfaToken).toBe("mfa_mock");
    expect(sessionStorage.length).toBe(0);
  });

  it("shows the SSO button only when OIDC is configured", async () => {
    const spy = vi.spyOn(api, "authConfig");
    spy.mockResolvedValueOnce({ ...CONFIG, oidc: { enabled: true, label: "Atlas SSO" } });
    const first = wrap(<SignInForm />);
    expect(
      await screen.findByRole("link", { name: "Continue with Atlas SSO" }),
    ).toBeInTheDocument();
    first.unmount();
    spy.mockResolvedValueOnce({ ...CONFIG, oidc: { enabled: false, label: "" } });
    wrap(<SignInForm />);
    await waitFor(() => {
      expect(spy).toHaveBeenCalledTimes(2);
    });
    expect(screen.queryByRole("link", { name: /SSO/ })).not.toBeInTheDocument();
    spy.mockRestore();
  });
});

describe("keep me signed in and password reset", () => {
  beforeEach(() => {
    push.mockReset();
    clearPendingSignIn();
  });

  it("sends remember when the box is ticked, and carries it to the code step", async () => {
    const spy = vi.spyOn(api, "login");
    wrap(<SignInForm />);
    await userEvent.type(screen.getByLabelText("Email"), "totp@atlas.example");
    await userEvent.type(screen.getByLabelText("Password"), MOCK_PASSWORD);
    await userEvent.click(screen.getByLabelText("Keep me signed in on this device"));
    expect(await screen.findByText(/For 30 days/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith("totp@atlas.example", MOCK_PASSWORD, true);
    });
    expect(pendingSignIn()?.remember).toBe(true);
    const verify = vi.spyOn(api, "verifyTotp").mockResolvedValue(SESSION);
    wrap(<TotpForm />);
    await userEvent.type(screen.getAllByLabelText("Six-digit code")[0] as HTMLElement, MOCK_TOTP);
    await userEvent.click(screen.getByRole("button", { name: "Verify code" }));
    await waitFor(() => {
      expect(verify).toHaveBeenCalledWith("mfa_mock", MOCK_TOTP, true);
    });
    spy.mockRestore();
    verify.mockRestore();
  });

  it("leaves remember off by default", async () => {
    const spy = vi.spyOn(api, "login");
    wrap(<SignInForm />);
    await userEvent.type(screen.getByLabelText("Email"), "cj@atlas.example");
    await userEvent.type(screen.getByLabelText("Password"), MOCK_PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith("cj@atlas.example", MOCK_PASSWORD, false);
    });
    spy.mockRestore();
  });

  it("offers Forgot it? only when the server can mail a reset link", async () => {
    const spy = vi.spyOn(api, "authConfig");
    spy.mockResolvedValueOnce(CONFIG);
    const first = wrap(<SignInForm />);
    expect(await screen.findByRole("link", { name: "Forgot it?" })).toHaveAttribute(
      "href",
      "/forgot-password",
    );
    first.unmount();
    spy.mockResolvedValueOnce({ ...CONFIG, password_reset: false });
    wrap(<SignInForm />);
    expect(await screen.findByText("Ask an admin to reset it")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Forgot it?" })).not.toBeInTheDocument();
    spy.mockRestore();
  });
});

describe("TotpForm", () => {
  it("rejects a wrong code and accepts the right one", async () => {
    setPendingSignIn("mfa_mock", "/");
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

describe("sign-in flow", () => {
  beforeEach(() => {
    push.mockReset();
    sessionStorage.clear();
    clearPendingSignIn();
  });

  async function submit(email = "cj@atlas.example", password = MOCK_PASSWORD) {
    await userEvent.type(screen.getByLabelText("Email"), email);
    await userEvent.type(screen.getByLabelText("Password"), password);
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  }

  it("returns to the page that sent the person to sign-in", async () => {
    wrap(<SignInForm next="/atlas-team/p/shop?tab=costs" />);
    await submit();
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/atlas-team/p/shop?tab=costs");
    });
  });

  it("ignores a next address on another site", async () => {
    wrap(<SignInForm next="//evil.example/steal" />);
    await submit();
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/");
    });
  });

  it("keeps where to go next for after the code step", async () => {
    wrap(<SignInForm next="/atlas-team/projects" />);
    await submit("totp@atlas.example");
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/sign-in/totp");
    });
    expect(pendingSignIn()?.next).toBe("/atlas-team/projects");
  });

  it("sends a session that must enrol a second factor to account settings", async () => {
    const spy = vi
      .spyOn(api, "login")
      .mockResolvedValue({ ...SESSION, mfa_enrolment_required: true });
    wrap(<SignInForm />);
    await submit();
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/account?enrol=1");
    });
    spy.mockRestore();
  });

  it("shows the server's message when sign-in is rate limited", async () => {
    const spy = vi.spyOn(api, "login").mockRejectedValue(
      new ApiError({
        type: "about:blank",
        title: "Too Many Requests",
        status: 429,
        detail: "Too many attempts. Wait and try again.",
      }),
    );
    wrap(<SignInForm />);
    await submit();
    expect(await screen.findByText("Too many attempts. Wait and try again.")).toBeInTheDocument();
    spy.mockRestore();
  });

  it("shows why single sign-on failed", () => {
    wrap(<SignInForm ssoError={ssoErrorMessage("no_account")} />);
    expect(screen.getByRole("alert")).toHaveTextContent(/no Stackweight account for you yet/);
  });

  it("after single sign-on the code step sends no challenge and explains an expiry", async () => {
    const spy = vi
      .spyOn(api, "verifyTotp")
      .mockRejectedValue(new ApiError({ type: "about:blank", title: "Unauthorized", status: 401 }));
    wrap(<TotpForm />);
    await userEvent.type(screen.getByLabelText("Six-digit code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Verify code" }));
    expect(await screen.findByText(/Your sign-in expired/)).toBeInTheDocument();
    expect(spy).toHaveBeenCalledWith(null, "123456", false);
    spy.mockRestore();
  });

  it("accepts a recovery code", async () => {
    const spy = vi.spyOn(api, "verifyTotp").mockResolvedValue(SESSION);
    setPendingSignIn("mfa_mock", "/");
    wrap(<TotpForm />);
    await userEvent.click(screen.getByRole("button", { name: "Use a recovery code instead" }));
    await userEvent.type(screen.getByLabelText("Recovery code"), "7KQ2-M9XA");
    await userEvent.click(screen.getByRole("button", { name: "Verify code" }));
    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith("mfa_mock", "7KQ2-M9XA", false);
    });
    expect(pendingSignIn()).toBeNull();
    spy.mockRestore();
  });
});

describe("next-path", () => {
  it("accepts only same-site paths outside sign-in and the API", () => {
    expect(safeNext("/atlas-team/projects")).toBe("/atlas-team/projects");
    for (const bad of [
      "https://evil.example",
      "//evil.example",
      "/\\evil",
      "/api/v1/x",
      "/sign-in",
    ]) {
      expect(safeNext(bad)).toBe("/");
    }
    expect(safeNext(null)).toBe("/");
  });

  it("names every sso_error code the server sends", () => {
    for (const code of ["invalid_state", "provider_error", "email_not_verified", "no_account"]) {
      expect(SSO_ERRORS[code]).toBeTruthy();
    }
    expect(ssoErrorMessage("something_new")).toMatch(/Single sign-on failed/);
    expect(ssoErrorMessage(undefined)).toBeNull();
  });
});

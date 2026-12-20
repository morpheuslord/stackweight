/**
 * Where to go after signing in. Only same-site paths are accepted, so a crafted link cannot
 * send someone to another site after they enter their password.
 */
export function safeNext(value: string | null | undefined, fallback = "/"): string {
  if (!value) return fallback;
  if (!value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return fallback;
  if (value.startsWith("/api/") || value.startsWith("/sign-in")) return fallback;
  return value;
}

/** Messages for the `sso_error` codes the server's OIDC callback redirects with. */
export const SSO_ERRORS: Record<string, string> = {
  invalid_state:
    "Single sign-on took too long or was started in another browser. Try again from this page.",
  provider_error:
    "The identity provider did not complete the sign-in. Try again, and ask your administrator if it keeps failing.",
  email_not_verified:
    "Your identity provider has not confirmed your email address. Confirm it there, then try again.",
  no_account:
    "There is no Stackweight account for you yet. Ask an organisation admin for an invitation.",
};

export function ssoErrorMessage(code: string | null | undefined): string | null {
  if (!code) return null;
  return SSO_ERRORS[code] ?? "Single sign-on failed. Try again, or sign in with your password.";
}

export const TOTP_TOKEN_KEY = "stackweight-mfa-token";
export const NEXT_KEY = "stackweight-next";

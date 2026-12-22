/**
 * Build-time settings, read from NEXT_PUBLIC_ variables.
 *
 * MOCK_MODE: with NEXT_PUBLIC_STACKWEIGHT_MOCK=1 every query is answered from fixtures in
 * lib/mocks and nothing calls a server. Otherwise the app calls the Stackweight API on its
 * own origin.
 */
export const MOCK_MODE = process.env.NEXT_PUBLIC_STACKWEIGHT_MOCK === "1";

/**
 * The single sign-on button's label, for example "Company SSO". Set it when the server has
 * OIDC configured; unset means no button. The server has no endpoint that says whether OIDC
 * is on, so this is configured on the web app too.
 */
export const SSO_LABEL: string | undefined =
  process.env.NEXT_PUBLIC_STACKWEIGHT_SSO_LABEL?.trim() || undefined;

/** The release the web app was built for (the API description's version). */
export const APP_VERSION: string = process.env.NEXT_PUBLIC_STACKWEIGHT_VERSION ?? "";

/**
 * The second-factor challenge between the password step and the code step.
 *
 * The challenge token is a credential for the next few minutes, so it is kept in memory only,
 * never in sessionStorage or localStorage where any script on the origin, or a browser
 * extension, could read it after the tab closes. Moving from /sign-in to /sign-in/totp is a
 * client-side navigation, so the module state survives it; a full reload drops the token and
 * the person signs in again.
 */
interface PendingSignIn {
  mfaToken: string;
  next: string;
  /** "Keep me signed in" was ticked on the password step. */
  remember: boolean;
}

let pending: PendingSignIn | null = null;

/** Remember the challenge token and where to go after the code step. */
export function setPendingSignIn(mfaToken: string, next: string, remember = false): void {
  pending = { mfaToken, next, remember };
}

/** The current challenge, or null when there is none (for example after a reload). */
export function pendingSignIn(): PendingSignIn | null {
  return pending;
}

/** Forget the challenge once it is used or abandoned. */
export function clearPendingSignIn(): void {
  pending = null;
}

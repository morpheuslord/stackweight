/** Reads the base32 secret from an otpauth:// URI, for people who type it into their app. */
export function secretFromUri(uri: string): string | null {
  try {
    const secret = new URL(uri).searchParams.get("secret");
    return secret ? secret.toUpperCase() : null;
  } catch {
    return null;
  }
}

/** Groups a secret in fours so it can be read and typed: "JBSW Y3DP EHPK 3PXP". */
export function groupSecret(secret: string): string {
  return secret.replace(/(.{4})(?=.)/g, "$1 ");
}

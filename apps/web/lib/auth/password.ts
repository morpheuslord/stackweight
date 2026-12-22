/** The password rules every form checks before the server does: 12 or more characters. */
export const PASSWORD_MIN = 12;

/** A sentence for what is wrong with a new password and its repeat, or null when both pass. */
export function newPasswordProblem(
  password: string,
  confirm: string,
): { field: "password" | "confirm"; message: string } | null {
  if (password.length < PASSWORD_MIN)
    return { field: "password", message: `Use at least ${String(PASSWORD_MIN)} characters.` };
  if (password !== confirm) return { field: "confirm", message: "The two passwords differ." };
  return null;
}

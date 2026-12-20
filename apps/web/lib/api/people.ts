/** How people are named on screen. */
import type { User } from "./types";

/** The name to show for a user: their display name, or the part of the email before the @. */
export function displayName(user: Pick<User, "display_name" | "email">): string {
  const name = user.display_name?.trim();
  return name || (user.email.split("@")[0] ?? user.email);
}

export function initialsOf(name: string): string {
  const parts = name.split(/[\s._-]+/).filter(Boolean);
  const letters =
    parts.length > 1 ? (parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "") : name.slice(0, 2);
  return letters.toUpperCase();
}

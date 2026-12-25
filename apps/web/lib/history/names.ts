/** Why a branch or tag name can't be used, or null. The server checks the same rules. */
export function nameProblem(name: string, taken: string[] = []): string | null {
  if (!name) return "Give it a name.";
  if (name.length > 100) return "Use up to 100 characters.";
  if (!/^[A-Za-z0-9][\w./-]*$/.test(name) || name.includes("..") || /[./]$/.test(name))
    return "Use letters, digits, dots, slashes and hyphens, starting with a letter or digit.";
  if (/^\d+$/.test(name)) return "Add a letter: a name of only digits reads as a scan's number.";
  if (taken.includes(name)) return `${name} is taken. Choose another.`;
  return null;
}

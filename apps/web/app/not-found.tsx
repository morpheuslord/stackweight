import Link from "next/link";

export default function NotFound() {
  return (
    <main id="main" className="mx-auto flex min-h-dvh max-w-md flex-col justify-center gap-3 px-6">
      <h1 className="type-heading text-h1">Not found</h1>
      <p className="text-ink-2">
        This page does not exist, or you do not have access to it. Projects you cannot open also
        show as not found.
      </p>
      <Link
        href="/atlas-team/projects"
        className="font-medium text-accent underline underline-offset-4"
      >
        Go to projects
      </Link>
    </main>
  );
}

import type { ReactNode } from "react";
import { AuthAside } from "@/components/auth/AuthAside";
import { ServerLine } from "@/components/auth/ServerLine";
import { MockBadge } from "@/components/ui/MockBadge";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { CropMarks } from "@/components/ui/TitleBlock";

/**
 * The auth pages are one drawing sheet: on the left, a section through a stack on a dot
 * grid; on the right, the form on a card with crop marks.
 */
export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="grid min-h-dvh bg-paper lg:grid-cols-[minmax(0,1fr)_560px]">
      <AuthAside />
      <div className="relative flex flex-col items-center justify-start bg-paper px-5 pt-2 pb-24 lg:justify-center lg:bg-surface lg:px-0 lg:py-20">
        <header className="absolute top-[22px] right-6 hidden items-center gap-2 lg:flex">
          <MockBadge />
          <ThemeToggle />
        </header>
        <main
          id="main"
          className="crop sheet w-full max-w-[400px] px-[22px] pt-7 pb-[22px] sm:px-9 sm:pt-9 sm:pb-7"
        >
          <CropMarks className="max-lg:hidden" />
          {children}
        </main>
        <footer>
          <ServerLine />
        </footer>
      </div>
    </div>
  );
}

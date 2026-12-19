import type { ReactNode } from "react";
import { SectionDrawing } from "@/components/auth/SectionDrawing";
import { Logo } from "@/components/ui/Logo";
import { MockBadge } from "@/components/ui/MockBadge";
import { ThemeToggle } from "@/components/ui/ThemeToggle";

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(420px,520px)_1fr]">
      <div className="flex flex-col bg-surface px-8 py-7 sm:px-12">
        <div className="flex items-center justify-between">
          <Logo />
          <div className="flex items-center gap-2">
            <MockBadge />
            <ThemeToggle />
          </div>
        </div>
        <main id="main" className="flex flex-1 flex-col justify-center py-10">
          {children}
        </main>
        <p className="text-caption text-ink-3">Self-hosted. Your stacks stay on your server.</p>
      </div>
      <div className="canvas-grid relative hidden items-center justify-center border-l border-line px-10 lg:flex">
        <SectionDrawing />
      </div>
    </div>
  );
}

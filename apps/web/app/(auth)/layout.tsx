import type { ReactNode } from "react";
import { CropMarks, DrawingFrame } from "@/components/auth/DrawingFrame";
import { SectionDrawing } from "@/components/auth/SectionDrawing";
import { Logo } from "@/components/ui/Logo";
import { MockBadge } from "@/components/ui/MockBadge";
import { ThemeToggle } from "@/components/ui/ThemeToggle";

/**
 * The auth pages sit on one drawing sheet: a drafting-table grid inside a drawing border,
 * the stack section on the left, and the form on a sheet with crop marks on the right.
 */
export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="relative isolate min-h-dvh overflow-hidden bg-paper">
      <div className="canvas-grid absolute inset-0 -z-20" />
      <div
        aria-hidden
        className="absolute inset-0 -z-10"
        style={{
          background:
            "radial-gradient(60rem 36rem at 72% 8%, color-mix(in srgb, var(--accent) 16%, transparent), transparent 65%), radial-gradient(40rem 30rem at 8% 100%, color-mix(in srgb, var(--band-high) 7%, transparent), transparent 70%)",
        }}
      />
      <DrawingFrame />

      <div className="relative mx-auto flex min-h-dvh w-full max-w-[1320px] flex-col px-6 py-8 sm:px-14 sm:py-12">
        <header className="flex items-center justify-between">
          <Logo />
          <div className="flex items-center gap-2">
            <MockBadge />
            <ThemeToggle />
          </div>
        </header>

        <div className="grid flex-1 items-center gap-10 py-10 lg:grid-cols-[minmax(0,1.25fr)_minmax(360px,430px)] lg:gap-16">
          <section className="hidden lg:block">
            <p className="font-mono text-micro tracking-[0.18em] text-accent uppercase">
              Cost and load, read from your code
            </p>
            <p className="type-heading mt-4 max-w-[17ch] text-[clamp(2.4rem,4.2vw,3.7rem)] leading-[1.02] text-ink">
              What your stack costs. <span className="text-ink-3">Where it gives way first.</span>
            </p>
            <p className="mt-5 max-w-[52ch] text-lead text-ink-2">
              Stackweight reads Terraform and Ansible without running them, prices every resource on
              AWS, Azure and GCP, and shows which part saturates as traffic grows.
            </p>
            <div className="mt-8 -ml-2">
              <SectionDrawing />
            </div>
          </section>

          <main id="main" className="relative mx-auto w-full max-w-[430px] lg:mx-0">
            <div className="relative rounded-sheet border border-line bg-surface/92 px-7 py-9 shadow-float backdrop-blur-md sm:px-10 sm:py-11">
              <CropMarks />
              {children}
            </div>
          </main>
        </div>

        <footer className="grid grid-cols-2 border border-line bg-surface/70 text-micro text-ink-3 backdrop-blur-sm sm:grid-cols-[1fr_auto_auto]">
          <p className="col-span-2 border-b border-line px-3 py-2 text-caption sm:col-span-1 sm:border-r sm:border-b-0">
            Self-hosted. Your stacks stay on your server.
          </p>
          <p className="border-r border-line px-3 py-2 font-mono tracking-wide uppercase">
            Terraform · Ansible
          </p>
          <p className="px-3 py-2 font-mono tracking-wide uppercase">AWS · Azure · GCP</p>
        </footer>
      </div>
    </div>
  );
}

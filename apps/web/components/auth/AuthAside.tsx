import { Logo } from "@/components/ui/Logo";
import { MockBadge } from "@/components/ui/MockBadge";
import { RangeRule } from "@/components/ui/RangeRule";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { TitleBlock } from "@/components/ui/TitleBlock";
import { SectionDrawing } from "./SectionDrawing";

/** Left half of the auth pages: the claim, a sample readout and the stack section drawing. */
export function AuthAside() {
  return (
    <section
      aria-label="About Stackweight"
      className="dotgrid relative flex flex-col overflow-hidden px-5 pt-5 lg:min-h-dvh lg:border-r lg:border-line lg:px-12 lg:pt-9"
    >
      <div className="flex items-center justify-between">
        <Logo />
        <div className="flex items-center gap-2 lg:hidden">
          <MockBadge />
          <ThemeToggle />
        </div>
      </div>
      <div className="mt-7 max-w-[680px] lg:mt-11">
        <p className="eyebrow mb-3.5">sheet 01 · section through a stack</p>
        <p className="text-[32px] leading-[1.02] font-semibold tracking-[-0.022em] [font-stretch:82%] lg:text-display">
          Know what your stack costs,
          <br />
          <span className="text-ink-3">and which part gives way first.</span>
        </p>
        <p className="mt-4 hidden max-w-[520px] text-lead text-ink-2 lg:block">
          Upload Terraform, Ansible, CloudFormation, CDK, Azure ARM, Bicep or Kubernetes.
          Stackweight prices every resource, with a range, and loads it with your traffic until
          something saturates.
        </p>
        <div className="mt-7 hidden items-center gap-3.5 lg:flex" aria-hidden>
          <div>
            <p className="readout-k">dating-app, monthly</p>
            <p className="readout-v">$897</p>
          </div>
          <RangeRule low={771} expected={897} high={1184} className="w-[220px]" />
        </div>
      </div>
      <SectionDrawing className="pointer-events-none absolute right-10 bottom-[60px] hidden h-auto w-[min(820px,58vw,calc((100dvh-490px)*1.6))] xl:block" />
      <div className="absolute right-12 bottom-6 left-12 hidden items-center gap-4 xl:flex">
        <div className="legend">
          <span>
            <span className="swatch fill-low" /> under 60%
          </span>
          <span>
            <span className="swatch fill-mid" /> 60 to 90%
          </span>
          <span>
            <span className="swatch fill-high" /> over 90%
          </span>
        </div>
        <span className="flex-1" />
        <TitleBlock
          cells={[
            { k: "sheet", v: "01" },
            { k: "title", v: "Sign in" },
            { k: "scale", v: "1 : 1" },
          ]}
        />
      </div>
    </section>
  );
}

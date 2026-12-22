import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/** The corner of a drawing sheet: a few key/value cells, used in page footers. */
export function TitleBlock({
  cells,
  className,
}: {
  cells: { k: string; v: ReactNode }[];
  className?: string;
}) {
  return (
    <div className={cn("titleblock", className)}>
      {cells.map((c) => (
        <div key={c.k}>
          <span className="k">{c.k}</span>
          <span className="v">{c.v}</span>
        </div>
      ))}
    </div>
  );
}

/** Footer of a page: a sentence on the left and the title block on the right. */
export function SheetFoot({
  children,
  sheet,
  title,
  extra = [],
}: {
  children?: ReactNode;
  sheet: string;
  title: string;
  extra?: { k: string; v: ReactNode }[];
}) {
  return (
    <footer className="sheet-foot">
      <div className="min-w-0 flex-1">{children}</div>
      <TitleBlock cells={[{ k: "sheet", v: sheet }, { k: "title", v: title }, ...extra]} />
    </footer>
  );
}

/** Four corner ticks outside a box (the box needs the `crop` class). */
export function CropMarks() {
  return (
    <>
      <span aria-hidden className="cm tl" />
      <span aria-hidden className="cm tr" />
      <span aria-hidden className="cm bl" />
      <span aria-hidden className="cm br" />
    </>
  );
}

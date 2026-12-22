/**
 * The border of an engineering drawing around the auth pages: a hairline frame, ruler ticks
 * along the edges, zone letters and numbers, and crop marks in the corners. Decorative only.
 */
const ZONES_X = ["1", "2", "3", "4", "5", "6", "7", "8"];
const ZONES_Y = ["A", "B", "C", "D", "E", "F"];

export function DrawingFrame() {
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 hidden select-none sm:block">
      <div className="absolute inset-3 rounded-[4px] border border-line" />
      <div className="absolute inset-[22px] border border-line/70" />
      {/* zone numbers across the top and bottom, letters down the sides */}
      <div className="absolute inset-x-[22px] top-3 flex h-[10px] justify-around">
        {ZONES_X.map((z) => (
          <span key={z} className="font-mono text-[9px] leading-[10px] text-ink-3/80">
            {z}
          </span>
        ))}
      </div>
      <div className="absolute inset-x-[22px] bottom-3 flex h-[10px] justify-around">
        {ZONES_X.map((z) => (
          <span key={z} className="font-mono text-[9px] leading-[10px] text-ink-3/80">
            {z}
          </span>
        ))}
      </div>
      <div className="absolute inset-y-[22px] left-3 flex w-[10px] flex-col justify-around">
        {ZONES_Y.map((z) => (
          <span key={z} className="text-center font-mono text-[9px] text-ink-3/80">
            {z}
          </span>
        ))}
      </div>
      <div className="absolute inset-y-[22px] right-3 flex w-[10px] flex-col justify-around">
        {ZONES_Y.map((z) => (
          <span key={z} className="text-center font-mono text-[9px] text-ink-3/80">
            {z}
          </span>
        ))}
      </div>
      {/* fine ruler ticks just inside the inner frame */}
      <div
        className="absolute inset-x-[22px] top-[22px] h-2"
        style={{
          backgroundImage:
            "repeating-linear-gradient(90deg, var(--line) 0 1px, transparent 1px 12px)",
        }}
      />
      <div
        className="absolute inset-y-[22px] left-[22px] w-2"
        style={{
          backgroundImage:
            "repeating-linear-gradient(180deg, var(--line) 0 1px, transparent 1px 12px)",
        }}
      />
    </div>
  );
}

/** Corner crop marks for a card, like the registration marks on a printed sheet. */
export function CropMarks() {
  const mark = "absolute size-3 border-ink-3/70";
  return (
    <span aria-hidden className="pointer-events-none">
      <span className={`${mark} -top-1.5 -left-1.5 border-t border-l`} />
      <span className={`${mark} -top-1.5 -right-1.5 border-t border-r`} />
      <span className={`${mark} -bottom-1.5 -left-1.5 border-b border-l`} />
      <span className={`${mark} -right-1.5 -bottom-1.5 border-r border-b`} />
    </span>
  );
}

/** Logarithmic slider mapping: position 0..STEPS to a value between min and max. */
export const STEPS = 1000;

export function toPosition(value: number, min: number, max: number): number {
  const v = Math.min(max, Math.max(min, value));
  return Math.round(
    ((Math.log10(v) - Math.log10(min)) / (Math.log10(max) - Math.log10(min))) * STEPS,
  );
}

export function fromPosition(pos: number, min: number, max: number): number {
  const v = 10 ** (Math.log10(min) + (pos / STEPS) * (Math.log10(max) - Math.log10(min)));
  // Keep slider values readable: 3 significant figures.
  return Number(v.toPrecision(3));
}

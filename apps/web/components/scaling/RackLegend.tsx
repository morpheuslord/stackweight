import type { Rack as RackState } from "@/lib/scaling";
import { ChangeTag, Rack } from "./Rack";

const NONE: RackState = {
  unit: "instances",
  ready: 0,
  starting: 0,
  draining: 0,
  waiting: 0,
  warm: 0,
  failed: 0,
  low: 0,
  high: 1,
  change: null,
};

const REST: RackState = { ...NONE, ready: 2, low: 1, high: 4 };
const FULL: RackState = { ...NONE, ready: 3, low: 1, high: 3 };

const SIGNS: [string, Partial<RackState>][] = [
  ["ready", { ready: 1, low: 1 }],
  ["starting", { starting: 1 }],
  ["no place yet", { waiting: 1 }],
  ["leaving", { draining: 1 }],
];

const change = (before: number, after: number): RackState => ({
  ...NONE,
  change: { at_s: 0, before, after, reason: "rule", text: "", at_most: false },
});

/** The signs of a part that scales, the same under every map. A phone has room for them on request. */
export function RackLegend({ moving }: { moving: boolean }) {
  const atRest = (
    <span className="inline-flex items-center gap-1.5">
      <Rack rack={REST} />
      scales, fewest to most
    </span>
  );
  if (!moving)
    return (
      <>
        {atRest}
        <span className="inline-flex items-center gap-1.5">
          <Rack rack={{ ...NONE, added: 1 }} bare />
          added by the peak
        </span>
      </>
    );
  const signs = (
    <>
      {atRest}
      {SIGNS.map(([word, state]) => (
        <span key={word} className="inline-flex items-center gap-1.5">
          <Rack rack={{ ...NONE, ...state }} bare />
          {word}
        </span>
      ))}
      <span className="inline-flex items-center gap-1.5">
        <Rack rack={FULL} />
        at its most
      </span>
      <span className="inline-flex items-center gap-1">
        <ChangeTag rack={change(1, 3)} />
        <ChangeTag rack={change(3, 2)} />
        grows, shrinks
      </span>
    </>
  );
  return (
    <>
      <span className="contents max-sm:hidden">{signs}</span>
      <details className="basis-full sm:hidden">
        <summary className="cursor-pointer py-1">Signs of scaling</summary>
        <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 pb-1">{signs}</div>
      </details>
    </>
  );
}

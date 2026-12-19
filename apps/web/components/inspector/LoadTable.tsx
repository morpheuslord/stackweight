import { Meter } from "@/components/ui/Meter";
import type { DimensionLoad } from "@/lib/api/types";
import { count, percent } from "@/lib/format";
import { bandOf } from "@/lib/lenses/bands";

interface LoadTableProps {
  dimensions: DimensionLoad[];
  selected: string | null;
  onSelect: (dimension: string) => void;
}

/** Demand at peak against capacity per dimension. Choosing a row shows its "why" tree. */
export function LoadTable({ dimensions, selected, onSelect }: LoadTableProps) {
  return (
    <table className="w-full text-caption">
      <caption className="sr-only">Load at peak by dimension</caption>
      <thead>
        <tr className="text-left text-ink-3">
          <th scope="col" className="py-1 font-medium">
            Dimension
          </th>
          <th scope="col" className="py-1 text-right font-medium">
            Demand
          </th>
          <th scope="col" className="py-1 text-right font-medium">
            Capacity
          </th>
          <th scope="col" className="w-[38%] py-1 pl-3 font-medium">
            Used
          </th>
        </tr>
      </thead>
      <tbody>
        {dimensions.map((d) => (
          <tr
            key={d.dimension}
            className={`border-t border-line ${selected === d.dimension ? "bg-accent-weak" : ""}`}
          >
            <th scope="row" className="py-1.5 text-left font-normal">
              <button
                type="button"
                onClick={() => {
                  onSelect(d.dimension);
                }}
                aria-pressed={selected === d.dimension}
                className="text-left font-medium text-accent underline-offset-4 hover:underline"
              >
                {d.dimension}
              </button>
            </th>
            <td className="tnum py-1.5 text-right">{count(d.demand_peak)}</td>
            <td className="tnum py-1.5 text-right">
              {d.capacity === null ? "n/a" : count(d.capacity)}
            </td>
            <td className="py-1.5 pl-3">
              {d.utilisation === null ? (
                <span className="text-ink-3" title={d.reason ?? undefined}>
                  not assessable
                </span>
              ) : (
                <Meter
                  value={d.utilisation}
                  band={bandOf(d.utilisation)}
                  label={percent(d.utilisation)}
                  name={`${d.dimension} used at peak`}
                />
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

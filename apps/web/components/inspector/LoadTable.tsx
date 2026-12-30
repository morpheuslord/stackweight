import { Meter } from "@/components/ui/Meter";
import type { DimensionLoad } from "@/lib/api/types";
import { amount, dimensionName } from "@/lib/dimensions";
import { percent } from "@/lib/format";
import { bandOf } from "@/lib/lenses/bands";

interface LoadTableProps {
  dimensions: DimensionLoad[];
  selected: string | null;
  onSelect: (dimension: string) => void;
}

/** Demand at peak against capacity per dimension. Choosing a row shows its "why" tree. */
export function LoadTable({ dimensions, selected, onSelect }: LoadTableProps) {
  return (
    <table className="w-full text-control">
      <caption className="sr-only">Load at peak, limit by limit</caption>
      <thead>
        <tr className="text-left text-caption text-ink-3">
          <th scope="col" className="py-1 font-medium">
            Limit
          </th>
          <th scope="col" className="py-1 text-right font-medium">
            Peak
          </th>
          <th scope="col" className="py-1 pl-3 text-right font-medium">
            Capacity
          </th>
          <th scope="col" className="w-[34%] py-1 pl-3 font-medium">
            Load
          </th>
        </tr>
      </thead>
      <tbody>
        {dimensions.map((d) => (
          <tr
            key={d.dimension}
            className={`border-t border-line ${selected === d.dimension ? "bg-select" : ""}`}
          >
            <th scope="row" className="py-2.5 text-left font-normal">
              <button
                type="button"
                onClick={() => {
                  onSelect(d.dimension);
                }}
                aria-pressed={selected === d.dimension}
                className="text-left text-ink underline-offset-4 hover:underline"
              >
                {dimensionName(d.dimension)}
              </button>
            </th>
            <td className="fig py-2.5 text-right">{amount(d.demand_peak, d.unit)}</td>
            <td className="fig py-2.5 pl-3 text-right text-ink-3">
              {d.capacity === null ? "n/a" : amount(d.capacity, d.unit)}
            </td>
            <td className="py-2.5 pl-3">
              {d.utilisation === null ? (
                <span className="text-ink-3" title={d.reason ?? undefined}>
                  limit not known
                </span>
              ) : (
                <Meter
                  value={d.utilisation}
                  band={bandOf(d.utilisation)}
                  label={percent(d.utilisation)}
                  name={`${dimensionName(d.dimension)} used at peak`}
                />
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

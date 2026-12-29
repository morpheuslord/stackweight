/** What a total leaves out, and why a scan has nothing to draw. */
import type { Coverage, GraphView, LeftOut } from "./api/types";

/**
 * How many things the total leaves out: the resources without a price or with a charge that has
 * none, and what the code asks for that was not read or is not known. The server counts them this way for a project, so a
 * scan and its project say the same.
 */
export function withoutPrice(coverage: Coverage): number {
  return coverage.unpriced + coverage.partly_priced + coverage.left_out.length;
}

/** What kept a scan without any resource from being read; null when there is something to draw. */
export function unreadParts(view: GraphView, coverage: Coverage): LeftOut[] | null {
  return view.resources.length === 0 && coverage.left_out.length > 0 ? coverage.left_out : null;
}

/** A resource that stands in the files, not one worked out from them such as a standby copy. */
export function inCode(r: GraphView["resources"][number]): boolean {
  return r.derived === null && !/^(outside|service)\./.test(r.address);
}

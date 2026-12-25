import { Meter } from "@/components/ui/Meter";
import type { ClusterFit, NodePoolFit } from "@/lib/api/types";
import { money, percent } from "@/lib/format";
import { bandOf } from "@/lib/lenses/bands";

const figure = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const TOP = 50;

/** "kubernetes.kubernetes_deployment.shop/web" reads "shop/web", with its kind beside it. */
export function workloadName(address: string): { name: string; kind: string } {
  const match = /kubernetes_([a-z_]+)\.([^.#]+)$/.exec(address);
  return match
    ? { name: match[2] ?? address, kind: (match[1] ?? "").replaceAll("_", " ") }
    : { name: address, kind: "" };
}

const SERVICES = { eks: "Amazon EKS", aks: "Azure AKS", gke: "Google GKE" } as const;
const CLOUDS: Record<string, string> = { aws: "AWS", azure: "Azure", gcp: "Google Cloud" };

/** What a cluster runs on: its service, or where a self-managed one has its machines. */
export function serviceName({ service, cloud }: Pick<ClusterFit, "service" | "cloud">): string {
  if (service !== "self-managed") return SERVICES[service];
  return cloud === "own"
    ? "Self-managed, own hardware"
    : `Self-managed, on ${CLOUDS[cloud] ?? cloud}`;
}

function nodes(pool: NodePoolFit): string {
  if (pool.nodes === null) return "not known";
  const range =
    pool.fewest !== null && pool.most !== null && pool.fewest !== pool.most
      ? ` (${String(pool.fewest)} to ${String(pool.most)})`
      : "";
  return `${figure.format(pool.nodes)}${range}`;
}

function Share({ value, name }: { value: number | null; name: string }) {
  if (value === null) return <span className="text-ink-3">n/a</span>;
  return <Meter value={value} band={bandOf(value)} label={percent(value)} name={name} />;
}

const HEAD = "py-1 font-medium";
const NUMBER = "fig py-2 pl-3 text-right";

/** How full a Kubernetes cluster's nodes are, and what each workload costs of them. */
export function ClusterTables({ clusters }: { clusters: ClusterFit[] }) {
  return (
    <div className="max-h-[360px] space-y-6 overflow-auto">
      {clusters.map((cluster) => (
        <section key={cluster.address} aria-label={`Cluster ${cluster.address}`}>
          <h3 className="mb-2 font-mono text-[12.5px] text-ink">
            {cluster.address}{" "}
            <span className="font-sans text-caption text-ink-3">{serviceName(cluster)}</span>
          </h3>
          <table className="w-full text-control">
            <caption className="sr-only">Node pools of {cluster.address}</caption>
            <thead>
              <tr className="text-left text-caption text-ink-3">
                <th scope="col" className={HEAD}>
                  Node pool
                </th>
                <th scope="col" className={HEAD}>
                  Machine
                </th>
                <th scope="col" className={`${HEAD} text-right`}>
                  Nodes
                </th>
                <th scope="col" className={`${HEAD} w-[18%] pl-4`}>
                  CPU asked for
                </th>
                <th scope="col" className={`${HEAD} w-[18%] pl-4`}>
                  Memory asked for
                </th>
                <th scope="col" className={`${HEAD} text-right`}>
                  A month
                </th>
              </tr>
            </thead>
            <tbody>
              {cluster.pools.map((pool) => (
                <tr key={pool.address} className="border-t border-line align-top">
                  <th scope="row" className="py-2 text-left font-mono text-[12.5px] font-normal">
                    {pool.address}
                    {pool.reason ? (
                      <span className="block font-sans text-caption text-ink-3">{pool.reason}</span>
                    ) : null}
                  </th>
                  <td className="py-2 font-mono text-[12.5px]">{pool.machine ?? "not known"}</td>
                  <td className={NUMBER}>{nodes(pool)}</td>
                  <td className="py-2 pl-4">
                    <Share value={pool.cpu_share} name={`${pool.address} CPU asked for`} />
                  </td>
                  <td className="py-2 pl-4">
                    <Share value={pool.memory_share} name={`${pool.address} memory asked for`} />
                  </td>
                  <td className={NUMBER}>{pool.nodes === 0 ? "$0" : money(pool.monthly)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <table className="mt-4 w-full text-control">
            <caption className="sr-only">Workloads of {cluster.address}</caption>
            <thead>
              <tr className="text-left text-caption text-ink-3">
                <th scope="col" className={HEAD}>
                  Workload
                </th>
                <th scope="col" className={`${HEAD} text-right`}>
                  Pods
                </th>
                <th scope="col" className={`${HEAD} text-right`}>
                  Cores asked for
                </th>
                <th scope="col" className={`${HEAD} text-right`}>
                  GiB asked for
                </th>
                <th scope="col" className={`${HEAD} text-right`}>
                  Its share a month
                </th>
              </tr>
            </thead>
            <tbody>
              {cluster.workloads.slice(0, TOP).map((workload) => {
                const { name, kind } = workloadName(workload.address);
                return (
                  <tr key={workload.address} className="border-t border-line align-top">
                    <th scope="row" className="py-2 text-left font-normal" title={workload.address}>
                      <span className="font-mono text-[12.5px] text-ink">{name}</span>{" "}
                      <span className="text-caption text-ink-3">{kind}</span>
                      {workload.note ? (
                        <span className="block text-caption text-ink-3">{workload.note}</span>
                      ) : null}
                    </th>
                    <td className={NUMBER}>{figure.format(workload.pods)}</td>
                    <td className={NUMBER}>{figure.format(workload.cpu)}</td>
                    <td className={NUMBER}>{figure.format(workload.memory_gib)}</td>
                    <td className={NUMBER}>{money(workload.monthly)}</td>
                  </tr>
                );
              })}
              {cluster.unused_monthly !== null ? (
                <tr className="border-t border-line text-ink-3">
                  <th scope="row" colSpan={4} className="py-2 text-left font-normal">
                    Room that no workload asks for
                  </th>
                  <td className={NUMBER}>{money(cluster.unused_monthly)}</td>
                </tr>
              ) : null}
            </tbody>
          </table>
          {cluster.workloads.length > TOP ? (
            <p className="mt-1 text-caption text-ink-3">
              And {cluster.workloads.length - TOP} more workloads.
            </p>
          ) : null}
          {cluster.waiting.length > 0 ? (
            <ul role="status" className="mt-2 space-y-1 text-caption text-ink">
              {cluster.waiting.map((w) => (
                <li key={`${w.address}:${w.reason}`}>
                  {workloadName(w.address).name}: {w.pods}{" "}
                  {w.pods === 1 ? "pod waits" : "pods wait"} for a node. {w.reason}
                </li>
              ))}
            </ul>
          ) : null}
          {cluster.notes.map((note) => (
            <p key={note} className="mt-2 text-caption text-ink-3">
              {note}
            </p>
          ))}
        </section>
      ))}
    </div>
  );
}

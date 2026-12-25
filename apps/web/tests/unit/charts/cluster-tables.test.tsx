import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ClusterTables, serviceName, workloadName } from "@/components/charts/ClusterTables";
import type { ClusterFit } from "@/lib/api/types";

const cluster: ClusterFit = {
  address: "aws_eks_cluster.shop",
  service: "eks",
  cloud: "aws",
  pools: [
    {
      address: "aws_eks_node_group.general",
      machine: "m7i.large",
      nodes: 3.5,
      fewest: 3,
      most: 5,
      limit: 10,
      cpu_share: 0.81,
      memory_share: 0.46,
      monthly: 245.93,
      reason: null,
    },
    {
      address: "aws_eks_node_group.gpu",
      machine: null,
      nodes: null,
      fewest: null,
      most: null,
      limit: null,
      cpu_share: null,
      memory_share: null,
      monthly: null,
      reason: "instance type is not set",
    },
  ],
  workloads: [
    {
      address: "kubernetes.kubernetes_deployment.shop/checkout",
      pods: 2,
      cpu: 2,
      memory_gib: 1,
      monthly: 56.94,
      note: null,
    },
  ],
  unused_monthly: 99.29,
  waiting: [
    {
      address: "kubernetes.kubernetes_deployment.shop/web",
      pods: 1,
      reason: "the node pools are at their maximum size",
    },
  ],
  notes: ["each node also runs kube-proxy (100m) (assumed)"],
};

describe("the nodes and pods of a cluster", () => {
  it("shows the nodes, how full they are and what each workload costs", () => {
    render(<ClusterTables clusters={[cluster]} />);
    const pools = screen.getByRole("table", { name: "Node pools of aws_eks_cluster.shop" });
    expect(within(pools).getByText("3.5 (3 to 5)")).toBeInTheDocument();
    expect(within(pools).getByText("81%")).toBeInTheDocument();
    const workloads = screen.getByRole("table", { name: "Workloads of aws_eks_cluster.shop" });
    expect(within(workloads).getByText("shop/checkout")).toBeInTheDocument();
    expect(within(workloads).getByText("$57")).toBeInTheDocument();
    expect(within(workloads).getByText("Room that no workload asks for")).toBeInTheDocument();
  });

  it("says which service runs the cluster", () => {
    render(<ClusterTables clusters={[cluster]} />);
    expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent("Amazon EKS");
    expect(serviceName({ service: "aks", cloud: "azure" })).toBe("Azure AKS");
    expect(serviceName({ service: "gke", cloud: "gcp" })).toBe("Google GKE");
    expect(serviceName({ service: "self-managed", cloud: "gcp" })).toBe(
      "Self-managed, on Google Cloud",
    );
    expect(serviceName({ service: "self-managed", cloud: "own" })).toBe(
      "Self-managed, own hardware",
    );
  });

  it("never shows a cost that is not known as nothing", () => {
    render(<ClusterTables clusters={[cluster]} />);
    const row = screen.getByRole("row", { name: /aws_eks_node_group\.gpu/ });
    expect(within(row).getByText("unknown")).toBeInTheDocument();
    expect(within(row).getByText("instance type is not set")).toBeInTheDocument();
  });

  it("names pods that wait for a node", () => {
    render(<ClusterTables clusters={[cluster]} />);
    expect(screen.getByRole("status")).toHaveTextContent("shop/web: 1 pod waits for a node.");
  });

  it("reads a workload's name and kind from its address", () => {
    expect(workloadName("kubernetes.overlays/eks:kubernetes_stateful_set.shop/db")).toEqual({
      name: "shop/db",
      kind: "stateful set",
    });
    expect(workloadName("aws_instance.a")).toEqual({ name: "aws_instance.a", kind: "" });
  });
});

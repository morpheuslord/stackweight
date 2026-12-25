import type { ScanFiles, ScanSummary } from "../api/types";

/** The editable-text limit the server reports (1 MiB). */
export const MOCK_EDITABLE_LIMIT = 1_048_576;

const MAIN_TF = `terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

provider "aws" {
  region = var.region
}

resource "aws_instance" "api" {
  count         = var.api_count
  ami           = "ami-0f5ee92e2d63afc18"
  instance_type = var.api_size
  subnet_id     = aws_subnet.app.id
}

resource "aws_db_instance" "main" {
  engine            = "postgres"
  instance_class    = "db.t3.medium"
  allocated_storage = 100
  multi_az          = true
}

resource "aws_elasticache_cluster" "sessions" {
  cluster_id      = "sessions"
  engine          = "redis"
  node_type       = "cache.t3.small"
  num_cache_nodes = 1
}
`;

const VARIABLES_TF = `variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "api_count" {
  type    = number
  default = 2
}

variable "api_size" {
  type = string
}
`;

const NETWORK_TF = `resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/16"
}

resource "aws_subnet" "app" {
  vpc_id     = aws_vpc.main.id
  cidr_block = "10.0.1.0/24"
}
`;

const PROD_TFVARS = `api_size  = "t3.large"
api_count = 3
`;

const SITE_YML = `- name: Web tier
  hosts: web
  become: true
  roles:
    - nginx
    - app
`;

const HOSTS = `[web]
web-1 ansible_host=10.0.1.11
web-2 ansible_host=10.0.1.12
`;

const ALL_YML = `app_port: 8080
workers: 4
`;

/** Each mock upload's kept files; a scan missing here has no kept files. */
const store = new Map<string, Map<string, string>>([
  [
    "scan_12",
    new Map([
      ["envs/prod.tfvars", PROD_TFVARS],
      ["group_vars/all.yml", ALL_YML],
      ["inventory/hosts", HOSTS],
      ["main.tf", MAIN_TF],
      ["network.tf", NETWORK_TF],
      ["site.yml", SITE_YML],
      ["variables.tf", VARIABLES_TF],
    ]),
  ],
  ["scan_15", new Map([["main.tf", MAIN_TF]])],
]);

/** Large files kept as they are: listed, never shown as text. */
const large = new Map<string, { path: string; size: number }[]>([
  ["scan_12", [{ path: "modules/vendor/catalog.tf.json", size: 2_400_000 }]],
]);

export function mockFiles(scanId: string, source: ScanSummary["source"]): ScanFiles {
  const files = store.get(scanId);
  if (source === "agent" || !files) {
    return {
      available: false,
      reason: source === "agent" ? "agent" : "not_kept",
      keeps_uploads: false,
      editable_limit: MOCK_EDITABLE_LIMIT,
      files: [],
    };
  }
  const listed = [
    ...[...files].map(([path, text]) => ({
      path,
      size: new TextEncoder().encode(text).length,
      editable: true,
    })),
    ...(large.get(scanId) ?? []).map((f) => ({ ...f, editable: false })),
  ].sort((a, b) => a.path.localeCompare(b.path));
  return {
    available: true,
    reason: null,
    keeps_uploads: false,
    editable_limit: MOCK_EDITABLE_LIMIT,
    files: listed,
  };
}

export function mockFileText(scanId: string, path: string): string | undefined {
  return store.get(scanId)?.get(path);
}

/** Stores a revision's files: the parent's with the changes applied. */
export function storeMockRevision(
  parentId: string,
  scanId: string,
  changes: { path: string; content: string }[],
  deleted: string[],
): void {
  const files = new Map(store.get(parentId) ?? []);
  for (const path of deleted) files.delete(path);
  for (const c of changes) files.set(c.path, c.content);
  store.set(scanId, files);
  const kept = (large.get(parentId) ?? []).filter((f) => !deleted.includes(f.path));
  if (kept.length) large.set(scanId, kept);
}

export function hasMockFile(scanId: string, path: string): boolean {
  return Boolean(store.get(scanId)?.has(path) || large.get(scanId)?.some((f) => f.path === path));
}

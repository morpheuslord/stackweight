/** What the page asks for each way to sign in to a cloud. The server checks all of it again. */
import type { Cloud, NewSignIn } from "@/lib/api/security-source";

export const CLOUDS: { id: Cloud; name: string }[] = [
  { id: "aws", name: "AWS" },
  { id: "azure", name: "Azure" },
  { id: "gcp", name: "Google Cloud" },
];

export type Entry = Record<string, string>;

export interface Box {
  name: string;
  label: string;
  hint?: string;
  example?: string;
  /** What it has to look like, and what to say when it does not. */
  looks?: [RegExp, string];
  secret?: true;
  long?: true;
}

export interface Way {
  id: NewSignIn["details"]["kind"];
  cloud: Cloud;
  /** What the server calls it once it is kept. */
  kinds: string[];
  oidc: boolean;
  label: string;
  short: string;
  detail: string;
  /** Where the commands are run. */
  shell?: string;
  boxes: Box[];
}

const UUID: [RegExp, string] = [
  /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i,
  "This is an ID of 36 letters, digits and dashes.",
];
const OIDC = {
  oidc: true,
  label: "OpenID Connect, recommended",
  short: "OpenID Connect",
  detail: "No key is stored. The cloud trusts this server for this project.",
};
const KEY = { oidc: false, short: "stored key" };

const AZURE: Box[] = [
  { name: "tenant_id", label: "Tenant ID", looks: UUID },
  { name: "client_id", label: "Client ID", hint: "The app's ID.", looks: UUID },
  { name: "subscription_id", label: "Subscription ID", looks: UUID },
];

export const KINDS: Way[] = [
  {
    ...OIDC,
    id: "aws_role",
    cloud: "aws",
    kinds: ["aws_role"],
    shell: "AWS CloudShell",
    boxes: [
      {
        name: "role_arn",
        label: "Role",
        example: "arn:aws:iam::123456789012:role/stackweight",
        looks: [/^arn:aws[a-z-]*:iam::\d{12}:role\/\S+$/, "A role starts with arn:aws:iam::."],
        long: true,
      },
    ],
  },
  {
    ...KEY,
    id: "aws_key",
    cloud: "aws",
    kinds: ["aws_key"],
    label: "Access key",
    detail: "Of a user with the policies SecurityAudit and ViewOnlyAccess.",
    boxes: [
      {
        name: "access_key_id",
        label: "Access key ID",
        looks: [/^AKIA[A-Z0-9]{12,}$/, "A user's access key ID starts with AKIA."],
      },
      { name: "secret", label: "Secret access key", secret: true },
    ],
  },
  {
    ...OIDC,
    id: "azure_app",
    cloud: "azure",
    kinds: ["azure_app"],
    shell: "Azure Cloud Shell, with Bash",
    boxes: AZURE,
  },
  {
    ...KEY,
    id: "azure_secret",
    cloud: "azure",
    kinds: ["azure_secret"],
    label: "Client secret",
    detail: "Of an app with the role Reader on the subscription.",
    boxes: [
      ...AZURE,
      {
        name: "secret",
        label: "Client secret",
        hint: "Its value, and not its ID.",
        secret: true,
      },
    ],
  },
  {
    ...OIDC,
    id: "google_identity",
    cloud: "gcp",
    kinds: ["google_identity"],
    shell: "Google Cloud Shell",
    boxes: [
      {
        name: "project_id",
        label: "Project ID",
        example: "my-project",
        looks: [/^[a-z][a-z0-9-]{4,61}[a-z0-9]$/, "This is the project's ID, not its name."],
      },
      {
        name: "service_account",
        label: "Service account",
        looks: [/^\S+@\S+\.gserviceaccount\.com$/, "It ends in gserviceaccount.com."],
      },
      {
        name: "provider",
        label: "Provider",
        looks: [
          /^projects\/\d+\/locations\/global\/workloadIdentityPools\/[^/\s]+\/providers\/[^/\s]+$/,
          "It starts with projects/ and the project's number.",
        ],
        long: true,
      },
    ],
  },
  {
    ...KEY,
    id: "google_key_file",
    cloud: "gcp",
    kinds: ["google_key", "google_key_file"],
    label: "Key file",
    detail: "Of a service account with the roles Viewer and Security Reviewer.",
    boxes: [
      {
        name: "secret",
        label: "The whole JSON file",
        looks: [/^\s*\{[\s\S]*"private_key"[\s\S]*\}\s*$/, "Paste all of the JSON file."],
        secret: true,
        long: true,
      },
    ],
  },
];

/** What is wrong with each box. A key may be missing when the one from before stays. */
export function wrongIn(way: Way, entry: Entry, keyStays: boolean): Record<string, string> {
  const wrong: Record<string, string> = {};
  for (const { name, label, looks, secret } of way.boxes) {
    const value = (entry[name] ?? "").trim();
    if (!value) {
      // A key file says itself whose it is, so without it there is nothing to save.
      if (!secret || !keyStays || way.id === "google_key_file")
        wrong[name] = `${label} is missing.`;
    } else if (looks && !looks[0].test(value)) wrong[name] = looks[1];
  }
  return wrong;
}

/** What is sent for this way: its own boxes and nothing left over from another. */
export function detailsOf(way: Way, entry: Entry): NewSignIn {
  const details: Entry = { kind: way.id };
  for (const { name, secret, looks } of way.boxes) {
    if (secret) continue;
    const value = (entry[name] ?? "").trim();
    details[name] = looks === UUID ? value.toLowerCase() : value;
  }
  const secret = entry.secret?.trim();
  return { details: details as unknown as NewSignIn["details"], ...(secret ? { secret } : {}) };
}

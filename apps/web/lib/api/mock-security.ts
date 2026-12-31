/** The security map in memory for mock mode: a cloud in which people changed things by hand. */
import { mockProjects } from "../mocks/projects";
import found from "../mocks/security.json";
import { delay, problem } from "./mock-account";
import type { CloudScan, CloudSignIn, SecurityMap, SecuritySource } from "./security-source";

/** How long a scan takes here. */
const TAKES = 6_000;

const PAST: CloudScan = {
  id: "cls_1",
  status: "done",
  environment: "",
  scheduled: true,
  clouds: ["aws"],
  regions: ["ap-south-1"],
  depth: "map",
  attempt: 1,
  step: "Done",
  done: 100,
  error: null,
  created_at: "2026-12-19T06:00:00Z",
  started_at: "2026-12-19T06:00:08Z",
  finished_at: "2026-12-19T06:04:31Z",
};

const scans = new Map<string, CloudScan[]>([["prj_7f3a", [PAST]]]);

function settingsOf(projectId: string) {
  const project = mockProjects.find((p) => p.id === projectId);
  return (
    project?.settings.cloud_security ?? {
      enabled: false,
      depth: "map",
      schedule: "off",
      regions: [],
    }
  );
}

/** The sign-ins of each project and environment. The keys are thrown away. */
const signIns = new Map<string, CloudSignIn[]>();
const kept = (projectId: string, environment: string) =>
  signIns.get(`${projectId} ${environment}`) ?? [];

/** The scans of a project, with the running one moved on by the clock. */
function current(projectId: string): CloudScan[] {
  const all = scans.get(projectId) ?? [];
  const newest = all[0];
  if (newest?.status === "waiting" || newest?.status === "running") {
    const since = Date.now() - Date.parse(newest.created_at);
    newest.status = since > TAKES ? "done" : "running";
    newest.step = "Reading the account";
    newest.started_at ??= newest.created_at;
    if (newest.status === "done") newest.finished_at = new Date().toISOString();
  }
  return all;
}

/** The map without the problems that somebody leaves as they are, as the server makes it. */
function withAccepted(map: SecurityMap): SecurityMap {
  const said = settingsOf("prj_7f3a").accepted ?? [];
  const accepted = map.problems.flatMap((problem) => {
    const one = said.find((a) => a.key === problem.key && a.title === problem.title);
    return one
      ? [{ problem, reason: one.reason, until: one.until ?? null, with_code: one.with_code }]
      : [];
  });
  const problems = map.problems.filter((p) => !accepted.some((a) => a.problem === p));
  const counted: Record<string, number> = {};
  for (const p of problems) counted[p.action] = (counted[p.action] ?? 0) + 1;
  return { ...map, problems, accepted, counts: { ...map.counts, problems: counted } };
}

export const mockSecurity: SecuritySource = {
  state: (projectId) => {
    const all = current(projectId);
    const good = all.find((s) => s.status === "done");
    return delay({
      settings: settingsOf(projectId),
      scanner_connected: scans.has(projectId),
      scanner_seen_at: scans.has(projectId) ? new Date().toISOString() : null,
      scan: all[0] ?? null,
      reading: good
        ? { read_at: good.finished_at ?? good.created_at, scan_id: good.id, environment: "" }
        : null,
      environment: "",
      signed_in: kept(projectId, "").map((s) => s.cloud),
    });
  },
  scans: (projectId) => delay(current(projectId)),
  start: (projectId) => {
    const all = current(projectId);
    if (all[0]?.status === "running")
      throw problem(409, "Conflict", "This cloud is being read already.", "scan_active");
    const scan: CloudScan = {
      ...PAST,
      id: `cls_${String(all.length + 1)}`,
      status: "waiting",
      scheduled: false,
      step: "Waiting for the scanner",
      done: null,
      created_at: new Date().toISOString(),
      started_at: null,
      finished_at: null,
    };
    scans.set(projectId, [scan, ...all]);
    return delay(scan);
  },
  cancel: (projectId, id) => {
    const scan = current(projectId).find((s) => s.id === id);
    if (!scan) throw problem(404, "Not Found", "The scan was not found.");
    scan.status = "cancelled";
    scan.finished_at = new Date().toISOString();
    return delay(scan);
  },
  map: () => delay(withAccepted(found as unknown as SecurityMap)),
  forget: (projectId) => {
    scans.set(projectId, []);
    return delay(undefined);
  },
  signIns: (projectId, environment) => {
    const subject = `project:${projectId}${environment ? `:${environment}` : ""}`;
    const issuer = "https://prices.atlas.example/api/v1/cloud-identity";
    const commands = {
      aws: `aws iam create-open-id-connect-provider --url ${issuer}\n# trusts ${subject}`,
      azure: `az ad app create --display-name stackweight\n# trusts ${subject}`,
      gcp: `gcloud iam workload-identity-pools create stackweight\n# trusts ${subject}`,
    };
    const sign_ins = [...kept(projectId, environment)];
    return delay({ environment, sign_ins, issuer, subject, oidc_problem: null, commands });
  },
  saveSignIn: (projectId, environment, { details }) => {
    const mail = "scanner@my-project.iam.gserviceaccount.com";
    const saved = {
      cloud: details.kind.startsWith("aws")
        ? "aws"
        : details.kind.startsWith("azure")
          ? "azure"
          : "gcp",
      details:
        details.kind === "google_key_file"
          ? { kind: "google_key", project_id: "my-project", service_account: mail, key_id: "ab12" }
          : details,
      updated_at: new Date().toISOString(),
      last_used_at: null,
    } as CloudSignIn;
    const others = kept(projectId, environment).filter((s) => s.cloud !== saved.cloud);
    signIns.set(`${projectId} ${environment}`, [...others, saved]);
    return delay(saved);
  },
  forgetSignIn: (projectId, environment, cloud) => {
    const others = kept(projectId, environment).filter((s) => s.cloud !== cloud);
    signIns.set(`${projectId} ${environment}`, others);
    return delay(undefined);
  },
};

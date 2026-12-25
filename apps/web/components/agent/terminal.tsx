import type { ReactNode } from "react";

const C = ({ children }: { children: ReactNode }) => <div className="cmd">{children}</div>;
const L = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
const W = ({ children }: { children: ReactNode }) => <span className="warn">{children}</span>;
const Up = ({ children }: { children: ReactNode }) => <span className="up">{children}</span>;
const Down = ({ children }: { children: ReactNode }) => <span className="down">{children}</span>;

export interface Lesson {
  id: string;
  title: string;
  say: string;
  /** What to type, for the copy button. */
  commands: string;
  body: (origin: string, project: string) => ReactNode;
}

/** The agent's daily use, one short session each. The figures are the sample project's. */
export const LESSONS: Lesson[] = [
  {
    id: "scan",
    title: "1. Scan",
    say: "One command reads the base and every stage together, whatever cloud they're on.",
    commands: "stackweight login ORIGIN\nstackweight clone PROJECT\nstackweight scan",
    body: (origin, project) => (
      <>
        <C>stackweight login {origin}</C>
        <L>Signed in.</L>
        <C>stackweight clone {project}</C>
        <L>This folder is {project} now, on main at #20.</L>
        <C>stackweight scan</C>
        <L>{project}, 4 deployments read together</L>
        <L>{"  base      Terraform        AWS            ./infra           34   no change"}</L>
        <L>{"  photos    Bicep            Azure          ./azure/photos     9   no change"}</L>
        <L>{"  reports   CloudFormation   AWS            ./aws/reports      3   no change"}</L>
        <L>
          <b>{"  feed      Kubernetes       GKE            ./k8s/feed         6   new"}</b>
        </L>
        <L />
        <L>{"  Linked    feed reads events and writes to db primary, both in base"}</L>
        <L>{"  Clouds    base to feed crosses from AWS to Google Cloud, +3 ms, $1 a month"}</L>
        <L>
          {"  Overlap   "}
          <W>media is declared by base and reports.</W> Counted once, in base.
        </L>
        <L />
        <L>
          Nothing is saved yet. <W>1 thing to fill in:</W> how busy feed is. Next:{" "}
          <b>stackweight define</b>
        </L>
      </>
    ),
  },
  {
    id: "define",
    title: "2. Define",
    say: "It asks only what the scan couldn't tell. Enter keeps the answer in brackets.",
    commands: "stackweight define",
    body: () => (
      <>
        <C>stackweight define</C>
        <L>How does work reach feed?</L>
        <L>
          <b>{"  From events, when a photo is shared"}</b>
        </L>
        <L>How many times does feed run for each photo? [1]</L>
        <L>
          <b>{"  25"}</b>
        </L>
        <L />
        <L>Share a photo now goes on like this, for 1,000 users:</L>
        <L>{"  api          base       4 /s     71%"}</L>
        <L>{"  resizer      photos    12 /s     48%"}</L>
        <L>{"  feed         feed     100 /s     62%"}</L>
        <L>{"  db primary   base       4 /s     53%"}</L>
        <L />
        <L>
          Nothing is over its limit. Next: <b>stackweight push</b>
        </L>
      </>
    ),
  },
  {
    id: "push",
    title: "3. Push",
    say: "It checks all of them, then saves them as one. You choose where they go.",
    commands: 'stackweight push -m "Add the feed service"',
    body: () => (
      <>
        <C>stackweight push -m &quot;Add the feed service&quot;</C>
        <L>{"  ok   4 deployments, 52 resources, nothing counted twice"}</L>
        <L>{"  ok   prices found for AWS, Azure and Google Cloud"}</L>
        <L>{"  ok   load reaches every deployment"}</L>
        <L>
          {"  "}
          <W>?</W>
          {"    mail has no price, so the total leaves it out"}
        </L>
        <L />
        <L>
          {"  Price   $1,148 to $1,203    "}
          <Up>+$55</Up>
        </L>
        <L>{"  Holds   1,410 users, same as before"}</L>
        <L />
        <L>Save all 4 as</L>
        <L>
          <b>{"  1  the next commit on main, after #20"}</b>
        </L>
        <L>{"  2  a new scan, with a history of its own"}</L>
        <L>
          [1] <b>1</b>
        </L>
        <L>Sent as #21 on main.</L>
        <div className="dim">
          Say --yes for the next commit or --new for a new history, and it doesn&apos;t ask.
        </div>
      </>
    ),
  },
  {
    id: "fail",
    title: "If one fails",
    say: "All or nothing, so the history never holds half a system.",
    commands: "stackweight push --keep photos",
    body: () => (
      <>
        <C>stackweight push -m &quot;Bigger resizer&quot;</C>
        <L>{"  ok   base, reports, feed"}</L>
        <L>
          {"  "}
          <Up>no</Up>
          {"   photos   azure/photos/main.bicep, line 41: this block is never closed"}
        </L>
        <L />
        <L>Nothing was saved, because one of the 4 couldn&apos;t be read.</L>
        <L>Fix it and push again, or keep the last good version of photos:</L>
        <L>
          <b>{"  stackweight push --keep photos"}</b>
        </L>
        <C>stackweight push --keep photos</C>
        <L>Sent as #22 on main. photos is still from #21, and says so everywhere.</L>
      </>
    ),
  },
  {
    id: "branch",
    title: "Branch",
    say: "Adding a deployment is fine on main. Changing the framework of one needs a branch.",
    commands: 'stackweight switch -c cdk\nstackweight push -m "Move base to CDK"',
    body: () => (
      <>
        <C>stackweight scan</C>
        <L>
          <W>base was Terraform and is CDK now.</W> Nothing was saved.
        </L>
        <L>
          {"Put it on a branch:   "}
          <b>stackweight switch -c cdk</b>
        </L>
        <C>stackweight switch -c cdk</C>
        <L>On branch cdk, from #21. The other 3 deployments come along unchanged.</L>
        <C>stackweight push -m &quot;Move base to CDK&quot;</C>
        <L>
          {"  Price   $1,203 to $1,238    "}
          <Up>+$35</Up>
        </L>
        <L>Sent as #22 on cdk.</L>
        <C>stackweight switch main</C>
        <C>stackweight merge cdk</C>
        <L>main takes base from cdk. Its Terraform history stays.</L>
      </>
    ),
  },
  {
    id: "compare",
    title: "Compare",
    say: "Any two branches, scans or tags.",
    commands: "stackweight diff main cdk",
    body: () => (
      <>
        <C>stackweight diff main cdk</C>
        <L>base: Terraform to CDK. photos, reports, feed: same</L>
        <L />
        <L>
          {"  + nat-b, nat-b ip      "}
          <Up>+$41</Up>
          {"  one gateway per zone is CDK's default"}
        </L>
        <L>
          {"  ~ logs                  "}
          <Up>+$9</Up>
          {"  retention 14 to 731 days"}
        </L>
        <L>
          {"  ↳ cross-zone traffic    "}
          <Down>−$9</Down>
          {"  because nat-b is back"}
        </L>
        <L>
          {"  ↳ nat-a                 "}
          <Down>−$6</Down>
          {"  because nat-b is back"}
        </L>
        <L />
        <L>
          {"  Price   $1,203 to $1,238    "}
          <Up>+$35</Up>
        </L>
        <L>{"  Holds   1,410 users in both"}</L>
      </>
    ),
  },
];

/** Every other command, for people who know git. */
export const LIKE_GIT: [string, string][] = [
  ["status", "what the last scan found and what isn't pushed yet"],
  ["log", "every scan, with its price and load"],
  ["show, diff", "one scan, or the difference between two"],
  ["branch, switch", "try things apart"],
  ["merge", "join two branches"],
  ["pull", "get what your team pushed"],
  ["blame", "who last changed a part, and what it cost"],
  ["restore", "go back to an earlier scan"],
  ["tag", "name a scan, or mark the one that is running: tag live"],
  ["init", "start a project from this folder"],
];

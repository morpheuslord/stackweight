import type { ReactNode } from "react";

export interface Lesson {
  id: string;
  title: string;
  say: string;
  /** What to type, for the copy button. */
  commands: string;
  /** What the terminal shows, word for word as in the agent guide, whose commands a test runs. */
  session: string;
}

/** The agent's daily use, one short session each, from the photo shop of the guide. */
export const LESSONS: Lesson[] = [
  {
    id: "connect",
    title: "Connect",
    say: "Once for each machine and folder. The server has the prices then, and your team's scans.",
    commands: "stackweight login ORIGIN\nstackweight clone PROJECT",
    session: `$ stackweight login https://sw.example.com
The page https://sw.example.com/activate is open.
Type this code there:   BRWT-X27B
Signed in as ana.
$ stackweight clone shop
This folder is shop now, on main at #11.
Next: stackweight scan`,
  },
  {
    id: "scan",
    title: "1. Scan",
    say: "One command reads the base and every stage together, whatever cloud they're on.",
    commands: "stackweight scan",
    session: `$ stackweight scan
shop, 4 deployments read together
  base      Terraform    AWS                ./infra        7   no change
  archive   Terraform    Azure              ./archive      2   no change
  photos    Terraform    AWS                ./photos       2   no change
  feed      Kubernetes   no cluster named   ./k8s/feed     1   new

  Linked   feed uses events, in base
  Linked   photos uses events, in base
  Clouds   archive to photos crosses from Azure to AWS, +4 ms, not priced
  Clouds   photos to archive crosses from AWS to Azure, +4 ms, $249 a month

Nothing is saved yet. 3 things to fill in: what feed runs on, how busy feed is and what feed uses.   Next: stackweight define`,
  },
  {
    id: "define",
    title: "2. Define",
    say: "It asks only what the scan couldn't tell. Enter keeps the answer in brackets.",
    commands: "stackweight define",
    session: `$ stackweight define
What does feed run on?
  1  Amazon EKS
  2  Azure AKS
  3  Google GKE
  4  A cluster of our own
[1] 3
Which region is feed in? [us-central1]

What kind of machine are its nodes? [e2-standard-4]

How does work reach feed?
  From events, when api is used
How many times does feed run for each request to api? [0.1]

What does feed use? One or more:
  1  shop-primary
  2  media
  3  photos
[nothing] 1

A request to api now goes on like this, for 200,000 users:
  api            base       139 /s       -
  shop-primary   base       139 /s       -
  media          base      27.8 /s      1%
  events         base      13.9 /s       -
  feed           feed      13.9 /s     35%
  resize         photos    13.9 /s      0%
  photos         archive   13.9 /s       -

The times and sizes of run_feed are starting figures. Set your own, in .stackweight/load.

Nothing is over its limit.   Next: stackweight push`,
  },
  {
    id: "push",
    title: "3. Push",
    say: "It checks all of them, then saves them as one. You choose where they go.",
    commands: 'stackweight push -m "What changed"',
    session: `$ stackweight push -m "A third API server"
  ok   3 deployments, 10 resources, nothing counted twice
  ok   prices found for AWS and Azure
  ok   load reaches every deployment
  ?    api-1, api-2, api-3 and 3 more have a part with no price, which the total leaves out

  Price   $1,373 to $1,449    +$76
  Holds   576,000 to 864,000 users

Save all 3 as
  1  the next commit on main, after #1
  2  a new scan, with a history of its own
[1] 1
Saved as #2 on main.
Skip the question with --commit or --new-scan.`,
  },
  {
    id: "fail",
    title: "If one fails",
    say: "All or nothing, so the history never holds half a system.",
    commands: "stackweight push --keep photos",
    session: `$ stackweight push -m "Room for the sale"
  ok   base, archive
  no   photos   photos/main.tf, line 25: unexpected input

Nothing was saved, because one of the 3 couldn't be read.
Fix it and push again, or keep the last good version of photos:
  stackweight push --keep photos
$ stackweight push --keep photos -m "Room for the sale"
  ?    api-1, api-2, api-3 and 4 more have a part with no price, which the total leaves out
  Price   $1,449 to $1,525    +$76
  Holds   864,000 to 1,152,000 users
Saved as #3 on main. photos is still from #2, and says so everywhere.`,
  },
  {
    id: "branch",
    title: "Branch",
    say: "A new deployment is fine on main. Changing the framework of one needs a branch.",
    commands: 'stackweight branch bicep\nstackweight push -m "Move the archive to Bicep"',
    session: `$ stackweight scan
archive was Terraform and is Bicep now. Nothing was saved.
Put it on a branch:   stackweight branch bicep
$ stackweight branch bicep
On branch bicep, from scan #4. The other 3 deployments come along unchanged.
$ stackweight push -m "Point the load at the new archive"
  ?    api-1, api-2, api-3 and 5 more have a part with no price, which the total leaves out
  Price   $1,350 to $1,724    +$374
Saved as #6 on bicep.
$ stackweight switch main
On branch main, at #4. Your code is left as it is.
$ stackweight merge bicep
main takes archive and the load from bicep. Its Terraform history stays.`,
  },
  {
    id: "compare",
    title: "Compare",
    say: "Any two branches, scans or load versions. Alone, it compares your files with the last scan.",
    commands: "stackweight diff",
    session: `$ stackweight diff
base: changed. archive, photos: same

  + api-3           +$117   m6i.large server in ap-south-1
  ↳ 2 api servers    −$42   because api-3 is new. Internet egress: 1,133 to 755 GB a month

  Price   $1,373 to $1,449    +$76
  Holds   576,000 to 864,000 users
$ stackweight diff main bicep
archive: Terraform to Bicep. base, photos, feed: same

  - archive   +$0   Resource group in centralindia

  Price   $1,724 in both
  Holds   576,000 users in both
$ stackweight diff load@3 load@4
  ~ api_requests_per_user   20 to 15
  Price   $1,724 to $1,547    −$177
  Holds   576,000 to 768,000 users`,
  },
];

/** Money that rose or fell, what follows from something else, and the marks of a check. */
const MARKS = /([+−]\$[\d,.]+|↳|^ {2}(?:\?|no) )/u;

function part(text: string, key: number): ReactNode {
  // The font has no such arrow, and the one it falls back to is wider than a column.
  if (text === "↳")
    return (
      <span key={key} className="cell">
        ↳
      </span>
    );
  if (text === "+$0") return text;
  if (text.startsWith("+$") || text === "  no ")
    return (
      <span key={key} className="up">
        {text}
      </span>
    );
  if (text.startsWith("−$"))
    return (
      <span key={key} className="down">
        {text}
      </span>
    );
  if (text === "  ? ")
    return (
      <span key={key} className="warn">
        {text}
      </span>
    );
  return text;
}

/** A terminal session, line by line, in fixed columns. */
export function Session({ text }: { text: string }) {
  return text.split("\n").map((line, i) =>
    line.startsWith("$ ") ? (
      <div key={i} className="cmd">
        {line.slice(2)}
      </div>
    ) : (
      <div key={i}>{line.split(MARKS).map(part)}</div>
    ),
  );
}

/** Every other command, for people who know git. */
export const LIKE_GIT: [string, string][] = [
  ["status", "what changed in the files and what isn't pushed yet"],
  ["log", "every scan, with its price and the users it holds"],
  ["show, diff", "one scan, or two scans, branches or load versions"],
  ["branch, merge", "try things apart, then join them"],
  ["switch", "move to another branch"],
  ["pull", "get what your team pushed"],
  ["blame", "who last changed a part, and what it costs"],
  ["undo", "go back to an earlier scan"],
  ["live", "mark which scan is running for real"],
  ["init", "start a project from this folder"],
];

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { NewKeyNotice } from "@/components/agent/NewKeyNotice";
import { LESSONS, LIKE_GIT, Session } from "@/components/agent/terminal";

const docs = join(process.cwd(), "../../docs");
const guide = readFileSync(join(docs, "getting-started/agent.md"), "utf8");
const cli = readFileSync(join(docs, "reference/cli.md"), "utf8");

/** A session cut before each command it holds. */
const commands = (session: string) => session.split(/\n(?=\$ )/);

describe("the agent page", () => {
  it.each(LESSONS.map((l) => [l.title, l.session] as const))(
    "shows in '%s' what the guide shows, word for word",
    (_, session) => {
      for (const one of commands(session)) expect(guide).toContain(one);
    },
  );

  it("names only commands the program has", () => {
    const named = LIKE_GIT.flatMap(([names]) => names.split(", "));
    const used = LESSONS.flatMap((l) => l.commands.split("\n").map((c) => c.split(" ")[1] ?? ""));
    for (const name of [...named, ...used]) expect(cli).toContain(`stackweight ${name}`);
  });

  it("keeps the text of a session when it colours it", () => {
    const text = "  ↳ 2 api servers    −$42   because\n  + api-3   +$117\n  no   photos";
    const { container } = render(<Session text={text} />);
    expect([...container.children].map((line) => line.textContent)).toEqual(text.split("\n"));
    expect(screen.getByText("−$42")).toHaveClass("down");
    expect(screen.getByText("+$117")).toHaveClass("up");
    // An arrow from another font must not push the columns apart.
    expect(screen.getByText("↳")).toHaveClass("cell");
  });

  it("says where a new key goes, by the names the program reads", () => {
    const { container } = render(
      <NewKeyNotice
        created={{
          id: "k",
          name: "ci-runner",
          prefix: "swk_1",
          key: "swk_1_x",
          expires_at: "2027-03-25T00:00:00Z",
          scopes: ["scan.submit"],
          revoked_at: null,
          last_used_at: null,
          last_used_ip: null,
          created_by: "CJ",
        }}
      />,
    );
    const named = container.textContent.match(/STACKWEIGHT_\w+/g) ?? [];
    expect(named).toEqual(["STACKWEIGHT_AGENT_KEY", "STACKWEIGHT_AGENT_URL"]);
    for (const name of named) expect(guide).toContain(name);
    expect(container).toHaveTextContent(/stackweight login \S+ --key/);
  });
});

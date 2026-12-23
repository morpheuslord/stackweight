import { Fragment, type ReactNode } from "react";

/** `**bold**` inside a line becomes <strong>; everything else stays plain text. */
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
      <strong key={i} className="font-semibold text-ink">
        {part.slice(2, -2)}
      </strong>
    ) : (
      <Fragment key={i}>{part.replace(/`([^`]+)`/g, "$1")}</Fragment>
    ),
  );
}

/**
 * A model's answer as paragraphs and bullet lists. It is rendered as text, never as HTML, so
 * nothing in the answer can run or link anywhere.
 */
export function AnswerText({ text }: { text: string }) {
  const blocks = text
    .replace(/\r\n/g, "\n")
    .split(/\n\s*\n/)
    .map((b) => b.trim())
    .filter(Boolean);
  return (
    <div className="flex flex-col gap-2 text-control leading-relaxed text-ink-2">
      {blocks.map((block, i) => {
        const lines = block.split("\n").map((l) => l.trim());
        const bullets = lines.every((l) => /^([-*•]|\d+[.)])\s+/.test(l));
        if (bullets)
          return (
            <ul key={i} className="flex list-disc flex-col gap-1 pl-4">
              {lines.map((l, j) => (
                <li key={j}>{inline(l.replace(/^([-*•]|\d+[.)])\s+/, ""))}</li>
              ))}
            </ul>
          );
        return (
          <p key={i}>
            {lines.map((l, j) => (
              <Fragment key={j}>
                {j > 0 ? <br /> : null}
                {inline(l.replace(/^#+\s+/, ""))}
              </Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}

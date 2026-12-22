"use client";

import { Command as Cmdk } from "cmdk";
import { Search } from "lucide-react";
import { Dialog as D } from "radix-ui";
import { Kbd } from "@/components/ui/Kbd";
import { useCommands, type Command } from "@/lib/commands";
import { animateFrom } from "@/lib/motion";

/**
 * Ctrl+K: search resources and run actions from anywhere. Arrow keys move, Enter runs,
 * Esc closes and focus goes back where it was.
 */
export function CommandPalette() {
  const { open, setOpen, commands } = useCommands();
  const groups = new Map<string, Command[]>();
  for (const c of commands) groups.set(c.group, [...(groups.get(c.group) ?? []), c]);
  const counts = [...groups.entries()].map(([g, list]) => `${String(list.length)} ${g}`);
  return (
    <D.Root open={open} onOpenChange={setOpen}>
      <D.Portal>
        <D.Overlay className="scrim z-[60]" />
        <D.Content
          aria-describedby={undefined}
          className="fixed top-[12vh] left-1/2 z-[60] w-[min(680px,calc(100vw-32px))] -translate-x-1/2"
          ref={(el) => {
            if (el) animateFrom(el, { opacity: 0, y: -8, scale: 0.99, duration: 0.22 });
          }}
        >
          <D.Title className="sr-only">Search or run a command</D.Title>
          <Cmdk
            label="Search or run a command"
            loop
            className="floating overflow-hidden rounded-[14px]"
          >
            <div className="flex h-[50px] items-center gap-2.5 border-b border-line px-4">
              <Search aria-hidden size={17} strokeWidth={1.6} className="text-ink-2" />
              <Cmdk.Input
                autoFocus
                placeholder="Search resources, pages and actions"
                className="h-full min-w-0 flex-1 bg-transparent text-[15px] text-ink outline-none placeholder:text-ink-3"
              />
              <Kbd>Esc</Kbd>
            </div>
            <Cmdk.List className="max-h-[min(420px,60vh)] overflow-y-auto pb-1.5">
              <Cmdk.Empty className="px-4 py-6 text-control text-ink-3">
                Nothing matches. Try a resource name or a page.
              </Cmdk.Empty>
              {[...groups.entries()].map(([group, list]) => (
                <Cmdk.Group
                  key={group}
                  heading={group}
                  className="[&_[cmdk-group-heading]]:px-4 [&_[cmdk-group-heading]]:pt-2.5 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:font-mono [&_[cmdk-group-heading]]:text-micro [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:text-ink-3"
                >
                  {list.map((c) => (
                    <Cmdk.Item
                      key={c.id}
                      value={`${c.group} ${c.label} ${c.detail ?? ""} ${(c.keywords ?? []).join(" ")}`}
                      onSelect={() => {
                        setOpen(false);
                        c.run();
                      }}
                      className="mx-1.5 flex cursor-pointer items-center gap-2.5 rounded-[8px] px-2.5 py-2 text-[13.5px] text-ink data-[selected=true]:bg-surface-3"
                    >
                      {c.icon ? (
                        <span className="grid w-4 place-items-center">{c.icon}</span>
                      ) : null}
                      {c.tag ? <span className="tag">{c.tag}</span> : null}
                      <span className="font-medium">{c.label}</span>
                      {c.detail ? (
                        <span className="truncate font-mono text-[11.5px] text-ink-3">
                          {c.detail}
                        </span>
                      ) : null}
                      <span className="ml-auto flex items-center gap-1">
                        {c.aside}
                        {c.keys?.map((k) => (
                          <Kbd key={k}>{k}</Kbd>
                        ))}
                      </span>
                    </Cmdk.Item>
                  ))}
                </Cmdk.Group>
              ))}
            </Cmdk.List>
            <div className="flex items-center gap-3.5 border-t border-line bg-surface-2 px-4 py-2 text-[11.5px] text-ink-3">
              <span className="flex items-center gap-1">
                <Kbd>↑</Kbd> <Kbd>↓</Kbd> move
              </span>
              <span className="flex items-center gap-1">
                <Kbd>Enter</Kbd> open
              </span>
              <span className="ml-auto">{counts.join(", ")}</span>
            </div>
          </Cmdk>
        </D.Content>
      </D.Portal>
    </D.Root>
  );
}

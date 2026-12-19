"use client";

import { Check, Copy } from "lucide-react";
import { useState } from "react";
import { Button, type ButtonProps } from "./Button";

interface CopyButtonProps extends Omit<ButtonProps, "onClick"> {
  text: string;
  label?: string;
}

/** Copies text and says so in a live region. */
export function CopyButton({ text, label = "Copy", ...rest }: CopyButtonProps) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
    setTimeout(() => {
      setState("idle");
    }, 2000);
  };
  return (
    <>
      <Button {...rest} onClick={copy}>
        {state === "copied" ? <Check aria-hidden size={14} /> : <Copy aria-hidden size={14} />}
        {state === "copied" ? "Copied" : label}
      </Button>
      <span role="status" className="sr-only">
        {state === "copied"
          ? "Copied to the clipboard."
          : state === "failed"
            ? "Copy failed. Select the text and copy it by hand."
            : ""}
      </span>
    </>
  );
}

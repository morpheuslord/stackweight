import type { Metadata, Viewport } from "next";
import { headers } from "next/headers";
import { connection } from "next/server";
import type { ReactNode } from "react";
import "./globals.css";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: { default: "Stackweight", template: "%s - Stackweight" },
  description: "Cost, load and bottlenecks for Terraform and Ansible stacks.",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f6f6f5" },
    { media: "(prefers-color-scheme: dark)", color: "#0a0a0a" },
  ],
};

/**
 * Rendered per request, so each page carries the nonce from its Content-Security-Policy
 * (proxy.ts). A prerendered page would have scripts without a nonce, which the policy blocks.
 */
export default async function RootLayout({ children }: { children: ReactNode }) {
  await connection();
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return (
    <html lang="en-GB" suppressHydrationWarning>
      <head>
        {/* Applies a saved theme before the first paint, so the page does not flash. */}
        <script nonce={nonce} dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>
        <a href="#main" className="sr-only-focusable fixed top-2 left-2 z-50 btn primary">
          Skip to content
        </a>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}

const THEME_SCRIPT = `try{var t=localStorage.getItem("stackweight-theme");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;

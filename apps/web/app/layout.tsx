import type { Metadata, Viewport } from "next";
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
    { media: "(prefers-color-scheme: light)", color: "#eef1f4" },
    { media: "(prefers-color-scheme: dark)", color: "#0c1520" },
  ],
};

/**
 * Rendered per request, so each page carries the nonce from its Content-Security-Policy
 * (proxy.ts). A prerendered page would have scripts without a nonce, which the policy blocks.
 */
export default async function RootLayout({ children }: { children: ReactNode }) {
  await connection();
  return (
    <html lang="en-GB" suppressHydrationWarning>
      <body>
        <a
          href="#main"
          className="sr-only-focusable fixed top-2 left-2 z-50 rounded-control bg-accent px-3 py-2 text-on-accent"
        >
          Skip to content
        </a>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}

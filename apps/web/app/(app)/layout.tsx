import type { ReactNode } from "react";
import { AppHeader } from "@/components/shell/AppHeader";
import { CommandProvider } from "@/lib/commands";

export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <CommandProvider>
      <div className="flex min-h-dvh flex-col">
        <AppHeader />
        {children}
      </div>
    </CommandProvider>
  );
}

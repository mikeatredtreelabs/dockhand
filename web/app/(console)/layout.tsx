"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode, useEffect } from "react";
import { post } from "@/lib/api";
import type { ApprovalRow, Me } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// The frame around every console page: who is signed in, the menu, and sign-out. Brand
// users are signed in but have no console; their portal comes in step 3.
export default function ConsoleLayout({ children }: { children: ReactNode }) {
  const { data: me } = usePolling<Me>("/api/me", 60000);
  const canView = me?.permissions.includes("view_console");
  const { data: pending } = usePolling<ApprovalRow[]>(
    canView ? "/api/console/approvals?status=pending" : null,
    15000,
  );
  const path = usePathname();

  // Brand users have the brand portal instead of the console
  useEffect(() => {
    if (me && !canView && me.permissions.includes("use_brand_portal")) {
      window.location.replace("/portal");
    }
  }, [me, canView]);

  async function signOut() {
    await post("/api/auth/sign-out");
    window.location.href = "/sign-in";
  }

  if (!me) return <p className="p-6 text-sm text-slate-500">Loading…</p>;

  const link = (href: string, label: string, count?: number) => (
    <Link
      href={href}
      className={`rounded-md px-3 py-1.5 text-sm ${
        path.startsWith(href) ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-200"
      }`}
    >
      {label}
      {count ? (
        <span className="ml-1.5 rounded-full bg-amber-400 px-1.5 text-xs text-slate-900">
          {count}
        </span>
      ) : null}
    </Link>
  );

  return (
    <div>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-2 px-4 py-3">
          <span className="mr-4 font-semibold">Dockhand</span>
          {canView && link("/exceptions", "Exceptions")}
          {canView && link("/approvals", "Approvals", pending?.length)}
          {canView && link("/runs", "Runs")}
          {canView && link("/dashboard", "Dashboard")}
          {canView && link("/briefings", "Briefings")}
          <span className="ml-auto text-sm text-slate-500">
            {me.name} · {me.role.replace("_", " ")}
          </span>
          <button onClick={signOut} className="text-sm text-slate-700 underline">
            Sign out
          </button>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-6">
        {canView ? (
          children
        ) : (
          <p className="text-sm text-slate-600">
            Your login has no access to the operations console.
          </p>
        )}
      </main>
    </div>
  );
}

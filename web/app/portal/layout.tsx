"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode, useEffect } from "react";
import { DemoBanner } from "@/components/DemoBanner";
import { post } from "@/lib/api";
import type { Me } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// The frame around every brand portal page. Only brand users have a portal; the 3PL's
// staff are sent to the console. The API checks this too (use_brand_portal).
export default function PortalLayout({ children }: { children: ReactNode }) {
  const { data: me } = usePolling<Me>("/api/me", 60000);
  const path = usePathname();
  const isBrand = me?.permissions.includes("use_brand_portal");

  useEffect(() => {
    if (me?.must_change_password) window.location.replace("/change-password");
    else if (me && !isBrand) window.location.replace("/exceptions");
  }, [me, isBrand]);

  async function signOut() {
    await post("/api/auth/sign-out");
    window.location.href = me?.demo_mode ? "/demo" : "/sign-in";
  }

  if (!me || !isBrand || me.must_change_password) return <p className="p-6 text-sm text-slate-500">Loading…</p>;

  const link = (href: string, label: string) => {
    const active = href === "/portal" ? path === "/portal" : path.startsWith(href);
    return (
      <Link
        href={href}
        className={`rounded-md px-3 py-1.5 text-sm ${
          active ? "bg-teal-800 text-white" : "text-slate-700 hover:bg-slate-200"
        }`}
      >
        {label}
      </Link>
    );
  };

  return (
    <div>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-2 px-4 py-3">
          <span className="mr-4 font-semibold">Dockhand · Brand portal</span>
          {link("/portal", "Stock")}
          {link("/portal/orders", "Orders")}
          {link("/portal/invoices", "Invoices")}
          {link("/portal/questions", "Questions")}
          {!me.demo_mode && link("/portal/tokens", "Tokens")}
          <span className="ml-auto text-sm text-slate-500">{me.name}</span>
          <button onClick={signOut} className="text-sm text-slate-700 underline">
            Sign out
          </button>
        </div>
      </header>
      {me.demo_mode && <DemoBanner />}
      <main className="mx-auto max-w-5xl px-4 py-6">{children}</main>
    </div>
  );
}

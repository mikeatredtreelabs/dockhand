import Link from "next/link";
import type { ReactNode } from "react";

// The frame around every public website page (Phase 5 step 6): the menu, a "Request a demo"
// button, and a footer. These pages need no sign-in and call no signed-in API.
const MENU = [
  { href: "/how-it-works", label: "How it works" },
  { href: "/for-brands", label: "For brands" },
  { href: "/pricing", label: "Pricing" },
  { href: "/security", label: "Security" },
  { href: "/built-in-the-open", label: "Built in the open" },
  { href: "/factory", label: "Software factory" },
  { href: "/demo", label: "Live demo" },
];

export default function SiteLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col bg-white">
      <header className="border-b border-slate-200">
        <nav className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-5 gap-y-2 px-4 py-4">
          <Link href="/" className="mr-2 text-lg font-semibold">
            Dockhand
          </Link>
          {MENU.map((item) => (
            <Link key={item.href} href={item.href} className="text-sm text-slate-600 hover:text-slate-900">
              {item.label}
            </Link>
          ))}
          <span className="ml-auto flex items-center gap-4">
            <Link href="/sign-in" className="text-sm text-slate-600 hover:text-slate-900">
              Sign in
            </Link>
            <Link
              href="/request-demo"
              className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700"
            >
              Request a demo
            </Link>
          </span>
        </nav>
      </header>
      <main className="flex-1">{children}</main>
      <footer className="border-t border-slate-200 bg-slate-50">
        <div className="mx-auto flex max-w-6xl flex-wrap gap-x-6 gap-y-2 px-4 py-6 text-sm text-slate-500">
          <span>Dockhand · built by Red Tree Labs</span>
          <span>Every company, product and person shown on this site is invented.</span>
          <Link href="/request-demo" className="ml-auto underline">
            Request a demo
          </Link>
        </div>
      </footer>
    </div>
  );
}

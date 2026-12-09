import Link from "next/link";
import type { ReactNode } from "react";

// Small building blocks shared by the public website's pages.

export function PageHeading({ title, lead }: { title: string; lead: string }) {
  return (
    <section className="border-b border-slate-200 bg-slate-50">
      <div className="mx-auto max-w-6xl px-4 py-12">
        <h1 className="max-w-3xl text-3xl font-semibold tracking-tight sm:text-4xl">{title}</h1>
        <p className="mt-4 max-w-2xl text-lg text-slate-600">{lead}</p>
      </div>
    </section>
  );
}

export function Section({
  title,
  intro,
  children,
  muted = false,
}: {
  title?: string;
  intro?: string;
  children: ReactNode;
  muted?: boolean;
}) {
  return (
    <section className={muted ? "bg-slate-50" : ""}>
      <div className="mx-auto max-w-6xl px-4 py-12">
        {title && <h2 className="text-2xl font-semibold tracking-tight">{title}</h2>}
        {intro && <p className="mt-2 max-w-2xl text-slate-600">{intro}</p>}
        <div className={title || intro ? "mt-8" : ""}>{children}</div>
      </div>
    </section>
  );
}

export function Point({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-5">
      <h3 className="font-semibold">{title}</h3>
      <div className="mt-2 text-sm leading-6 text-slate-600">{children}</div>
    </div>
  );
}

// A real screenshot of the product, taken from the demo warehouse's invented data
export function Screenshot({ src, alt, caption }: { src: string; alt: string; caption: string }) {
  return (
    <figure>
      <img
        src={src}
        alt={alt}
        loading="lazy"
        className="w-full rounded-lg border border-slate-200 shadow-sm"
      />
      <figcaption className="mt-2 text-sm text-slate-500">{caption}</figcaption>
    </figure>
  );
}

export function DemoCallToAction() {
  return (
    <section className="bg-slate-900 text-white">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-6 px-4 py-12">
        <div className="max-w-xl">
          <h2 className="text-2xl font-semibold">See it on your own exceptions</h2>
          <p className="mt-2 text-slate-300">
            Tell us about your warehouses and we will set up a demo for your team.
          </p>
        </div>
        <Link
          href="/request-demo"
          className="ml-auto rounded-md bg-white px-4 py-2 font-medium text-slate-900 hover:bg-slate-200"
        >
          Request a demo
        </Link>
      </div>
    </section>
  );
}

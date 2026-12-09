import Link from "next/link";

// Shown on every console and portal page in the public live demo (decision 0026). The API
// refuses every change there; this only tells the visitor why buttons answer with an error.
export function DemoBanner() {
  return (
    <div className="border-b border-amber-200 bg-amber-50">
      <p className="mx-auto max-w-6xl px-4 py-2 text-sm text-amber-900">
        You are in the read-only live demo. Everything here is real agent work on invented
        data; buttons that would change something are switched off.{" "}
        <Link href="/demo" className="underline">
          Switch role
        </Link>
      </p>
    </div>
  );
}

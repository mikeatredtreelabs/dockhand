"use client";

import { useEffect, useState } from "react";
import { ApiError, api, post } from "@/lib/api";
import type { Me } from "@/lib/types";

type Role = {
  role: "supervisor" | "brand" | "admin";
  title: string;
  button: string;
  at: string;
  sees: string;
};

// One button per role. The API signs the visitor in to that role's demo login; the visitor
// never chooses an email or types a password. Off unless the server is the live demo.
export function EnterButtons({ roles }: { roles: readonly Role[] }) {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<{ enabled: boolean }>("/api/demo").then(
      (status) => setEnabled(status.enabled),
      () => setEnabled(false),
    );
  }, []);

  async function enter(role: Role["role"]) {
    setBusy(role);
    setError(null);
    try {
      const me = await post<Me>("/api/demo/enter", { role });
      window.location.href = me.permissions.includes("use_brand_portal") ? "/portal" : "/exceptions";
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not open the demo.");
      setBusy(null);
    }
  }

  return (
    <>
      {enabled === false && (
        <p className="mb-6 rounded-md bg-slate-100 p-3 text-sm text-slate-600">
          The live demo isn&apos;t switched on on this server.
        </p>
      )}
      <div className="grid gap-4 md:grid-cols-3">
        {roles.map((r) => (
          <div key={r.role} className="flex flex-col rounded-lg border border-slate-200 p-6">
            <h3 className="text-lg font-semibold">{r.title}</h3>
            <p className="text-sm text-slate-500">{r.at}</p>
            <p className="mt-3 flex-1 text-sm leading-6 text-slate-600">{r.sees}</p>
            <button
              onClick={() => enter(r.role)}
              disabled={!enabled || busy !== null}
              className="mt-5 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-40"
            >
              {busy === r.role ? "Opening…" : r.button}
            </button>
          </div>
        ))}
      </div>
      {error && <p className="mt-4 text-sm text-rose-700">{error}</p>}
    </>
  );
}

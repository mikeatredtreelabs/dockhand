"use client";

import { useSearchParams } from "next/navigation";
import { type FormEvent, Suspense, useCallback, useEffect, useState } from "react";
import { ApiError, api, post } from "@/lib/api";
import type { ConnectRequest } from "@/lib/types";

// The Allow page for connecting an AI assistant with OAuth (decision 0031). An assistant
// such as Claude sends the person here (through the API's /authorize) with a request key in
// the address. The person signs in if needed, sees which app is asking and where it will
// send them back, and clicks Allow or Deny. The API then gives the address to go back to:
// the app's own, with a one-time code or with "access denied". In the live demo there is no
// password: the person picks one of the demo's roles, as on /demo.
export default function ConnectPage() {
  return (
    <Suspense fallback={<p className="p-6 text-sm text-slate-500">Loading…</p>}>
      <Connect />
    </Suspense>
  );
}

const DEMO_ROLES = [
  { role: "supervisor", label: "Supervisor at Red Clay Fulfillment" },
  { role: "admin", label: "Admin at Red Clay Fulfillment" },
  { role: "brand", label: "Kettle Ridge Coffee (a brand)" },
];

function Connect() {
  const key = useSearchParams().get("request") ?? "";
  const [request, setRequest] = useState<ConnectRequest | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setRequest(await api<ConnectRequest>(`/api/oauth/requests/${encodeURIComponent(key)}`));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
    }
  }, [key]);

  useEffect(() => {
    if (key) load();
    else setError("This page needs a request from an app. Start again from the app.");
  }, [key, load]);

  async function go(run: () => Promise<{ redirect_to: string }>) {
    setBusy(true);
    setError(null);
    try {
      const { redirect_to } = await run();
      window.location.href = redirect_to; // back to the app
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
      setBusy(false);
    }
  }

  const decide = (allow: boolean) =>
    go(() => post(`/api/oauth/requests/${encodeURIComponent(key)}/decision`, { allow }));

  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <section className="w-full max-w-md space-y-4 rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="text-xl font-semibold">Connect to Dockhand</h1>
        {error && <p className="rounded-md bg-rose-50 p-3 text-sm text-rose-800">{error}</p>}
        {!request && !error && <p className="text-sm text-slate-500">Loading…</p>}
        {request && (
          <>
            <div className="text-sm text-slate-700">
              <p>
                <span className="font-semibold">{request.client_name}</span> wants to read Dockhand
                {request.you ? " as you" : ""}.
              </p>
              <p className="mt-2">
                It will see what you can see on the website, and change nothing. You will be sent
                back to <span className="font-mono">{request.redirect_host}</span>. Only allow it
                if you started this from that app.
              </p>
            </div>

            {request.demo_mode ? (
              <div className="space-y-2">
                <p className="text-sm text-slate-600">
                  This is the live demo: pick who the app reads as. All data is invented.
                </p>
                {DEMO_ROLES.map(({ role, label }) => (
                  <button
                    key={role}
                    disabled={busy}
                    onClick={() => go(() => post("/api/oauth/demo-allow", { request: key, role }))}
                    className="block w-full rounded-md border border-slate-300 px-3 py-2 text-left text-sm hover:bg-slate-100 disabled:opacity-50"
                  >
                    Allow as {label}
                  </button>
                ))}
              </div>
            ) : request.you ? (
              <>
                <p className="rounded-md bg-slate-50 p-3 text-sm">
                  Signed in as <span className="font-medium">{request.you.name}</span> (
                  {request.you.role.replace("_", " ")}, {request.you.email})
                </p>
                {request.you.must_change_password ? (
                  <p className="text-sm text-slate-700">
                    Choose your own password first, on the{" "}
                    <a href="/change-password" className="underline">
                      change password
                    </a>{" "}
                    page, then start again from the app.
                  </p>
                ) : (
                  <div className="flex gap-2">
                    <button
                      disabled={busy}
                      onClick={() => decide(true)}
                      className="flex-1 rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white disabled:opacity-50"
                    >
                      Allow
                    </button>
                    <button
                      disabled={busy}
                      onClick={() => decide(false)}
                      className="flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm disabled:opacity-50"
                    >
                      Deny
                    </button>
                  </div>
                )}
              </>
            ) : (
              <SignIn onSignedIn={load} />
            )}
          </>
        )}
      </section>
    </main>
  );
}

function SignIn({ onSignedIn }: { onSignedIn: () => Promise<void> }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const input = "mt-1 w-full rounded-md border border-slate-300 px-3 py-2";

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      await post("/api/auth/sign-in", { email, password });
      await onSignedIn();
    } catch (e) {
      setPassword("");
      setError(e instanceof ApiError ? e.message : "Could not sign in.");
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <p className="text-sm text-slate-600">Sign in to Dockhand first.</p>
      <label className="block text-sm">
        <span className="text-slate-700">Email</span>
        <input type="email" autoComplete="username" required value={email}
          onChange={(e) => setEmail(e.target.value)} className={input} />
      </label>
      <label className="block text-sm">
        <span className="text-slate-700">Password</span>
        <input type="password" autoComplete="current-password" required value={password}
          onChange={(e) => setPassword(e.target.value)} className={input} />
      </label>
      {error && <p className="text-sm text-rose-700">{error}</p>}
      <button type="submit" className="w-full rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white">
        Sign in
      </button>
    </form>
  );
}

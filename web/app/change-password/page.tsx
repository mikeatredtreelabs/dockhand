"use client";

import { type FormEvent, useEffect, useState } from "react";
import { ApiError, api, post } from "@/lib/api";
import type { Me } from "@/lib/types";

const MIN_LENGTH = 12; // the backend's rule (accounts/passwords.py), checked there too

// Choose a new password. Someone signed in with a temporary password from an admin lands
// here and can do nothing else until they have chosen their own (decision 0023). Anyone
// signed in can also use it. Changing a password signs out every other browser.
export default function ChangePassword() {
  const [me, setMe] = useState<Me | null>(null);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<Me>("/api/me")
      .then(setMe)
      .catch(() => window.location.replace("/sign-in"));
  }, []);

  function home(user: Me) {
    return user.permissions.includes("use_brand_portal") ? "/portal" : "/exceptions";
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (next !== again) {
      setError("The two new passwords are different.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const user = await post<Me>("/api/auth/change-password", {
        current_password: current,
        new_password: next,
      });
      window.location.href = home(user);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not change the password.");
      setBusy(false);
    }
  }

  if (!me) return <p className="p-6 text-sm text-slate-500">Loading…</p>;

  const field = (label: string, value: string, set: (v: string) => void, auto: string) => (
    <label className="block text-sm">
      <span className="text-slate-700">{label}</span>
      <input
        type="password"
        autoComplete={auto}
        required
        value={value}
        onChange={(e) => set(e.target.value)}
        className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2"
      />
    </label>
  );

  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <form
        onSubmit={submit}
        className="w-full max-w-sm space-y-4 rounded-lg border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div>
          <h1 className="text-xl font-semibold">Choose a new password</h1>
          <p className="text-sm text-slate-500">
            {me.must_change_password
              ? "You signed in with a temporary password. Choose your own to carry on."
              : `Signed in as ${me.email}. Other browsers will be signed out.`}
          </p>
        </div>
        {field(
          me.must_change_password ? "Temporary password" : "Current password",
          current,
          setCurrent,
          "current-password",
        )}
        {field(`New password (at least ${MIN_LENGTH} characters)`, next, setNext, "new-password")}
        {field("New password again", again, setAgain, "new-password")}
        {error && <p className="text-sm text-rose-700">{error}</p>}
        <button
          type="submit"
          disabled={busy || next.length < MIN_LENGTH}
          className="w-full rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white disabled:opacity-50"
        >
          {busy ? "Saving…" : "Save new password"}
        </button>
        {!me.must_change_password && (
          <a href={home(me)} className="block text-center text-sm text-slate-600 underline">
            Cancel
          </a>
        )}
      </form>
    </main>
  );
}

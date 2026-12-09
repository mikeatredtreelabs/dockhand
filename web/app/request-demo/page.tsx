"use client";

import { type FormEvent, useState } from "react";
import { ApiError, post } from "@/lib/api";

// "Request a demo": Dockhand has no self-service sign-up (decision 0024). Anyone can send
// this form without signing in; the owner reads requests and sets up a 3PL by hand. The
// "website" field is hidden from people: bots that fill it in are thanked and ignored.
export default function RequestDemo() {
  const [form, setForm] = useState({
    name: "",
    email: "",
    company: "",
    warehouses: "1",
    message: "",
    website: "",
  });
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const set = (key: keyof typeof form) => (value: string) => setForm({ ...form, [key]: value });

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await post("/api/demo-requests", { ...form, warehouses: Number(form.warehouses) });
      setSent(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not send the request.");
    } finally {
      setBusy(false);
    }
  }

  const input = "mt-1 w-full rounded-md border border-slate-300 px-3 py-2";
  const field = (key: keyof typeof form, label: string, type = "text", auto = "off") => (
    <label className="block text-sm">
      <span className="text-slate-700">{label}</span>
      <input
        type={type}
        required
        autoComplete={auto}
        maxLength={key === "email" ? 254 : 100}
        value={form[key]}
        onChange={(e) => set(key)(e.target.value)}
        className={input}
      />
    </label>
  );

  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <div className="w-full max-w-md rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="text-xl font-semibold">Request a demo</h1>
        {sent ? (
          <p className="mt-3 text-sm text-slate-700">
            Thanks. We have your request and will be in touch to set up a demo.
          </p>
        ) : (
          <form onSubmit={submit} className="mt-4 space-y-4">
            <p className="text-sm text-slate-500">
              See how Dockhand&apos;s agents work your warehouse exceptions, with your team
              approving what matters.
            </p>
            {field("name", "Your name", "text", "name")}
            {field("email", "Work email", "email", "email")}
            {field("company", "Company", "text", "organization")}
            <label className="block text-sm">
              <span className="text-slate-700">Warehouses</span>
              <input
                type="number"
                min={1}
                max={50}
                required
                value={form.warehouses}
                onChange={(e) => set("warehouses")(e.target.value)}
                className={input}
              />
            </label>
            <label className="block text-sm">
              <span className="text-slate-700">Anything we should know? (optional)</span>
              <textarea
                rows={3}
                maxLength={1000}
                value={form.message}
                onChange={(e) => set("message")(e.target.value)}
                className={input}
              />
            </label>
            {/* The bot trap: hidden from people and from screen readers */}
            <input
              type="text"
              name="website"
              tabIndex={-1}
              autoComplete="off"
              aria-hidden="true"
              value={form.website}
              onChange={(e) => set("website")(e.target.value)}
              className="hidden"
            />
            {error && <p className="text-sm text-rose-700">{error}</p>}
            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white disabled:opacity-50"
            >
              {busy ? "Sending…" : "Request a demo"}
            </button>
            <p className="text-center text-sm text-slate-500">
              Already a customer?{" "}
              <a href="/sign-in" className="text-slate-800 underline">
                Sign in
              </a>
            </p>
          </form>
        )}
      </div>
    </main>
  );
}

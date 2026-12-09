"use client";

import { type FormEvent, useState } from "react";
import { Card, ErrorNote } from "@/components/Card";
import { ApiError, api, post } from "@/lib/api";
import { when } from "@/lib/format";
import type { AdminChange, AdminUser, AdminUsers, WithPassword } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";
import { AgentSettingsCard } from "./AgentSettings";

// The roles an admin can give (accounts/roles.py), in plain words
const ROLES: Record<string, string> = {
  admin: "Admin",
  supervisor: "Supervisor",
  account_manager: "Account manager",
  viewer: "Viewer",
  brand_user: "Brand user",
};

const FIELDS: Record<string, string> = {
  added: "Added",
  role: "Role",
  login: "Login",
  password: "Password",
  action: "Action",
  limit: "Approval limit",
  budget: "AI budget",
};

// Tenant admin: the 3PL's users. Add a login (it gets a temporary password, shown once),
// change someone's role, turn a login off or on, or issue a new temporary password. You
// cannot change your own login. Then the agents' settings (step 4b). Every change is in
// the log at the bottom (decision 0023).
export default function AdminPage() {
  const users = usePolling<AdminUsers>("/api/admin/users", 30000);
  const changes = usePolling<AdminChange[]>("/api/admin/changes", 30000);
  const [issued, setIssued] = useState<WithPassword | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function act(run: () => Promise<WithPassword | AdminUser>) {
    setError(null);
    try {
      const result = await run();
      if ("temporary_password" in result) setIssued(result);
      await Promise.all([users.reload(), changes.reload()]);
      return true;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
      return false;
    }
  }

  if (users.error) return <ErrorNote message={users.error} />;
  if (!users.data) return <p className="text-sm text-slate-500">Loading…</p>;
  const { brands } = users.data;

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Admin</h1>
      <ErrorNote message={error} />
      {issued && <OneTimePassword issued={issued} onDone={() => setIssued(null)} />}

      <Card title="Users">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3">Name</th>
                <th className="py-2 pr-3">Role</th>
                <th className="py-2 pr-3">Login</th>
                <th className="py-2" />
              </tr>
            </thead>
            <tbody>
              {users.data.users.map((user) => (
                <UserRow key={user.user_number} user={user} brands={brands} act={act} />
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <AddUser brands={brands} act={act} />

      <AgentSettingsCard onSaved={changes.reload} />

      <Card title="Change log">
        {!changes.data?.length ? (
          <p className="text-sm text-slate-500">No changes yet.</p>
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {changes.data.map((c) => (
              <li key={c.change_number} className="py-2">
                <span className="text-slate-500">{when(c.changed_at)}</span> ·{" "}
                <span className="font-medium">{FIELDS[c.field] ?? c.field}</span> {c.subject}
                {c.old_value && <> from {c.old_value}</>}
                {c.new_value && <> → {c.new_value}</>}
                <span className="block text-xs text-slate-500">by {c.changed_by}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

type Act = (run: () => Promise<WithPassword | AdminUser>) => Promise<boolean>;

function RolePicker({
  role,
  brand,
  brands,
  onChange,
}: {
  role: string;
  brand: string | null;
  brands: Record<string, string>;
  onChange: (role: string, brand: string | null) => void;
}) {
  const select = "rounded-md border border-slate-300 px-2 py-1 text-sm";
  return (
    <span className="flex flex-wrap gap-1">
      <select
        value={role}
        onChange={(e) => {
          const next = e.target.value;
          onChange(next, next === "brand_user" ? (brand ?? Object.keys(brands)[0]) : null);
        }}
        className={select}
      >
        {Object.entries(ROLES).map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
      {role === "brand_user" && (
        <select value={brand ?? ""} onChange={(e) => onChange(role, e.target.value)} className={select}>
          {Object.entries(brands).map(([id, name]) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
      )}
    </span>
  );
}

function UserRow({ user, brands, act }: { user: AdminUser; brands: Record<string, string>; act: Act }) {
  const [role, setRole] = useState(user.role);
  const [brand, setBrand] = useState(user.brand_id);
  const changed = role !== user.role || brand !== user.brand_id;
  const button = "rounded-md border border-slate-300 px-2 py-1 text-xs hover:bg-slate-100";

  const patch = (body: object) =>
    act(() =>
      api<AdminUser>(`/api/admin/users/${user.user_number}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
    );

  return (
    <tr className={`border-t border-slate-100 align-top ${user.disabled ? "text-slate-400" : ""}`}>
      <td className="py-2 pr-3">
        <span className="font-medium">{user.name}</span>
        {user.is_you && <span className="ml-1 text-xs text-slate-500">(you)</span>}
        <span className="block text-xs text-slate-500">{user.email}</span>
      </td>
      <td className="py-2 pr-3">
        {user.is_you ? (
          ROLES[user.role]
        ) : (
          <RolePicker
            role={role}
            brand={brand}
            brands={brands}
            onChange={(r, b) => {
              setRole(r);
              setBrand(b);
            }}
          />
        )}
      </td>
      <td className="py-2 pr-3 text-xs">
        {user.disabled ? "Off" : user.must_change_password ? "Must choose a password" : "On"}
      </td>
      <td className="py-2">
        {!user.is_you && (
          <span className="flex flex-wrap justify-end gap-1">
            {changed && (
              <button onClick={() => patch({ role, brand_id: brand })} className={button}>
                Save role
              </button>
            )}
            <button onClick={() => patch({ disabled: !user.disabled })} className={button}>
              {user.disabled ? "Turn on" : "Turn off"}
            </button>
            <button
              onClick={() => {
                if (confirm(`Give ${user.name} a new temporary password? They will be signed out.`)) {
                  act(() => post<WithPassword>(`/api/admin/users/${user.user_number}/temporary-password`));
                }
              }}
              className={button}
            >
              Temporary password
            </button>
          </span>
        )}
      </td>
    </tr>
  );
}

function AddUser({ brands, act }: { brands: Record<string, string>; act: Act }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("viewer");
  const [brand, setBrand] = useState<string | null>(null);
  const input = "mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm";

  async function submit(event: FormEvent) {
    event.preventDefault();
    const done = await act(() =>
      post<WithPassword>("/api/admin/users", { name, email, role, brand_id: brand }),
    );
    if (done) {
      setName("");
      setEmail("");
    }
  }

  return (
    <Card title="Add a user">
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[1fr_1fr_auto_auto] sm:items-end">
        <label className="block text-sm">
          <span className="text-slate-700">Name</span>
          <input required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} className={input} />
        </label>
        <label className="block text-sm">
          <span className="text-slate-700">Email</span>
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className={input}
          />
        </label>
        <RolePicker
          role={role}
          brand={brand}
          brands={brands}
          onChange={(r, b) => {
            setRole(r);
            setBrand(b);
          }}
        />
        <button type="submit" className="rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white">
          Add
        </button>
      </form>
    </Card>
  );
}

// The temporary password is shown here once. Dockhand keeps only its hash, so it cannot be
// shown again; issue another if it is lost.
function OneTimePassword({ issued, onDone }: { issued: WithPassword; onDone: () => void }) {
  return (
    <section className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm">
      <p className="font-medium">Temporary password for {issued.user.name}</p>
      <p className="mt-1 text-slate-700">
        Give it to them privately. It is shown only now; they must choose their own when they
        sign in as <span className="font-medium">{issued.user.email}</span>.
      </p>
      <p className="mt-2 flex flex-wrap items-center gap-2">
        <code className="rounded bg-white px-2 py-1 font-mono text-base">{issued.temporary_password}</code>
        <button
          onClick={() => navigator.clipboard?.writeText(issued.temporary_password)}
          className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs"
        >
          Copy
        </button>
        <button onClick={onDone} className="rounded-md bg-slate-900 px-2 py-1 text-xs text-white">
          Done
        </button>
      </p>
    </section>
  );
}

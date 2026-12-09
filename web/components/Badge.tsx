import { words } from "@/lib/format";

const COLORS: Record<string, string> = {
  waiting_for_person: "bg-amber-100 text-amber-900",
  pending: "bg-amber-100 text-amber-900",
  carrying_out: "bg-sky-100 text-sky-900",
  worked_by_agent: "bg-emerald-100 text-emerald-900",
  done: "bg-emerald-100 text-emerald-900",
  approved: "bg-emerald-100 text-emerald-900",
  rejected: "bg-rose-100 text-rose-900",
  not_yet_worked: "bg-slate-200 text-slate-700",
  held: "bg-amber-100 text-amber-900",
  shipped: "bg-sky-100 text-sky-900",
  delivered: "bg-emerald-100 text-emerald-900",
};

export function Badge({ value }: { value: string }) {
  const color = COLORS[value] ?? "bg-slate-200 text-slate-700";
  return (
    <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium ${color}`}>
      {words(value)}
    </span>
  );
}

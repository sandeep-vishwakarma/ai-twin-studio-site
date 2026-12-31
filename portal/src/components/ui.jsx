import { Link } from "react-router-dom";

const STATUS_STYLE = {
  planned: "bg-slate-100 text-slate-700",
  scripted: "bg-sky-100 text-sky-800",
  verified: "bg-teal-100 text-teal-800",
  voiced: "bg-violet-100 text-violet-800",
  rendered: "bg-indigo-100 text-indigo-800",
  awaiting_approval: "bg-amber-100 text-amber-800",
  approved: "bg-lime-100 text-lime-800",
  published: "bg-emerald-100 text-emerald-800",
  rejected: "bg-slate-200 text-slate-600",
  blocked: "bg-rose-100 text-rose-800",
  failed: "bg-red-100 text-red-800",
  idea: "bg-slate-100 text-slate-700",
  skipped: "bg-slate-200 text-slate-600",
};

export const STATUSES = [
  "planned", "scripted", "verified", "voiced", "rendered", "awaiting_approval",
  "approved", "published", "blocked", "rejected", "failed",
];

export function Status({ value }) {
  return (
    <span className={`inline-block whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[value] || "bg-slate-100"}`}>
      {String(value).replace("_", " ")}
    </span>
  );
}

const FORMAT_STYLE = { short: "text-fuchsia-700", long: "text-blue-700", community: "text-orange-700" };

export function Lang({ value }) {
  if (!value) return null;
  return <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-slate-600">{value === "hi" ? "हिंदी" : value}</span>;
}

export function Format({ value }) {
  return <span className={`text-xs font-semibold uppercase ${FORMAT_STYLE[value] || ""}`}>{value}</span>;
}

// The API returns UTC times (some without a zone suffix); they are shown in IST (see ist.js).
export function asDate(value) {
  if (!value) return null;
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`);
}

export function Ago({ value }) {
  const d = asDate(value);
  if (!d) return <span className="text-slate-400">—</span>;
  const s = Math.round((Date.now() - d.getTime()) / 1000);
  const text = s < 60 ? `${s}s ago` : s < 3600 ? `${Math.round(s / 60)}m ago` : s < 86400 ? `${Math.round(s / 3600)}h ago` : `${Math.round(s / 86400)}d ago`;
  return <span title={d.toLocaleString()}>{text}</span>;
}

export function Empty({ children }) {
  return <div className="rounded-lg border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">{children}</div>;
}

export function ContentLink({ item }) {
  return (
    <Link to={`/content/${item.id}`} className="font-medium text-slate-800 hover:text-indigo-600">
      <span className="text-slate-400">#{item.id}</span> {item.title}
    </Link>
  );
}

export function Loading({ q, children }) {
  if (q.isLoading) return <div className="p-8 text-sm text-slate-500">Loading…</div>;
  if (q.error) return <div className="card border-rose-200 text-sm text-rose-700">Can’t reach the portal API: {q.error.message}</div>;
  return children(q.data);
}

// Compact chart tooltip for recharts: a colour dot, the series name and its value, largest first,
// zeros hidden, and a total when several series are stacked. Use as <Tooltip {...tooltipProps} />.
export function ChartTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  const rows = payload.filter((p) => Number(p.value) > 0).sort((a, b) => b.value - a.value);
  if (!rows.length) return null;
  const total = rows.reduce((n, p) => n + Number(p.value), 0);
  return (
    <div className="min-w-[10rem] max-w-[16rem] rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs shadow-lift">
      {label != null && <div className="mb-1 font-semibold text-slate-800">{label}</div>}
      <ul className="space-y-0.5">
        {rows.map((p) => (
          <li key={p.dataKey ?? p.name} className="flex items-center gap-2">
            <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: p.color || p.payload?.fill || p.fill }} />
            <span className="truncate text-slate-600">{p.name}</span>
            <span className="ml-auto pl-3 font-semibold tabular-nums text-slate-800">{p.value}</span>
          </li>
        ))}
      </ul>
      {rows.length > 1 && (
        <div className="mt-1 flex border-t border-slate-100 pt-1 font-semibold text-slate-800">
          Total<span className="ml-auto tabular-nums">{total}</span>
        </div>
      )}
    </div>
  );
}

export const tooltipProps = {
  content: <ChartTooltip />,
  cursor: { fill: "rgba(99, 102, 241, 0.08)" },
  wrapperStyle: { outline: "none", zIndex: 20 },
  allowEscapeViewBox: { x: false, y: true },
  isAnimationActive: false,
};

import { Link } from "react-router-dom";
import { Check, Clock, Loader2, Youtube } from "lucide-react";
import { fileUrl } from "../api.js";
import { asDate, Format } from "./ui.jsx";
import { ChannelBadge } from "./channels.jsx";

// "in 34 min" / "in 1 h 20 min" / "now"
export function fromNow(value) {
  const d = asDate(value);
  if (!d) return null;
  const s = Math.round((d.getTime() - Date.now()) / 1000);
  if (s <= 60) return "any moment";
  const m = Math.round(s / 60);
  return m < 60 ? `in ${m} min` : `in ${Math.floor(m / 60)} h ${m % 60} min`;
}

export const clock = (value) => asDate(value)?.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

export function duration(secs) {
  if (secs == null) return "—";
  const m = Math.round(secs / 60);
  return m < 1 ? `${Math.round(secs)} s` : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

/** Stepper: Write → Verify → Voice → Render → To your phone → Your approval → Upload. */
export function Stepper({ steps, live }) {
  return (
    <ol className="flex w-full items-center">
      {steps.map((s, i) => (
        <li key={s.key} className="flex flex-1 items-center last:flex-none">
          <div className="flex flex-col items-center gap-1">
            <span
              className={`flex h-7 w-7 items-center justify-center rounded-full border-2 text-xs font-semibold ${
                s.state === "done"
                  ? "border-emerald-500 bg-emerald-500 text-white"
                  : s.state === "current"
                    ? "border-indigo-500 bg-indigo-50 text-indigo-700"
                    : "border-slate-200 bg-white text-slate-400"
              }`}
            >
              {s.state === "done" ? <Check className="h-3.5 w-3.5" /> : s.state === "current" && live ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : i + 1}
            </span>
            <span className={`whitespace-nowrap text-[11px] ${s.state === "current" ? "font-semibold text-indigo-700" : "text-slate-500"}`}>{s.label}</span>
          </div>
          {i < steps.length - 1 && <div className={`mx-1 mb-5 h-0.5 flex-1 ${s.state === "done" ? "bg-emerald-400" : "bg-slate-200"}`} />}
        </li>
      ))}
    </ol>
  );
}

export function EtaLine({ item }) {
  if (item.on_youtube_at)
    return (
      <span className="flex items-center gap-1.5 text-emerald-700"><Youtube className="h-4 w-4" /> On YouTube ≈ <b>{clock(item.on_youtube_at)}</b> ({fromNow(item.on_youtube_at)})</span>
    );
  if (item.current === "approval")
    return (
      <span className="flex items-center gap-1.5 text-amber-700"><Clock className="h-4 w-4" /> Waiting for you · uploads ~{duration(item.upload_after_approval_s)} after you approve</span>
    );
  if (item.ready_for_approval_at)
    return (
      <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-slate-700">
        <span className="flex items-center gap-1.5"><Clock className="h-4 w-4 text-indigo-500" /> Ready for your approval ≈ <b>{clock(item.ready_for_approval_at)}</b> ({fromNow(item.ready_for_approval_at)})</span>
        {item.upload_after_approval_s != null && (
          <span className="text-slate-500">→ on YouTube ~{duration(item.upload_after_approval_s)} after you approve</span>
        )}
      </span>
    );
  return null;
}

export function ProductionCard({ item, compact = false }) {
  const stepPct = item.step_total ? Math.round((item.step_done / item.step_total) * 100) : null;
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex gap-4">
        {!compact && (
          <Link to={`/content/${item.id}`} className="hidden shrink-0 sm:block">
            {item.preview ? <img src={fileUrl(item.preview)} alt="" className="h-28 w-16 rounded object-cover" /> : <div className="flex h-28 w-16 items-center justify-center rounded bg-slate-100 text-[10px] text-slate-400">#{item.id}</div>}
          </Link>
        )}
        <div className="min-w-0 flex-1 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Link to={`/content/${item.id}`} className="min-w-0 font-medium hover:text-indigo-600">
              <span className="text-slate-400">#{item.id}</span> {item.title}
            </Link>
            <div className="flex items-center gap-1.5">
              <Format value={item.format} /> <ChannelBadge slug={item.channel} />
              <span className="text-xs font-semibold text-slate-600">{Math.round(item.overall * 100)}%</span>
            </div>
          </div>
          <Stepper steps={item.steps} live={item.live} />
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2 text-sm">
              <span className={`truncate ${item.live ? "text-indigo-700" : "text-slate-500"}`}>
                {item.live && <span className="mr-1.5 inline-block h-2 w-2 animate-pulse rounded-full bg-indigo-500" />}
                {item.detail}
              </span>
              {stepPct != null && <span className="shrink-0 text-xs text-slate-500">{item.step_done}/{item.step_total}</span>}
            </div>
            {stepPct != null && (
              <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
                <div className="h-full rounded-full bg-indigo-500 transition-all" style={{ width: `${stepPct}%` }} />
              </div>
            )}
          </div>
          <div className="text-sm"><EtaLine item={item} /></div>
        </div>
      </div>
    </div>
  );
}

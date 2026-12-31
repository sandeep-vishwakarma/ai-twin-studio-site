import { istHour } from "../ist.js";
import { Link } from "react-router-dom";
import {
  AlertTriangle, ArrowUpRight, BookOpen, CheckCircle2, Clock, Eye, Factory, Hand, Lightbulb, Pause, Play, Rocket, Sparkles,
  Upload, Zap,
} from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Ago } from "../components/ui.jsx";
import { ChannelAvatar, StateDot, channelState } from "../components/channels.jsx";
import { useGlobalChannel } from "../components/shell.jsx";
import { fromNow } from "../components/production.jsx";
import { EventList } from "./Dashboard.jsx";
import { PublishedViews } from "../components/published.jsx";
import { useUrlState } from "../components/nav.jsx";

const n = (x) => Intl.NumberFormat("en", { notation: "compact" }).format(x || 0);
const greeting = () => { const h = istHour(); return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening"; };

export default function Network() {
  const q = useApi("/network", { refetchInterval: 8000 });
  const [filter, setFilter] = useUrlState("show", "all");
  if (!q.data) return <NetworkSkeleton />;
  const d = q.data;
  const k = d.kpis;
  const shown = d.channels.filter((c) =>
    filter === "all" ? true : filter === "live" ? channelState(c).label === "live" : filter === "paused" ? !!c.paused_reason || !c.enabled : c.waiting_for_you > 0 || c.blocked + c.failed > 0,
  );
  return (
    <div className="space-y-8">
      <section className="animate-fade-up relative overflow-hidden rounded-3xl bg-gradient-to-br from-indigo-600 via-violet-600 to-fuchsia-600 p-6 text-white shadow-lift md:p-8">
        <div className="absolute -right-16 -top-16 h-64 w-64 rounded-full bg-white/10 blur-2xl" />
        <div className="relative flex flex-wrap items-end justify-between gap-6">
          <div>
            <div className="text-sm text-white/70">{greeting()}, Sandeep</div>
            <h1 className="mt-1 text-2xl font-bold md:text-3xl">Your network: {k.channels_active} of {k.channels_total} channels live</h1>
            <p className="mt-2 max-w-xl text-sm text-white/80">
              {k.waiting_for_you ? `${k.waiting_for_you} video(s) need your decision. ` : "Nothing needs you right now. "}
              {d.quota.uploads_left} upload(s) left in today's YouTube quota · Mac {(d.capacity.used_h + d.capacity.planned_h).toFixed(1)} of {d.capacity.hours} h planned.
            </p>
          </div>
          <div className="flex gap-2">
            <Link to="/production" className="btn bg-white/15 text-white backdrop-blur hover:bg-white/25"><Factory className="h-4 w-4" /> Production line</Link>
            <Link to="/channels" className="btn bg-white text-indigo-700 hover:bg-indigo-50">Manage channels <ArrowUpRight className="h-4 w-4" /></Link>
          </div>
        </div>
      </section>

      <section className="stagger grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Kpi icon={Sparkles} label="Made in 24 h" value={k.made_24h} tone="text-indigo-600 bg-indigo-50" />
        <Kpi icon={Factory} label="In production" value={k.in_production} tone="text-sky-600 bg-sky-50" />
        <Kpi icon={Hand} label="Waiting for you" value={k.waiting_for_you} tone="text-amber-600 bg-amber-50" to="/content?status=awaiting_approval" hot={k.waiting_for_you > 0} />
        <Kpi icon={Upload} label="Published · 7 days" value={k.published_7d} tone="text-emerald-600 bg-emerald-50" />
        <Kpi icon={Eye} label="Total views" value={n(k.views)} tone="text-violet-600 bg-violet-50" />
        <Kpi icon={AlertTriangle} label="Problems" value={k.problems} tone="text-rose-600 bg-rose-50" to="/content?status=failed" hot={k.problems > 0} />
      </section>

      <section>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">Channels</h2>
          <div className="flex rounded-xl border border-slate-200 bg-white p-1 text-sm shadow-sm">
            {[["all", "All"], ["live", "Live"], ["attention", "Needs you"], ["paused", "Paused / off"]].map(([v, l]) => (
              <button key={v} onClick={() => setFilter(v)} className={`rounded-lg px-3 py-1 transition ${filter === v ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"}`}>{l}</button>
            ))}
          </div>
        </div>
        <div className="stagger grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {shown.map((c) => <ChannelCard key={c.slug} c={c} />)}
        </div>
      </section>

      <PublishedViews limit={10} />

      <div className="grid gap-6 lg:grid-cols-3">
        <section className="card lg:col-span-2">
          <div className="label mb-3">Live activity</div>
          <LiveEvents />
        </section>
        <section className="card space-y-4">
          <div className="label">YouTube uploads today</div>
          <Ring value={d.quota.uploads_used} max={d.quota.uploads_limit} color="#6366f1" big={`${d.quota.uploads_used} / ${d.quota.uploads_limit}`} small={`uploads · ${d.quota.used.toLocaleString()} / ${d.quota.limit.toLocaleString()} other units`} />
          <p className="text-sm text-slate-500">
            YouTube allows {d.quota.uploads_limit} uploads/day ({d.quota.uploads_used} used today) and {d.quota.limit.toLocaleString()} units/day for everything else. Production never waits for the quota: if it runs out, finished videos queue and upload in your channel priority after the reset (13:30 IST).
            <Link to="/settings" className="ml-1 text-indigo-600 hover:underline">Raise the limit after YouTube approves more →</Link>
          </p>
        </section>
      </div>
    </div>
  );
}

function LiveEvents() {
  const q = useApi("/overview", { refetchInterval: 8000 });
  return q.data ? <EventList events={q.data.events.slice(0, 12)} /> : <div className="space-y-2">{[...Array(6)].map((_, i) => <div key={i} className="skeleton h-5" />)}</div>;
}

function Kpi({ icon: Icon, label, value, tone, to, hot }) {
  const body = (
    <div className={`card card-hover flex items-center gap-3 p-4 ${hot ? "ring-2 ring-amber-300" : ""}`}>
      <span className={`flex h-10 w-10 items-center justify-center rounded-xl ${tone}`}><Icon className="h-5 w-5" /></span>
      <div>
        <div className="text-2xl font-bold leading-none tabular-nums">{value}</div>
        <div className="mt-1 text-xs text-slate-500">{label}</div>
      </div>
    </div>
  );
  return to ? <Link to={to}>{body}</Link> : body;
}

export function Ring({ value, max, color, big, small, size = 120 }) {
  const r = 46, c = 2 * Math.PI * r, pct = Math.min(1, (value || 0) / Math.max(max || 1, 1));
  return (
    <div className="flex items-center gap-4">
      <svg width={size} height={size} viewBox="0 0 120 120" className="-rotate-90">
        <circle cx="60" cy="60" r={r} fill="none" stroke="currentColor" strokeWidth="12" className="text-slate-100" />
        <circle cx="60" cy="60" r={r} fill="none" stroke={color} strokeWidth="12" strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - pct)} style={{ transition: "stroke-dashoffset .8s cubic-bezier(.2,.7,.2,1)" }} />
      </svg>
      <div>
        <div className="text-2xl font-bold tabular-nums">{big}</div>
        <div className="text-xs text-slate-500">{small}</div>
      </div>
    </div>
  );
}

function MiniRing({ value, max, color }) {
  const r = 15, c = 2 * Math.PI * r, pct = Math.min(1, (value || 0) / Math.max(max || 1, 1));
  return (
    <svg width="40" height="40" viewBox="0 0 40 40" className="-rotate-90">
      <circle cx="20" cy="20" r={r} fill="none" stroke="currentColor" strokeWidth="5" className="text-slate-100" />
      <circle cx="20" cy="20" r={r} fill="none" stroke={color} strokeWidth="5" strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - pct)} style={{ transition: "stroke-dashoffset .8s" }} />
    </svg>
  );
}

function ChannelCard({ c }) {
  const action = useAction();
  const [, setGlobal] = useGlobalChannel();
  const st = channelState(c);
  const save = (body) => action.mutate({ path: `/channels/${c.slug}`, body });
  const planned = Object.entries(c.planned_now || {}).filter(([, v]) => v).map(([f, v]) => `${v} ${f}`).join(", ");
  return (
    <div className="card card-hover group relative overflow-hidden p-0">
      <div className="h-1.5" style={{ background: c.accent_color }} />
      <div className="p-5">
        <div className="flex items-start gap-3">
          <Link to={`/channels/${c.slug}`}><ChannelAvatar ch={c} size={44} /></Link>
          <div className="min-w-0 flex-1">
            <Link to={`/channels/${c.slug}`} className="flex items-center gap-2 font-semibold hover:underline">
              <span className="truncate">{c.name}</span>{c.boosted && <Rocket className="h-3.5 w-3.5 text-fuchsia-500" title="boosted" />}
            </Link>
            <div className="truncate text-xs text-slate-500">#{c.priority_rank} · {c.handle || c.slug} · {c.content_type === "story" ? "📖 story serial" : c.language === "hi" ? "हिंदी" : "English"}</div>
          </div>
          <span className={`chip ${st.label === "live" ? "bg-emerald-100 text-emerald-800" : st.label === "paused" ? "bg-rose-100 text-rose-800" : st.label === "off" ? "bg-slate-200 text-slate-600" : "bg-amber-100 text-amber-800"}`}>
            <StateDot ch={c} /> {st.label}
          </span>
        </div>
        <p className="mt-3 line-clamp-1 text-sm text-slate-500">{c.niche}</p>

        <div className="mt-4 flex items-center gap-3">
          <MiniRing value={c.made_24h} max={c.target_shorts} color={c.accent_color} />
          <div className="text-sm">
            <div><b className="tabular-nums">{c.made_24h}</b><span className="text-slate-500"> / {c.target_shorts} today</span></div>
            <div className="text-xs text-slate-500">{c.in_production} in production · {c.ideas} ideas{c.new_reels ? ` · ${c.new_reels} new reels` : ""}</div>
          </div>
          <div className="ml-auto text-right text-sm">
            <div className="flex items-center justify-end gap-1"><Eye className="h-3.5 w-3.5 text-slate-400" /><b className="tabular-nums">{n(c.views)}</b></div>
            <div className="text-xs text-slate-500">{c.published} published</div>
          </div>
        </div>

        <div className="mt-4 space-y-1.5 text-xs">
          {c.waiting_for_you > 0 && (
            <Link to={`/content?status=awaiting_approval`} className="flex items-center gap-1.5 rounded-lg bg-amber-50 px-2 py-1.5 text-amber-900">
              <Hand className="h-3.5 w-3.5" /> {c.waiting_for_you} waiting for you{c.next_auto_publish ? ` · auto-publishes ${fromNow(c.next_auto_publish)}` : ""}
            </Link>
          )}
          {c.paused_reason && <div className="flex items-center gap-1.5 rounded-lg bg-rose-50 px-2 py-1.5 text-rose-700"><Pause className="h-3.5 w-3.5" /> {c.paused_reason}</div>}
          {c.upload_block && (
            <div className="flex items-center gap-1.5 rounded-lg bg-amber-50 px-2 py-1.5 text-amber-900" title={c.upload_block.reason}>
              <Clock className="h-3.5 w-3.5" /> YouTube upload limit reached · uploads try again {fromNow(c.upload_block.until)}
            </div>
          )}
          {!c.paused_reason && c.enabled && (planned || c.skipped_today) && (
            <div className={`flex items-center gap-1.5 rounded-lg px-2 py-1.5 ${c.skipped_today ? "bg-slate-100 text-slate-600" : "bg-indigo-50 text-indigo-900"}`}>
              {c.skipped_today ? <Clock className="h-3.5 w-3.5" /> : <Zap className="h-3.5 w-3.5" />}
              {c.skipped_today ? "Waiting for quota / Mac time" : `Next up: ${planned}`}
            </div>
          )}
          <div className="flex items-center gap-1.5 text-slate-500">
            <CheckCircle2 className="h-3.5 w-3.5" /> {c.publish_mode === "manual" ? "You approve every video" : c.publish_mode === "auto" ? "Publishes automatically" : "Auto-publishes after your veto window"}
            {c.last_published && <span className="ml-auto">last upload <Ago value={c.last_published} /></span>}
          </div>
        </div>

        <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-100 pt-3">
          <Link to={`/channels/${c.slug}`} className="btn-ghost flex-1 py-1 text-xs"><BookOpen className="h-3.5 w-3.5" /> Open</Link>
          <button className="btn-ghost py-1 text-xs" onClick={() => setGlobal(c.slug)} title="Filter the whole portal to this channel"><Lightbulb className="h-3.5 w-3.5" /> Focus</button>
          {c.paused_reason ? (
            <button className="btn-ghost py-1 text-xs text-emerald-700" onClick={() => save({ paused_reason: "" })}><Play className="h-3.5 w-3.5" /> Resume</button>
          ) : (
            <button className="btn-ghost py-1 text-xs" onClick={() => save({ paused_reason: "paused by you" })}><Pause className="h-3.5 w-3.5" /> Pause</button>
          )}
          <button className="btn-ghost py-1 text-xs" title="Make it #1 for 3 days" onClick={() => save({ boost_until: c.boosted ? "" : new Date(Date.now() + 3 * 864e5).toISOString() })}>
            <Rocket className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  );
}

function NetworkSkeleton() {
  return (
    <div className="space-y-8">
      <div className="skeleton h-40 rounded-3xl" />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">{[...Array(6)].map((_, i) => <div key={i} className="skeleton h-20 rounded-2xl" />)}</div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{[...Array(6)].map((_, i) => <div key={i} className="skeleton h-72 rounded-2xl" />)}</div>
    </div>
  );
}

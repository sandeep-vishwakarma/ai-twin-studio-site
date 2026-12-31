import { Link } from "react-router-dom";
import { AlertTriangle, Check, CheckCircle2, Loader2, Play, X, XCircle } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fileUrl, useAction, useApi } from "../api.js";
import { Ago, Empty, Format, Loading, Status, tooltipProps } from "../components/ui.jsx";
import { ProductionCard } from "../components/production.jsx";
import { RejectButton } from "../components/reject.jsx";
import { ChannelBadge, useChannels } from "../components/channels.jsx";
import { PublishedViews } from "../components/published.jsx";

const AGENT_LABEL = {
  identification: "Identification",
  planning: "Planning",
  post_maker: "Post Maker",
  content_verify: "Content Verify",
  uploader: "Uploader",
};

// Series for the "output per day" chart: format × channel, colours cycling through a palette.
const PALETTE = ["#6366f1", "#f97316", "#0ea5e9", "#f59e0b", "#a855f7", "#ec4899", "#10b981", "#ef4444", "#14b8a6", "#8b5cf6", "#eab308", "#64748b"];
const FORMAT_LABEL = { short: "Shorts", long: "Long", community: "Community" };
function seriesFor(channels) {
  return channels.flatMap((c, i) =>
    ["short", "long", "community"].map((fmt, f) => ({ key: `${fmt}_${c.slug}`, label: `${FORMAT_LABEL[fmt]} · ${c.name}`, color: PALETTE[(i * 3 + f) % PALETTE.length] })),
  );
}
const FUNNEL_COLORS = ["#cbd5e1", "#93c5fd", "#5eead4", "#c4b5fd", "#a5b4fc", "#fcd34d", "#bef264", "#34d399"];

export default function Dashboard() {
  const q = useApi("/overview");
  const stats = useApi("/stats", { refetchInterval: 20000 });
  const channels = useChannels();
  const jobs = useApi("/jobs");
  const action = useAction();
  const cycleRunning = jobs.data?.cycle?.running;
  return (
    <Loading q={q}>
      {(d) => (
        <div className="space-y-6">
          <header className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-2xl font-bold">Dashboard</h1>
              <p className="text-sm text-slate-500">
                {d.settings.niche} · brain: {d.settings.model} · {d.settings.account}
              </p>
            </div>
            <button className="btn-primary" disabled={cycleRunning || action.isPending} onClick={() => action.mutate("/agents/cycle/run")}>
              {cycleRunning ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              {cycleRunning ? "Cycle running…" : "Run a full cycle now"}
            </button>
          </header>

          <section className="grid grid-cols-2 gap-4 lg:grid-cols-5">
            <Stat label="Published" value={d.published} tone="emerald" />
            <Stat label="Waiting for you" value={d.needs_you.filter((v) => v.status === "awaiting_approval").length} tone={d.needs_you.some((v) => v.status === "awaiting_approval") ? "amber" : undefined} />
            <Stat label="In production" value={["planned", "scripted", "verified", "voiced", "rendered"].reduce((n, s) => n + (d.counts[s] || 0), 0)} />
            <Stat label="Trending videos tracked" value={d.library.trends} />
            <Stat label="Unused topic ideas" value={d.library.ideas} />
          </section>

          <NeedsYou items={d.needs_you} />
          <InProduction />

          <PublishedViews />

          <div className="grid gap-6 lg:grid-cols-5">
            <section className="card lg:col-span-3">
              <div className="label mb-3">Output per day (last 14 days)</div>
              <div className="h-80">
                {stats.data ? (
                  <ResponsiveContainer>
                    <BarChart data={stats.data.output_by_day}>
                      <CartesianGrid strokeDasharray="3 3" vertical={false} />
                      <XAxis dataKey="day" fontSize={11} />
                      <YAxis allowDecimals={false} fontSize={11} width={24} />
                      <Tooltip {...tooltipProps} />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      {seriesFor(channels).filter((s) => stats.data.output_by_day.some((d) => d[s.key])).map((s) => (
                        <Bar key={s.key} dataKey={s.key} name={s.label} stackId="a" fill={s.color} isAnimationActive={false} />
                      ))}
                    </BarChart>
                  </ResponsiveContainer>
                ) : null}
              </div>
            </section>
            <section className="card lg:col-span-2">
              <div className="label mb-3">Pipeline funnel (items that reached each stage)</div>
              <div className="h-64">
                {stats.data ? (
                  <ResponsiveContainer>
                    <BarChart data={stats.data.funnel} layout="vertical" margin={{ left: 20 }}>
                      <XAxis type="number" allowDecimals={false} fontSize={11} />
                      <YAxis type="category" dataKey="stage" fontSize={11} width={110} />
                      <Tooltip {...tooltipProps} />
                      <Bar dataKey="items" name="Items" isAnimationActive={false}>
                        {stats.data.funnel.map((_, i) => <Cell key={i} fill={FUNNEL_COLORS[i]} />)}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                ) : null}
              </div>
            </section>
          </div>

          <section className="card">
            <div className="label mb-3">Published per day (last 14 days)</div>
            <div className="h-80">
              {stats.data?.published_by_day ? (
                <ResponsiveContainer>
                  <ComposedChart data={stats.data.published_by_day}>
                    <CartesianGrid strokeDasharray="3 3" vertical={false} />
                    <XAxis dataKey="day" fontSize={11} />
                    <YAxis allowDecimals={false} fontSize={11} width={24} />
                    <Tooltip {...tooltipProps} />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    {seriesFor(channels).filter((s) => stats.data.published_by_day.some((d) => d[s.key])).map((s) => (
                      <Bar key={s.key} dataKey={s.key} name={s.label} stackId="p" fill={s.color} isAnimationActive={false} />
                    ))}
                    <Line type="monotone" dataKey="total_short" name="All Shorts" stroke="#64748b" strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} />
                    <Line type="monotone" dataKey="total_long" name="All Long videos" stroke="#dc2626" strokeWidth={2} strokeDasharray="5 3" dot={{ r: 3 }} isAnimationActive={false} />
                  </ComposedChart>
                </ResponsiveContainer>
              ) : null}
            </div>
          </section>

          <div className="grid gap-6 lg:grid-cols-2">
            <section className="card">
              <div className="label mb-3">Agents</div>
              <ul className="divide-y divide-slate-100">
                {d.agents.map((a) => {
                  const h = stats.data?.agents.find((x) => x.agent === a.name);
                  const running = jobs.data?.[a.name]?.running;
                  return (
                    <li key={a.name} className="flex items-start gap-3 py-2.5">
                      {running ? <Loader2 className="mt-0.5 h-4 w-4 animate-spin text-indigo-500" /> : !a.last ? <span className="mt-0.5 h-4 w-4 rounded-full border-2 border-slate-300" /> : a.last.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 text-emerald-500" /> : <XCircle className="mt-0.5 h-4 w-4 text-rose-500" />}
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium">{AGENT_LABEL[a.name] || a.name}</span>
                          <span className="text-xs text-slate-500">{a.last ? <Ago value={a.last.started_at} /> : "never run"}</span>
                        </div>
                        {a.last && <div className="truncate text-sm text-slate-600" title={a.last.summary}>{a.last.summary}</div>}
                        {h && (
                          <div className="mt-1 flex items-center gap-2 text-xs text-slate-500">
                            <div className="h-1.5 w-24 overflow-hidden rounded-full bg-rose-200">
                              <div className="h-full bg-emerald-500" style={{ width: `${(h.ok / Math.max(1, h.ok + h.failed)) * 100}%` }} />
                            </div>
                            {h.ok}/{h.ok + h.failed} ok this week{h.avg_seconds ? ` · ~${Math.round(h.avg_seconds)}s per run` : ""}
                          </div>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </section>

            <section className="card space-y-4">
              <div>
                <div className="label mb-3">Output vs targets</div>
                {Object.entries(d.quota).map(([key, q]) => (
                  <div key={key} className="mb-2">
                    <div className="flex justify-between text-sm">
                      <span className="flex items-center gap-1.5"><Format value={q.format} /> <ChannelBadge slug={key.slice(q.format.length + 1)} /></span>
                      <span>{q.done} / {q.target} per {q.period}</span>
                    </div>
                    <div className="mt-1 h-2 rounded-full bg-slate-100">
                      <div className="h-2 rounded-full bg-indigo-500" style={{ width: `${Math.min(100, (q.done / Math.max(q.target, 1)) * 100)}%` }} />
                    </div>
                  </div>
                ))}
              </div>
              <div>
                <div className="label mb-2">Latest activity</div>
                <EventList events={d.events.slice(0, 8)} />
              </div>
            </section>
          </div>
        </div>
      )}
    </Loading>
  );
}

function NeedsYou({ items }) {
  const action = useAction();
  const waiting = items.filter((v) => v.status === "awaiting_approval");
  const problems = items.filter((v) => v.status !== "awaiting_approval");
  if (!items.length) return null;
  return (
    <section className="card border-amber-200">
      <div className="label mb-3 flex items-center gap-2"><AlertTriangle className="h-4 w-4 text-amber-500" /> Needs you</div>
      {waiting.length > 0 && (
        <div className="mb-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {waiting.map((v) => (
            <div key={v.id} className="flex gap-3 rounded-lg border border-slate-200 p-3">
              <Link to={`/content/${v.id}`} className="shrink-0">
                {v.thumbnail ? <img src={fileUrl(v.thumbnail)} alt="" className="h-24 w-16 rounded object-cover" /> : <div className="h-24 w-16 rounded bg-slate-100" />}
              </Link>
              <div className="min-w-0 flex-1">
                <div className="mb-1 flex items-center gap-1.5"><Format value={v.format} /> <ChannelBadge slug={v.channel} /></div>
                <Link to={`/content/${v.id}`} className="line-clamp-2 text-sm font-medium hover:text-indigo-600">{v.title}</Link>
                <div className="mt-2 flex gap-1.5">
                  <button className="btn-primary px-2 py-1 text-xs" onClick={() => action.mutate(`/content/${v.id}/approve`)}><Check className="h-3 w-3" /> {v.format === "community" ? "Posted" : "Approve"}</button>
                  <RejectButton id={v.id} small />
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
      {problems.length > 0 && (
        <ul className="divide-y divide-slate-100">
          {problems.map((v) => (
            <li key={v.id} className="flex flex-wrap items-center gap-3 py-2">
              <Status value={v.status} /> <Format value={v.format} /> <ChannelBadge slug={v.channel} />
              <Link to={`/content/${v.id}`} className="font-medium hover:text-indigo-600"><span className="text-slate-400">#{v.id}</span> {v.title}</Link>
              <button className="btn-ghost ml-auto px-2 py-1 text-xs" onClick={() => action.mutate(`/content/${v.id}/retry`)}>Retry</button>
              {v.error && <span className="w-full truncate text-xs text-rose-600" title={v.error}>{v.error}</span>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function InProduction() {
  const q = useApi("/production", { refetchInterval: 5000 });
  const items = (q.data?.items || []).filter((i) => i.current !== "approval");
  if (!items.length) return null;
  return (
    <section className="space-y-3">
      <div className="flex items-center justify-between">
        <div className="label">In production · live</div>
        <Link to="/production" className="text-sm text-indigo-600 hover:underline">Production line →</Link>
      </div>
      <div className="grid gap-3 xl:grid-cols-2">{items.slice(0, 4).map((i) => <ProductionCard key={i.id} item={i} compact />)}</div>
    </section>
  );
}

function Stat({ label, value, tone }) {
  const tones = { amber: "border-amber-300 bg-amber-50", emerald: "border-emerald-200 bg-emerald-50" };
  return (
    <div className={`card ${tones[tone] || ""}`}>
      <div className="label">{label}</div>
      <div className="mt-1 text-3xl font-bold">{value}</div>
    </div>
  );
}

export function EventList({ events, showVideo = true }) {
  if (!events.length) return <Empty>No activity yet — run a cycle.</Empty>;
  return (
    <ol className="space-y-2">
      {events.map((e) => (
        <li key={e.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
          <span className="w-16 shrink-0 text-xs text-slate-500"><Ago value={e.at} /></span>
          <Status value={e.status} />
          {showVideo && <Link to={`/content/${e.video_id}`} className="text-indigo-600 hover:underline">#{e.video_id}</Link>}
          <span className="text-slate-500">by {e.actor}</span>
          {e.note && <span className="line-clamp-2 min-w-[12rem] flex-1 break-words text-slate-600" title={e.note}>{e.note}</span>}
        </li>
      ))}
    </ol>
  );
}

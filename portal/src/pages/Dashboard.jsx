import { Link } from "react-router-dom";
import { AlertTriangle, CheckCircle2, Loader2, Play, XCircle } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Ago, ContentLink, Empty, Format, Loading, STATUSES, Status } from "../components/ui.jsx";

const AGENT_LABEL = {
  identification: "Identification",
  planning: "Planning",
  post_maker: "Post Maker",
  content_verify: "Content Verify",
  uploader: "Uploader",
};

export default function Dashboard() {
  const q = useApi("/overview");
  const action = useAction();
  return (
    <Loading q={q}>
      {(d) => (
        <div className="space-y-6">
          <header className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-2xl font-bold">Dashboard</h1>
              <p className="text-sm text-slate-500">
                {d.settings.niche} · brain: {d.settings.model} · channel: {d.settings.account}
              </p>
            </div>
            <button className="btn-primary" disabled={d.cycle.running || action.isPending} onClick={() => action.mutate("/cycle")}>
              {d.cycle.running ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              {d.cycle.running ? "Cycle running…" : "Run a cycle now"}
            </button>
          </header>
          {d.cycle.error && <div className="card border-rose-200 text-sm text-rose-700">Last cycle: {d.cycle.error}</div>}

          <section className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Stat label="Published" value={d.published} />
            <Stat label="Need you" value={d.needs_you.length} tone={d.needs_you.length ? "amber" : undefined} />
            <Stat label="Trending videos tracked" value={d.library.trends} />
            <Stat label="Unused topic ideas" value={d.library.ideas} />
          </section>

          <section className="card">
            <div className="label mb-3">Pipeline</div>
            <div className="flex flex-wrap gap-2">
              {STATUSES.map((s) => (
                <Link key={s} to={`/content?status=${s}`} className="flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 hover:border-indigo-300">
                  <Status value={s} />
                  <span className="text-lg font-semibold">{d.counts[s] || 0}</span>
                </Link>
              ))}
            </div>
          </section>

          <div className="grid gap-6 lg:grid-cols-2">
            <section className="card">
              <div className="label mb-3">Agents</div>
              <ul className="divide-y divide-slate-100">
                {d.agents.map((a) => (
                  <li key={a.name} className="flex items-start gap-3 py-2.5">
                    {!a.last ? <span className="mt-0.5 h-4 w-4 rounded-full border-2 border-slate-300" /> : a.last.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 text-emerald-500" /> : <XCircle className="mt-0.5 h-4 w-4 text-rose-500" />}
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium">{AGENT_LABEL[a.name] || a.name}</span>
                        <span className="text-xs text-slate-500">{a.last ? <Ago value={a.last.started_at} /> : "never run"}</span>
                      </div>
                      {a.last && <div className="truncate text-sm text-slate-600" title={a.last.summary}>{a.last.summary}</div>}
                      {a.failures_24h > 0 && <div className="text-xs text-rose-600">{a.failures_24h} failure(s) in 24 h</div>}
                    </div>
                  </li>
                ))}
              </ul>
            </section>

            <section className="card space-y-4">
              <div>
                <div className="label mb-3">Output vs targets</div>
                {Object.entries(d.quota).map(([fmt, q]) => (
                  <div key={fmt} className="mb-2">
                    <div className="flex justify-between text-sm">
                      <Format value={fmt} />
                      <span>{q.done} / {q.target} per {q.period}</span>
                    </div>
                    <div className="mt-1 h-2 rounded-full bg-slate-100">
                      <div className="h-2 rounded-full bg-indigo-500" style={{ width: `${Math.min(100, (q.done / Math.max(q.target, 1)) * 100)}%` }} />
                    </div>
                  </div>
                ))}
              </div>
              <div>
                <div className="label mb-2">Digital twin</div>
                <div className="text-sm">
                  Voice reference: {d.twin.voice ? "✅ ready" : "❌ not ingested"} · Face loops: {d.twin.face_loops}
                </div>
                {!d.twin.voice && <div className="mt-1 text-xs text-amber-700">Record 5–10 seed videos into seeds/ and run <code>twin ingest</code>.</div>}
              </div>
            </section>
          </div>

          <section className="card">
            <div className="label mb-3 flex items-center gap-2"><AlertTriangle className="h-4 w-4 text-amber-500" /> Needs you</div>
            {d.needs_you.length === 0 ? (
              <Empty>Nothing waiting on you.</Empty>
            ) : (
              <ul className="divide-y divide-slate-100">
                {d.needs_you.map((v) => (
                  <li key={v.id} className="flex flex-wrap items-center gap-3 py-2.5">
                    <Status value={v.status} />
                    <Format value={v.format} />
                    <ContentLink item={v} />
                    {v.error && <span className="w-full truncate text-xs text-rose-600" title={v.error}>{v.error}</span>}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="card">
            <div className="label mb-3">Latest activity</div>
            <EventList events={d.events} />
          </section>
        </div>
      )}
    </Loading>
  );
}

function Stat({ label, value, tone }) {
  return (
    <div className={`card ${tone === "amber" ? "border-amber-300 bg-amber-50" : ""}`}>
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
          {e.note && <span className="min-w-0 flex-1 truncate text-slate-600" title={e.note}>{e.note}</span>}
        </li>
      ))}
    </ol>
  );
}

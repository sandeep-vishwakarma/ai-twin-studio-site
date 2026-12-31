import { CheckCircle2, XCircle } from "lucide-react";
import { useApi } from "../api.js";
import { Ago, Empty, Loading, asDate } from "../components/ui.jsx";
import { EventList } from "./Dashboard.jsx";
import { useUrlState } from "../components/nav.jsx";

const AGENTS = ["", "identification", "planning", "post_maker", "content_verify", "uploader"];

export default function ActivityPage() {
  const [agent, setAgent] = useUrlState("agent");
  const runs = useApi(`/runs?limit=200${agent ? `&agent=${agent}` : ""}`);
  const events = useApi("/events?limit=300");
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Agents &amp; history</h1>
      <div className="grid gap-6 xl:grid-cols-2">
        <section className="card">
          <div className="mb-3 flex items-center justify-between">
            <div className="label">Agent runs</div>
            <select className="input" value={agent} onChange={(e) => setAgent(e.target.value)}>
              {AGENTS.map((a) => <option key={a} value={a}>{a || "All agents"}</option>)}
            </select>
          </div>
          <Loading q={runs}>
            {(items) =>
              items.length === 0 ? <Empty>No agent has run yet.</Empty> : (
                <ul className="divide-y divide-slate-100">
                  {items.map((r) => {
                    const secs = r.finished_at ? Math.round((asDate(r.finished_at) - asDate(r.started_at)) / 1000) : null;
                    // no finish time and started over 2 h ago: the process was stopped, it isn't still running
                    const stale = !r.finished_at && Date.now() - asDate(r.started_at) > 2 * 3600e3;
                    return (
                      <li key={r.id} className="flex gap-3 py-2.5 text-sm">
                        {r.finished_at ? (r.ok ? <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" /> : <XCircle className="h-4 w-4 shrink-0 text-rose-500" />) : stale ? <span className="h-4 w-4 shrink-0 rounded-full bg-slate-300" /> : <span className="h-4 w-4 shrink-0 animate-pulse rounded-full bg-indigo-400" />}
                        <div className="min-w-0 flex-1">
                          <div className="flex justify-between gap-2">
                            <span className="font-medium">{r.agent}</span>
                            <span className="text-xs text-slate-500"><Ago value={r.started_at} />{secs !== null && ` · ${secs}s`}</span>
                          </div>
                          <div className="whitespace-pre-line text-slate-600">{r.summary || (r.finished_at ? "" : stale ? "interrupted (stopped before it finished)" : "running…")}</div>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )
            }
          </Loading>
        </section>
        <section className="card">
          <div className="label mb-3">Every status change</div>
          <Loading q={events}>{(items) => <EventList events={items} />}</Loading>
        </section>
      </div>
    </div>
  );
}

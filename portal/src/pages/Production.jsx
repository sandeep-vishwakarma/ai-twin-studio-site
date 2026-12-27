import { useState } from "react";
import { Factory, Play, Timer } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Empty, Loading } from "../components/ui.jsx";
import { clock, duration, fromNow, ProductionCard } from "../components/production.jsx";
import { ChannelPicker } from "../components/channels.jsx";
import { useGlobalChannel } from "../components/shell.jsx";

const STEP_LABEL = { writing: "Write", verifying: "Verify", voicing: "Voice", rendering: "Render", sending: "To your phone", uploading: "Upload" };

export default function Production() {
  const q = useApi("/production", { refetchInterval: 4000 });
  const action = useAction();
  const [filter, setFilter] = useState("");
  const [channel, setChannel] = useGlobalChannel();
  return (
    <Loading q={q}>
      {(d) => {
        const items = d.items.filter((i) => (!filter || i.format === filter) && (!channel || i.channel === channel));
        const working = d.items.filter((i) => i.live);
        const waiting = d.items.filter((i) => i.current === "approval");
        return (
          <div className="space-y-6">
            <header className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h1 className="flex items-center gap-2 text-2xl font-bold"><Factory className="h-6 w-6 text-indigo-500" /> Production line</h1>
                <p className="text-sm text-slate-500">
                  Every video in progress, live. Times are learned from how long each step actually takes on your Mac.
                </p>
              </div>
              <button className="btn-primary" disabled={action.isPending} onClick={() => action.mutate("/agents/post_maker/run")}>
                <Play className="h-4 w-4" /> Work on it now
              </button>
            </header>

            <section className="grid grid-cols-2 gap-4 lg:grid-cols-4">
              <Kpi label="In production" value={d.items.length - waiting.length} />
              <Kpi label="Working right now" value={working.length} tone={working.length ? "indigo" : undefined} />
              <Kpi label="Waiting for your approval" value={waiting.length} tone={waiting.length ? "amber" : undefined} />
              <Kpi
                label="Next autopilot cycle"
                value={d.next_cycle_at ? clock(d.next_cycle_at) : "—"}
                sub={d.next_cycle_at ? fromNow(d.next_cycle_at) : "autopilot paused?"}
              />
            </section>

            <div className="flex flex-wrap gap-2">
              <ChannelPicker value={channel} onChange={setChannel} />
              {[["", "All"], ["short", "Shorts"], ["long", "Long videos"], ["community", "Community"]].map(([v, l]) => (
                <button key={v} className={`rounded-full px-3 py-1 text-sm ${filter === v ? "bg-slate-800 text-white" : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50"}`} onClick={() => setFilter(v)}>
                  {l}
                </button>
              ))}
            </div>

            {items.length === 0 ? (
              <Empty>Nothing in production right now. Planning starts new videos on the next autopilot cycle (or run a cycle from the Control room).</Empty>
            ) : (
              <div className="space-y-3">{items.map((i) => <ProductionCard key={i.id} item={i} />)}</div>
            )}

            <section className="card">
              <div className="label mb-3 flex items-center gap-2"><Timer className="h-4 w-4" /> Typical time per step on your Mac</div>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="label text-left">
                      <th className="py-2 pr-4">Format</th>
                      {Object.keys(STEP_LABEL).map((k) => <th key={k} className="py-2 pr-4">{STEP_LABEL[k]}</th>)}
                      <th className="py-2">Total (excl. approval)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {Object.entries(d.durations).map(([fmt, steps]) => (
                      <tr key={fmt}>
                        <td className="py-2 pr-4 font-medium capitalize">{fmt}</td>
                        {Object.keys(STEP_LABEL).map((k) => <td key={k} className="py-2 pr-4 text-slate-600">{steps[k] != null ? duration(steps[k]) : "—"}</td>)}
                        <td className="py-2 font-medium">{duration(Object.values(steps).reduce((a, b) => a + b, 0))}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-2 text-xs text-slate-500">Medians of recent runs, including waits for the next autopilot cycle; defaults until there's history.</p>
            </section>
          </div>
        );
      }}
    </Loading>
  );
}

function Kpi({ label, value, sub, tone }) {
  const tones = { indigo: "border-indigo-200 bg-indigo-50", amber: "border-amber-300 bg-amber-50" };
  return (
    <div className={`card ${tones[tone] || ""}`}>
      <div className="label">{label}</div>
      <div className="mt-1 text-3xl font-bold">{value}</div>
      {sub && <div className="text-xs text-slate-500">{sub}</div>}
    </div>
  );
}

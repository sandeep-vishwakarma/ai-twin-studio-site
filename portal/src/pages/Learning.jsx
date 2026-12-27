import { Brain, ExternalLink, GraduationCap, Lightbulb, RotateCcw, Sparkles } from "lucide-react";
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useAction, useApi } from "../api.js";
import { Empty, Loading, tooltipProps } from "../components/ui.jsx";
import { ChannelBadge } from "../components/channels.jsx";

export default function Learning() {
  const q = useApi("/learning", { refetchInterval: 15000 });
  const jobs = useApi("/jobs", { refetchInterval: 4000 });
  const action = useAction();
  return (
    <Loading q={q}>
      {(d) => {
        const ft = d.finetune;
        const pct = Math.min(100, Math.round((ft.examples / ft.needed) * 100));
        const training = jobs.data?.finetune?.running;
        return (
          <div className="space-y-6">
            <div>
              <h1 className="flex items-center gap-2 text-2xl font-bold"><Brain className="h-6 w-6 text-indigo-500" /> Learning</h1>
              <p className="text-sm text-slate-500">Every approval, rejection reason, failed check and view count makes the next videos better.</p>
            </div>

            <section className="card space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="label flex items-center gap-2"><GraduationCap className="h-4 w-4" /> Fine-tuned writer (LoRA on your approved scripts)</div>
                <div className="flex gap-2">
                  {ft.active_adapter && <button className="btn-ghost" onClick={() => action.mutate("/learning/use-base")}><RotateCcw className="h-4 w-4" /> Use base model</button>}
                  <button className="btn-primary" disabled={!ft.ready || training || action.isPending} onClick={() => action.mutate("/learning/train")}>
                    <Sparkles className="h-4 w-4" /> {training ? "Training…" : "Train now"}
                  </button>
                </div>
              </div>
              <div>
                <div className="flex justify-between text-sm">
                  <span>Training examples from videos you approved</span>
                  <span className="font-semibold">{ft.examples} / {ft.needed}</span>
                </div>
                <div className="mt-1 h-2.5 rounded-full bg-slate-100"><div className="h-full rounded-full bg-indigo-500" style={{ width: `${pct}%` }} /></div>
                <p className="mt-1 text-xs text-slate-500">
                  {ft.ready
                    ? "Enough data — autopilot retrains at most every 3 days when 20+ new examples arrive, and only switches if the tuned model scores higher."
                    : `Fine-tuning starts automatically at ${ft.needed}. Until then the writer learns from the examples and lessons below.`}
                </p>
              </div>
              <div className="text-sm">Writing with: <b>{ft.active_adapter ? `your fine-tuned model (${ft.active_adapter.split("/").slice(-2, -1)[0]})` : "base model (Ollama)"}</b></div>
              {ft.history.length > 0 && (
                <table className="w-full text-sm">
                  <thead><tr className="label text-left"><th className="py-1">Version</th><th>Examples</th><th>Base score</th><th>Tuned score</th><th>Result</th></tr></thead>
                  <tbody>{ft.history.map((h) => (
                    <tr key={h.version} className="border-t border-slate-100"><td className="py-1.5">{h.version}</td><td>{h.examples}</td><td>{h.base_score.toFixed(2)}</td><td>{h.tuned_score.toFixed(2)}</td>
                      <td>{h.promoted ? <span className="text-emerald-700">promoted ✅</span> : <span className="text-slate-500">kept current</span>}</td></tr>
                  ))}</tbody>
                </table>
              )}
            </section>

            <div className="grid gap-6 lg:grid-cols-2">
              <section className="card">
                <div className="label mb-3 flex items-center gap-2"><Lightbulb className="h-4 w-4 text-amber-500" /> Lessons the writer follows now</div>
                {Object.entries(d.lessons).map(([code, ls]) => (
                  <div key={code} className="mb-3">
                    <div className="mb-1 text-xs font-semibold uppercase text-slate-500">{code}</div>
                    {ls.length ? <ul className="list-disc space-y-1 pl-5 text-sm">{ls.map((l) => <li key={l}>{l}</li>)}</ul> : <p className="text-sm text-slate-400">No recurring problems yet.</p>}
                  </div>
                ))}
              </section>
              <section className="card">
                <div className="label mb-3">Why videos were rejected</div>
                {d.reject_reasons.length ? (
                  <div className="h-56">
                    <ResponsiveContainer>
                      <BarChart data={d.reject_reasons} layout="vertical" margin={{ left: 40 }}>
                        <XAxis type="number" allowDecimals={false} fontSize={11} />
                        <YAxis type="category" dataKey="reason" width={140} fontSize={11} />
                        <Tooltip {...tooltipProps} />
                        <Bar dataKey="count" fill="#f43f5e" radius={[0, 4, 4, 0]} isAnimationActive={false} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                ) : <Empty>No rejections yet. When you reject, pick a reason — it becomes a lesson.</Empty>}
              </section>
            </div>

            <section className="card">
              <div className="label mb-3">How your uploads are doing (refreshed every 6 h)</div>
              {d.performance.length ? (
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead><tr className="label text-left"><th className="py-2">Video</th><th>Format</th><th className="text-right">Views</th><th className="text-right">Likes</th><th className="text-right">Comments</th><th className="text-right">Score</th></tr></thead>
                    <tbody className="divide-y divide-slate-100">
                      {d.performance.map((r) => (
                        <tr key={r.id}>
                          <td className="max-w-md py-2">
                            {r.url ? <a href={r.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:text-indigo-600">{r.title} <ExternalLink className="h-3 w-3" /></a> : r.title}
                          </td>
                          <td className="uppercase text-slate-500">{r.format} · <ChannelBadge slug={r.channel} /></td>
                          <td className="text-right">{r.views ?? "—"}</td><td className="text-right">{r.likes ?? "—"}</td><td className="text-right">{r.comments ?? "—"}</td>
                          <td className="text-right font-semibold">{r.score ?? "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p className="mt-2 text-xs text-slate-500">Score = views per day, boosted by likes and comments. Top scripts become the examples below; topics like them get boosted in the library.</p>
                </div>
              ) : <Empty>Nothing published yet.</Empty>}
            </section>

            <section className="card">
              <div className="label mb-3">Examples the writer is shown right now</div>
              {Object.entries(d.examples).filter(([, ex]) => ex.length).length === 0 ? (
                <Empty>None yet — your approved videos become examples automatically.</Empty>
              ) : (
                <div className="space-y-3 text-sm">
                  {Object.entries(d.examples).map(([key, ex]) => ex.map((e, i) => (
                    <div key={key + i} className="rounded-lg bg-slate-50 p-3"><span className="mr-2 text-xs font-semibold uppercase text-slate-500">{key.replace("_", " · ")}</span>{e.slice(0, 400)}…</div>
                  )))}
                </div>
              )}
            </section>
          </div>
        );
      }}
    </Loading>
  );
}

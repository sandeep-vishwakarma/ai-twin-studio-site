import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Loader2, Pause, Play, XCircle } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Ago, Loading } from "../components/ui.jsx";

const AGENTS = [
  { name: "cycle", label: "Full cycle", what: "Everything below, in order (what autopilot does every 30 min)" },
  { name: "identification", label: "Identification", what: "Scan YouTube trends → new topic ideas (~1,000 API units)" },
  { name: "planning", label: "Planning", what: "Pick top ideas to meet today's / this week's targets" },
  { name: "post_maker", label: "Post Maker", what: "Write scripts, voice verified ones, render videos" },
  { name: "content_verify", label: "Content Verify", what: "Safety & legal check of newly written scripts" },
  { name: "uploader", label: "Uploader", what: "Upload what you approved" },
];
const LOGS = ["manager", "approvals", "portal-actions", "portal"];

export default function Control() {
  const jobs = useApi("/jobs", { refetchInterval: 3000 });
  const pilot = useApi("/autopilot", { refetchInterval: 5000 });
  const health = useApi("/health", { refetchInterval: 15000 });
  const action = useAction();
  const paused = pilot.data?.manager === "not installed";

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Control room</h1>

      <div className="grid gap-6 lg:grid-cols-2">
        <section className="card space-y-3">
          <div className="flex items-center justify-between">
            <div className="label">Autopilot</div>
            <button
              className={paused ? "btn-primary" : "btn-ghost"}
              disabled={action.isPending}
              onClick={() => action.mutate(`/autopilot/${paused ? "resume" : "pause"}`)}
            >
              {paused ? <Play className="h-4 w-4" /> : <Pause className="h-4 w-4" />} {paused ? "Resume" : "Pause"}
            </button>
          </div>
          <Loading q={pilot}>
            {(p) => (
              <ul className="space-y-1 text-sm">
                {Object.entries(p).map(([job, state]) => (
                  <li key={job} className="flex justify-between">
                    <span className="font-medium">{{ manager: "Manager cycle (30 min)", approvals: "Approvals (1 min)", portal: "Portal" }[job] || job}</span>
                    <span className={state === "not installed" ? "text-slate-400" : state === "running" ? "text-indigo-600" : "text-emerald-700"}>{state}</span>
                  </li>
                ))}
              </ul>
            )}
          </Loading>
          <p className="text-xs text-slate-500">Pausing stops new work; the portal keeps running. Nothing is uploaded without your approval either way.</p>
        </section>

        <section className="card">
          <div className="label mb-3">System health</div>
          <Loading q={health}>
            {(checks) => (
              <ul className="space-y-1.5 text-sm">
                {checks.map((c) => (
                  <li key={c.name} className="flex items-start gap-2">
                    {c.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 text-emerald-500" /> : <XCircle className="mt-0.5 h-4 w-4 text-rose-500" />}
                    <span className="font-medium">{c.name}</span>
                    <span className="text-slate-500">— {c.detail}</span>
                  </li>
                ))}
              </ul>
            )}
          </Loading>
        </section>
      </div>

      <section className="card">
        <div className="label mb-3">Run an agent now</div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {AGENTS.map((a) => {
            const job = jobs.data?.[a.name];
            return (
              <div key={a.name} className="flex flex-col rounded-lg border border-slate-200 p-3">
                <div className="flex items-center justify-between">
                  <span className="font-medium">{a.label}</span>
                  {job?.running ? (
                    <span className="flex items-center gap-1 text-xs text-indigo-600"><Loader2 className="h-3 w-3 animate-spin" /> running</span>
                  ) : job ? (
                    <span className={`text-xs ${job.exit === 0 ? "text-emerald-700" : "text-rose-600"}`}>{job.exit === 0 ? "done" : `exit ${job.exit}`} · <Ago value={job.started} /></span>
                  ) : null}
                </div>
                <p className="mb-3 mt-1 flex-1 text-xs text-slate-500">{a.what}</p>
                <button className="btn-ghost self-start" disabled={job?.running || action.isPending} onClick={() => action.mutate(`/agents/${a.name}/run`)}>
                  <Play className="h-3.5 w-3.5" /> Run
                </button>
              </div>
            );
          })}
        </div>
        <p className="mt-3 text-xs text-slate-500">Each run is its own process (models are unloaded afterwards). Output appears in the “portal-actions” log below.</p>
      </section>

      <LogViewer />
    </div>
  );
}

function LogViewer() {
  const [name, setName] = useState("manager");
  const q = useApi(`/logs/${name}?lines=300`, { refetchInterval: 4000 });
  const box = useRef(null);
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [q.data]);
  return (
    <section className="card">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="label">Logs</div>
        <div className="flex gap-1">
          {LOGS.map((l) => (
            <button key={l} className={`rounded px-2.5 py-1 text-xs ${l === name ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"}`} onClick={() => setName(l)}>
              {l}
            </button>
          ))}
        </div>
      </div>
      <pre ref={box} className="h-80 overflow-auto rounded-lg bg-slate-950 p-3 text-xs leading-relaxed text-slate-200">
        {q.data?.lines?.length ? q.data.lines.join("\n") : "No log yet."}
      </pre>
    </section>
  );
}

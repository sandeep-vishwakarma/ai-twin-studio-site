import { useState } from "react";
import { useApi } from "../api.js";
import { Ago, Empty, Format, Loading, Status } from "../components/ui.jsx";

export default function Library() {
  const [status, setStatus] = useState("");
  const [text, setText] = useState("");
  const params = new URLSearchParams(Object.entries({ status, q: text }).filter(([, v]) => v)).toString();
  const q = useApi(`/topics?${params}`);
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-bold">Topic library</h1>
        <p className="text-sm text-slate-500">Original ideas built from trends. The Planning agent picks the highest-scoring unused ones.</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <input className="input w-64" placeholder="Search" value={text} onChange={(e) => setText(e.target.value)} />
        <select className="input" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All</option>
          <option value="idea">Unused ideas</option>
          <option value="planned">Used</option>
          <option value="skipped">Skipped</option>
        </select>
      </div>
      <Loading q={q}>
        {(topics) =>
          topics.length === 0 ? (
            <Empty>The library is empty — the Identification agent fills it from YouTube trends.</Empty>
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {topics.map((t) => (
                <div key={t.id} className="card">
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2"><Format value={t.format} /> <Status value={t.status} /></div>
                    <span className="text-sm font-semibold">score {t.score.toFixed(2)}</span>
                  </div>
                  <div className="font-medium">{t.title}</div>
                  {t.angle && <p className="text-sm text-slate-600">{t.angle}</p>}
                  {t.why_trending && <p className="mt-1 text-xs text-slate-500">📈 {t.why_trending}</p>}
                  <div className="mt-2 text-xs text-slate-400">added <Ago value={t.created_at} /> · {t.sources.length} source video(s)</div>
                </div>
              ))}
            </div>
          )
        }
      </Loading>
    </div>
  );
}

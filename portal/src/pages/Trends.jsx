import { useState } from "react";
import { ExternalLink } from "lucide-react";
import { useApi } from "../api.js";
import { Ago, Empty, Loading } from "../components/ui.jsx";

export default function Trends() {
  const [kind, setKind] = useState("");
  const q = useApi(`/trends?limit=200${kind ? `&shorts=${kind === "short"}` : ""}`, { refetchInterval: 30000 });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Trending on YouTube</h1>
          <p className="text-sm text-slate-500">What the Identification agent found, ranked by momentum (views per hour × engagement).</p>
        </div>
        <select className="input" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">Shorts &amp; videos</option>
          <option value="short">Shorts only</option>
          <option value="long">Videos only</option>
        </select>
      </div>
      <Loading q={q}>
        {(items) =>
          items.length === 0 ? (
            <Empty>No trends yet. Add YOUTUBE_API_KEY to .env and run a cycle.</Empty>
          ) : (
            <div className="card overflow-x-auto p-0">
              <table className="w-full text-sm">
                <thead className="border-b bg-slate-50 text-left">
                  <tr className="label">
                    <th className="p-3">Score</th><th className="p-3">Video</th><th className="p-3">Type</th>
                    <th className="p-3 text-right">Views</th><th className="p-3 text-right">Views/h</th><th className="p-3 text-right">Engagement</th>
                    <th className="p-3">Published</th><th className="p-3">Used</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {items.map((t) => (
                    <tr key={t.yt_id} className="hover:bg-slate-50">
                      <td className="p-3 font-semibold">{t.score.toFixed(2)}</td>
                      <td className="max-w-md p-3">
                        <a href={`https://youtube.com/watch?v=${t.yt_id}`} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium hover:text-indigo-600">
                          {t.title} <ExternalLink className="h-3 w-3 shrink-0" />
                        </a>
                        <div className="text-xs text-slate-500">{t.channel_title} · {t.source}</div>
                      </td>
                      <td className="p-3">{t.is_short ? "Short" : `${Math.round(t.duration_s / 60)} min`}</td>
                      <td className="p-3 text-right">{t.views.toLocaleString()}</td>
                      <td className="p-3 text-right">{Math.round(t.views_per_hour).toLocaleString()}</td>
                      <td className="p-3 text-right">{(t.engagement * 100).toFixed(1)}%</td>
                      <td className="p-3 text-slate-600"><Ago value={t.published_at} /></td>
                      <td className="p-3">{t.analysed_at ? "✓" : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        }
      </Loading>
    </div>
  );
}

import { ExternalLink, Loader2, RefreshCw } from "lucide-react";
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useAction, useApi } from "../api.js";
import { Ago, Empty, Loading, tooltipProps } from "../components/ui.jsx";
import { useChannels } from "../components/channels.jsx";
import { useUrlState } from "../components/nav.jsx";

export default function Trends() {
  const [kind, setKind] = useUrlState("kind");
  const [source, setSource] = useUrlState("source");
  const q = useApi(`/trends?limit=300${kind ? `&shorts=${kind === "short"}` : ""}`, { refetchInterval: 30000 });
  const stats = useApi("/stats", { refetchInterval: 60000 });
  const jobs = useApi("/jobs", { refetchInterval: 3000 });
  const action = useAction();
  const scanning = jobs.data?.identification?.running;
  const channels = useChannels();
  const matches = (t) =>
    !source ||
    (source === "IN" ? t.source.includes(":IN:") : source === "chart" ? t.source.startsWith("chart:") : t.source.startsWith(`search:${source}:`));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Trending on YouTube</h1>
          <p className="text-sm text-slate-500">What the Identification agent found, ranked by momentum (views per hour, boosted by engagement).</p>
        </div>
        <button className="btn-primary" disabled={scanning || action.isPending} onClick={() => action.mutate("/agents/identification/run")}>
          {scanning ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} {scanning ? "Scanning…" : "Scan now"}
        </button>
      </div>

      {stats.data?.trend_tags?.length > 0 && (
        <section className="card">
          <div className="label mb-2">Hottest tags right now (weighted by momentum)</div>
          <div className="h-56">
            <ResponsiveContainer>
              <BarChart data={stats.data.trend_tags} layout="vertical" margin={{ left: 30 }}>
                <XAxis type="number" hide />
                <YAxis type="category" dataKey="tag" width={120} fontSize={11} />
                <Tooltip {...tooltipProps} />
                <Bar dataKey="weight" fill="#f97316" radius={[0, 4, 4, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </section>
      )}

      <div className="flex flex-wrap gap-2">
        <select className="input" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">Shorts &amp; videos</option>
          <option value="short">Shorts only</option>
          <option value="long">Videos only</option>
        </select>
        <select className="input" value={source} onChange={(e) => setSource(e.target.value)}>
          <option value="">All sources</option>
          {channels.map((c) => <option key={c.slug} value={c.slug}>{c.name} — niche searches</option>)}
          <option value="IN">India chart</option>
          <option value="chart">All charts</option>
        </select>
      </div>
      <Loading q={q}>
        {(all) => {
          const items = all.filter(matches);
          return items.length === 0 ? (
            <Empty>No trends match. Run a scan (needs YOUTUBE_API_KEY).</Empty>
          ) : (
            <div className="card overflow-x-auto p-0">
              <table className="w-full text-sm">
                <thead className="border-b bg-slate-50 text-left">
                  <tr className="label">
                    <th className="p-3">Score</th><th className="p-3">Video</th><th className="p-3">Type</th>
                    <th className="p-3 text-right">Views</th><th className="p-3 text-right">Views/h</th><th className="p-3 text-right">Engagement</th>
                    <th className="p-3">Published</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {items.slice(0, 150).map((t) => (
                    <tr key={t.yt_id} className="hover:bg-slate-50">
                      <td className="p-3">
                        <div className="flex items-center gap-2">
                          <div className="h-1.5 w-12 rounded-full bg-slate-100"><div className="h-full rounded-full bg-orange-400" style={{ width: `${Math.min(100, (t.score / 7) * 100)}%` }} /></div>
                          <span className="font-semibold">{t.score.toFixed(2)}</span>
                        </div>
                      </td>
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
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }}
      </Loading>
    </div>
  );
}

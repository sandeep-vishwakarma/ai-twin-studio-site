import { useState } from "react";
import { Link } from "react-router-dom";
import { ExternalLink, Eye, Heart, MessageCircle, RefreshCw, Trophy } from "lucide-react";
import { fileUrl, useAction, useApi } from "../api.js";
import { Ago, Empty, Format } from "./ui.jsx";
import { ChannelBadge } from "./channels.jsx";

const n = (x) => Intl.NumberFormat("en", { notation: x >= 10000 ? "compact" : "standard" }).format(x || 0);
const SORTS = [["views", "Views"], ["views_per_day", "Views / day"], ["likes", "Likes"], ["published_at", "Newest"]];

// Every published video with its views — the network's leaderboard (or one channel's, with `channel`).
export function PublishedViews({ channel = "", limit = 0 }) {
  const q = useApi(`/published${channel ? `?channel=${channel}` : ""}`, { refetchInterval: 60000 });
  const jobs = useApi("/jobs", { refetchInterval: 5000 });
  const action = useAction();
  const [sort, setSort] = useState("views");
  const refreshing = jobs.data?.analytics?.running;
  const d = q.data;
  const items = [...(d?.items || [])].sort((a, b) => (sort === "published_at" ? new Date(b.published_at) - new Date(a.published_at) : b[sort] - a[sort]));
  const shown = limit ? items.slice(0, limit) : items;
  const top = Math.max(1, ...items.map((i) => i.views));
  return (
    <section className="card p-0">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-5 py-4">
        <Trophy className="h-5 w-5 text-amber-500" />
        <div className="min-w-0 flex-1">
          <div className="font-semibold">Published videos · views</div>
          <div className="text-xs text-slate-500">
            {d ? <>{n(d.total_views)} views across {items.length} videos · stats from YouTube {d.stats_at ? <Ago value={d.stats_at} /> : "not fetched yet"}</> : "loading…"}
          </div>
        </div>
        <div className="flex rounded-xl border border-slate-200 bg-white p-1 text-xs">
          {SORTS.map(([k, l]) => (
            <button key={k} onClick={() => setSort(k)} className={`rounded-lg px-2.5 py-1 transition ${sort === k ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"}`}>{l}</button>
          ))}
        </div>
        <button className="btn-ghost py-1 text-xs" disabled={refreshing} onClick={() => action.mutate("/agents/analytics/run")} title="Read the latest views, likes and comments from YouTube now (1 API unit per 50 videos)">
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} /> {refreshing ? "Refreshing…" : "Refresh stats now"}
        </button>
      </div>
      {!d ? (
        <div className="space-y-2 p-5">{[...Array(4)].map((_, i) => <div key={i} className="skeleton h-12" />)}</div>
      ) : !items.length ? (
        <div className="p-5"><Empty>Nothing published yet.</Empty></div>
      ) : (
        <ul className="divide-y divide-slate-100">
          {shown.map((v, i) => (
            <li key={v.id} className="group flex items-center gap-3 px-5 py-3 transition hover:bg-slate-50">
              <span className={`w-6 shrink-0 text-center text-sm font-bold tabular-nums ${i < 3 && sort === "views" ? "text-amber-500" : "text-slate-400"}`}>{i + 1}</span>
              <Link to={`/content/${v.id}`} className="relative h-14 w-10 shrink-0 overflow-hidden rounded-lg bg-slate-100">
                {v.thumbnail && <img src={fileUrl(v.thumbnail)} alt="" className="h-full w-full object-cover" />}
              </Link>
              <div className="min-w-0 flex-1">
                <Link to={`/content/${v.id}`} className="line-clamp-1 text-sm font-medium hover:underline">{v.title}</Link>
                <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                  <ChannelBadge slug={v.channel} /> <Format value={v.format} /> <span>uploaded <Ago value={v.published_at} /></span>
                </div>
                <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-100">
                  <div className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-fuchsia-500 transition-all duration-700" style={{ width: `${Math.max(2, (v.views / top) * 100)}%` }} />
                </div>
              </div>
              <div className="hidden w-20 text-right sm:block">
                <div className="flex items-center justify-end gap-1 text-base font-bold tabular-nums"><Eye className="h-4 w-4 text-slate-400" />{n(v.views)}</div>
                <div className="text-[11px] text-slate-500">{n(v.views_per_day)}/day</div>
              </div>
              <div className="flex w-16 flex-col items-end gap-0.5 text-xs text-slate-500 sm:w-24">
                <span className="flex items-center gap-1 font-semibold text-slate-800 sm:hidden"><Eye className="h-3.5 w-3.5" />{n(v.views)}</span>
                <span className="flex items-center gap-1"><Heart className="h-3 w-3" />{n(v.likes)}</span>
                <span className="flex items-center gap-1"><MessageCircle className="h-3 w-3" />{n(v.comments)}</span>
              </div>
              <a href={v.url} target="_blank" rel="noreferrer" className="btn-icon shrink-0" title="Open on YouTube"><ExternalLink className="h-4 w-4" /></a>
            </li>
          ))}
        </ul>
      )}
      {limit > 0 && items.length > limit && <div className="border-t border-slate-100 px-5 py-2.5 text-right text-xs"><Link to="/analytics" className="text-indigo-600 hover:underline">All {items.length} videos →</Link></div>}
    </section>
  );
}

import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ExternalLink, RefreshCw, Users, X } from "lucide-react";
import { useApi } from "../api.js";
import { Ago } from "./ui.jsx";

const nf = new Intl.NumberFormat("en-IN");
const SLOW = { refetchInterval: 10 * 60 * 1000, staleTime: 5 * 60 * 1000 };

/** "👥 1,234 subscribers" for a channel; click to see who they are. */
export function SubscriberCount({ ch, className = "" }) {
  const { data } = useApi("/channels/subscribers", SLOW);
  const [open, setOpen] = useState(false);
  const d = data?.[ch.slug];
  const text = !d ? "…" : d.subscribers != null ? `${nf.format(d.subscribers)} subscribers` : d.error === "not signed in" ? "not signed in" : "count unavailable";
  return (
    <>
      <button type="button" title={d?.error || "See your subscribers"} onClick={(e) => { e.preventDefault(); e.stopPropagation(); setOpen(true); }}
        className={`inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2 py-0.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-100 dark:bg-indigo-500/15 dark:text-indigo-300 ${className}`}>
        <Users className="h-3 w-3" /> {text}
      </button>
      {open && <SubscriberDrawer ch={ch} count={d} onClose={() => setOpen(false)} />}
    </>
  );
}

function SubscriberDrawer({ ch, count, onClose }) {
  const qc = useQueryClient();
  const [refresh, setRefresh] = useState(false);
  const path = `/channels/${ch.slug}/subscribers${refresh ? "?refresh=true" : ""}`;
  const { data, isFetching } = useApi(path, { refetchInterval: false, staleTime: Infinity });
  useEffect(() => {
    const esc = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);
  const people = data?.people || [];
  const reload = () => { setRefresh(true); qc.invalidateQueries({ queryKey: [`/channels/${ch.slug}/subscribers?refresh=true`] }); qc.invalidateQueries({ queryKey: ["/channels/subscribers"] }); };
  return (
    <div className="fixed inset-0 z-[100] flex justify-end bg-slate-900/40 backdrop-blur-[1px]" onClick={onClose}>
      <div className="flex h-full w-full max-w-md flex-col bg-white shadow-2xl dark:bg-[#0f172a]" onClick={(e) => e.stopPropagation()}>
        <div className="flex shrink-0 items-center gap-2 border-b border-slate-200 px-5 py-3 dark:border-slate-700">
          <Users className="h-5 w-5 text-indigo-600" />
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-lg font-bold">{ch.name}</h2>
            <div className="text-xs text-slate-500">
              {count?.subscribers != null ? `${nf.format(count.subscribers)} subscribers${count.hidden ? " (hidden on YouTube)" : ""}` : count?.error || ""}
              {count?.fetched_at && <> · updated <Ago value={count.fetched_at} /></>}
            </div>
          </div>
          <button className="btn-ghost p-2" title="Re-read from YouTube" onClick={reload} disabled={isFetching}><RefreshCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} /></button>
          <button className="btn-ghost p-2" onClick={onClose} title="Close (Esc)"><X className="h-4 w-4" /></button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <p className="mb-3 rounded-xl bg-slate-50 px-3 py-2 text-xs text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            YouTube shows only subscribers who keep their subscriptions public — the others are counted but their names are private, even to you.
            {data?.public != null && count?.subscribers != null && <> Public: <b>{nf.format(data.public)}</b> of {nf.format(count.subscribers)}.</>}
          </p>
          {!data ? <div className="text-sm text-slate-500">Loading…</div> : (
            <>
              {data.error && <p className="mb-3 rounded-xl bg-amber-50 px-3 py-2 text-sm text-amber-800">{data.error}</p>}
              {people.length === 0 && !data.error && <div className="text-sm text-slate-500">No public subscribers yet.</div>}
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {people.map((p) => (
                  <li key={p.channel_id} className="flex items-center gap-3 py-2">
                    {p.avatar ? <img src={p.avatar} alt="" className="h-9 w-9 rounded-full" referrerPolicy="no-referrer" /> : <span className="h-9 w-9 rounded-full bg-slate-200" />}
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm font-medium">{p.name || "(no name)"}</div>
                      {p.about && <div className="truncate text-xs text-slate-500">{p.about}</div>}
                    </div>
                    {p.channel_id && <a href={`https://www.youtube.com/channel/${p.channel_id}`} target="_blank" rel="noreferrer" className="text-slate-400 hover:text-indigo-600" title="Open on YouTube"><ExternalLink className="h-4 w-4" /></a>}
                  </li>
                ))}
              </ul>
              {data.public > people.length && <p className="mt-3 text-xs text-slate-500">Showing the first {people.length} of {nf.format(data.public)}.</p>}
              {data.fetched_at && <p className="mt-3 text-xs text-slate-400">List read <Ago value={data.fetched_at} /> (kept for 1 hour).</p>}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

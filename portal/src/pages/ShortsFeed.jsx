import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useInfiniteQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronUp, ExternalLink, Eye, Info, MessageCircle, ThumbsUp, Volume2, VolumeX } from "lucide-react";
import { fileUrl } from "../api.js";
import { ChannelBadge } from "../components/channels.jsx";
import { useGlobalChannel } from "../components/shell.jsx";
import { Ago } from "../components/ui.jsx";
import { useUrlState } from "../components/nav.jsx";

const PAGE = 12;

async function fetchPage({ pageParam = 0, queryKey }) {
  const [, channel, days, format] = queryKey;
  const params = new URLSearchParams({ sort: "recent", limit: String(PAGE), offset: String(pageParam) });
  if (channel) params.set("channel", channel);
  if (days) params.set("days", days);
  if (format) params.set("format", format);
  const res = await fetch(`/api/published?${params}`);
  if (!res.ok) throw new Error(`${res.status}`);
  return res.json();
}

export default function ShortsFeed() {
  const [channel] = useGlobalChannel();
  const [days, setDays] = useUrlState("days");
  const [format, setFormat] = useUrlState("format", "short");
  const [muted, setMuted] = useState(true);
  const [active, setActive] = useState(0);
  const box = useRef(null);
  const q = useInfiniteQuery({
    queryKey: ["feed", channel || "", days, format],
    queryFn: fetchPage,
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const seen = pages.reduce((n, p) => n + p.items.length, 0);
      return seen < last.total ? seen : undefined;
    },
    refetchInterval: false,
  });
  const items = q.data?.pages.flatMap((p) => p.items) || [];
  const total = q.data?.pages[0]?.total ?? 0;

  useEffect(() => { setActive(0); box.current?.scrollTo({ top: 0 }); }, [channel, days, format]);
  // load the next page when you are 3 from the end
  useEffect(() => { if (active >= items.length - 3 && q.hasNextPage && !q.isFetchingNextPage) q.fetchNextPage(); }, [active, items.length, q]);

  const go = useCallback((d) => {
    const el = box.current;
    if (el) el.scrollBy({ top: d * el.clientHeight, behavior: "smooth" });
  }, []);
  useEffect(() => {
    const onKey = (e) => {
      if (["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
      if (e.key === "ArrowDown" || e.key === "j") { e.preventDefault(); go(1); }
      if (e.key === "ArrowUp" || e.key === "k") { e.preventDefault(); go(-1); }
      if (e.key === "m") setMuted((m) => !m);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go]);
  const onScroll = () => {
    const el = box.current;
    if (el) setActive(Math.round(el.scrollTop / Math.max(1, el.clientHeight)));
  };

  return (
    <div className="-m-4 md:-m-8">
      <div className="flex flex-wrap items-center gap-2 px-4 pb-3 pt-4 md:px-8">
        <h1 className="text-2xl font-bold">Shorts feed</h1>
        <span className="text-sm text-slate-500">{total} published{channel ? " on this channel" : ""} · newest first · ↑↓ to scroll, M to unmute</span>
        <div className="ml-auto flex gap-2">
          <select className="input" value={format} onChange={(e) => setFormat(e.target.value)}>
            <option value="short">Shorts</option>
            <option value="long">Long videos</option>
            <option value="">All videos</option>
          </select>
          <select className="input" value={days} onChange={(e) => setDays(e.target.value)}>
            <option value="">Any time</option>
            <option value="1">Last 24 hours</option>
            <option value="7">Last 7 days</option>
            <option value="30">Last 30 days</option>
          </select>
        </div>
      </div>
      <div className="relative">
        <div ref={box} onScroll={onScroll} className="h-[calc(100dvh-10rem)] snap-y snap-mandatory overflow-y-scroll bg-black lg:h-[calc(100dvh-8.5rem)]" style={{ scrollbarWidth: "none" }}>
          {q.isLoading && <div className="flex h-full items-center justify-center text-sm text-slate-400">Loading…</div>}
          {!q.isLoading && !items.length && <div className="flex h-full items-center justify-center text-sm text-slate-400">Nothing published for this filter yet.</div>}
          {items.map((it, i) => (
            <Slide key={it.id} it={it} near={Math.abs(i - active) <= 1} playing={i === active} muted={muted} setMuted={setMuted} />
          ))}
          {q.isFetchingNextPage && <div className="flex h-16 snap-start items-center justify-center text-xs text-slate-400">Loading more…</div>}
        </div>
        <div className="absolute right-3 top-1/2 hidden -translate-y-1/2 flex-col gap-2 md:flex">
          <button className="rounded-full bg-white/15 p-2 text-white backdrop-blur hover:bg-white/25" onClick={() => go(-1)} aria-label="Previous"><ChevronUp className="h-5 w-5" /></button>
          <button className="rounded-full bg-white/15 p-2 text-white backdrop-blur hover:bg-white/25" onClick={() => go(1)} aria-label="Next"><ChevronDown className="h-5 w-5" /></button>
        </div>
      </div>
    </div>
  );
}

function Slide({ it, near, playing, muted, setMuted }) {
  const video = useRef(null);
  const short = it.format === "short";
  useEffect(() => {
    const v = video.current;
    if (!v) return;
    if (playing) v.play().catch(() => {});
    else { v.pause(); }
  }, [playing, near]);
  const frame = short ? "aspect-[9/16] h-full max-h-full max-w-full" : "aspect-video w-full max-w-4xl";

  let media;
  if (!near) {
    media = it.thumbnail ? <img src={fileUrl(it.thumbnail)} alt="" className="h-full w-full object-cover opacity-60" loading="lazy" /> : null;
  } else if (it.file) {
    media = (
      <video ref={video} src={fileUrl(it.file)} poster={it.thumbnail ? fileUrl(it.thumbnail) : undefined} className="h-full w-full bg-black object-contain"
        loop playsInline muted={muted} preload={playing ? "auto" : "metadata"} onClick={() => setMuted(!muted)} />
    );
  } else if (it.youtube_id && playing) {
    const src = `https://www.youtube-nocookie.com/embed/${it.youtube_id}?autoplay=1&mute=${muted ? 1 : 0}&loop=1&playlist=${it.youtube_id}&playsinline=1&rel=0`;
    media = <iframe title={it.title} src={src} className="h-full w-full" allow="autoplay; encrypted-media; picture-in-picture" allowFullScreen />;
  } else {
    media = it.thumbnail ? <img src={fileUrl(it.thumbnail)} alt="" className="h-full w-full object-cover" /> : null;
  }

  return (
    <div className="flex h-full snap-start snap-always items-center justify-center py-3">
      <div className={`relative overflow-hidden rounded-2xl bg-slate-900 ${frame}`}>
        {media}
        {!it.file && near && <span className="absolute left-3 top-3 rounded bg-black/60 px-2 py-0.5 text-[10px] text-white">from YouTube (local copy cleaned up)</span>}
        <button className="absolute right-3 top-3 rounded-full bg-black/50 p-2 text-white" onClick={() => setMuted(!muted)} aria-label={muted ? "Unmute" : "Mute"}>
          {muted ? <VolumeX className="h-4 w-4" /> : <Volume2 className="h-4 w-4" />}
        </button>
        <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/85 via-black/50 to-transparent p-4 pt-16 text-white">
          <div className="pointer-events-auto mb-1.5"><ChannelBadge slug={it.channel} /></div>
          <div className="line-clamp-2 text-sm font-semibold leading-snug">{it.title}</div>
          <div className="mt-1.5 flex flex-wrap items-center gap-3 text-xs text-white/80">
            <Ago value={it.published_at} />
            <span className="flex items-center gap-1"><Eye className="h-3.5 w-3.5" />{it.views}</span>
            <span className="flex items-center gap-1"><ThumbsUp className="h-3.5 w-3.5" />{it.likes}</span>
            <span className="flex items-center gap-1"><MessageCircle className="h-3.5 w-3.5" />{it.comments}</span>
          </div>
          <div className="pointer-events-auto mt-2 flex gap-2 text-xs">
            {it.url && <a href={it.url} target="_blank" rel="noreferrer" className="flex items-center gap-1 rounded-full bg-white/15 px-2.5 py-1 hover:bg-white/25"><ExternalLink className="h-3.5 w-3.5" /> YouTube</a>}
            <Link to={`/content/${it.id}`} className="flex items-center gap-1 rounded-full bg-white/15 px-2.5 py-1 hover:bg-white/25"><Info className="h-3.5 w-3.5" /> Details #{it.id}</Link>
          </div>
        </div>
      </div>
    </div>
  );
}

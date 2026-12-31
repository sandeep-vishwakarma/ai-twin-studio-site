import { Link, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeft, BookOpen, Clock, ExternalLink, Eye, Film, Hand, Lightbulb, Pause, Play, Rocket, Settings as SettingsIcon, Sparkles, Upload, Zap } from "lucide-react";
import { fileUrl, useAction, useApi } from "../api.js";
import { Ago, Empty, Format, Status, tooltipProps } from "../components/ui.jsx";
import { ChannelAvatar, channelState } from "../components/channels.jsx";
import { useGlobalChannel } from "../components/shell.jsx";
import { fromNow } from "../components/production.jsx";
import { Details } from "./Channels.jsx";
import { ReelCard } from "./Reels.jsx";
import { PublishedViews } from "../components/published.jsx";
import { SubscriberCount } from "../components/subscribers.jsx";
import { BackLink, useUrlState } from "../components/nav.jsx";

const n = (x) => Intl.NumberFormat("en", { notation: "compact" }).format(x || 0);

export default function ChannelPage() {
  const { slug } = useParams();
  const list = useApi("/channels", { refetchInterval: 15000 });
  const net = useApi("/network", { refetchInterval: 10000 });
  const page = useApi(`/channels/${slug}/page`, { refetchInterval: 10000 });
  const [tab, setTab] = useUrlState("tab", "overview", { push: true });
  const ch = list.data?.channels.find((c) => c.slug === slug);
  const card = net.data?.channels.find((c) => c.slug === slug);
  if (list.data && !ch) return <Empty>No channel “{slug}”. <Link className="text-indigo-600" to="/channels">All channels</Link></Empty>;
  if (!ch || !card) return <div className="space-y-4"><div className="skeleton h-56 rounded-3xl" /><div className="skeleton h-64 rounded-2xl" /></div>;
  const tabs = [
    ["overview", "Overview", Sparkles], ["videos", "Videos", Film], ["ideas", "Ideas", Lightbulb],
    ...(ch.content_type === "story" ? [["series", "Story series", BookOpen]] : []),
    ["reels", "Trending reels", Zap], ["settings", "Settings", SettingsIcon],
  ];
  return (
    <div className="space-y-6">
      <BackLink to="/channels" className="inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800"><ArrowLeft className="h-4 w-4" /> All channels</BackLink>
      <Hero ch={ch} card={card} />
      <div className="sticky top-[57px] z-20 -mx-1 flex gap-1 overflow-x-auto rounded-2xl border border-slate-200 bg-white/90 p-1 shadow-sm backdrop-blur">
        {tabs.map(([k, label, Icon]) => (
          <button key={k} onClick={() => setTab(k)} className={`flex items-center gap-1.5 whitespace-nowrap rounded-xl px-3 py-1.5 text-sm transition ${tab === k ? "bg-slate-900 text-white shadow" : "text-slate-600 hover:bg-slate-100"}`}>
            <Icon className="h-4 w-4" /> {label}
          </button>
        ))}
      </div>
      <div key={tab} className="animate-fade-up">
        {tab === "overview" && <Overview card={card} page={page.data} ch={ch} />}
        {tab === "videos" && <Videos page={page.data} />}
        {tab === "ideas" && <Ideas page={page.data} />}
        {tab === "series" && <Series page={page.data} />}
        {tab === "reels" && <ChannelReels slug={slug} />}
        {tab === "settings" && <div className="card p-0"><Details ch={ch} /></div>}
      </div>
    </div>
  );
}

function Hero({ ch, card }) {
  const action = useAction();
  const [, setGlobal] = useGlobalChannel();
  const st = channelState(card);
  const save = (body) => action.mutate({ path: `/channels/${ch.slug}`, body });
  const banner = ch.banner_path ? `url(/api/channels/${ch.slug}/image/banner?v=${encodeURIComponent(ch.banner_path)})` : null;
  return (
    <section className="card animate-fade-up overflow-hidden p-0">
      <div className="relative h-36 md:h-44" style={{ background: banner ? `${banner} center/cover` : `linear-gradient(135deg, ${ch.accent_color}, ${ch.accent_color}55 60%, #0f172a)` }}>
        <div className="absolute inset-0 bg-gradient-to-t from-black/40 to-transparent" />
      </div>
      <div className="relative px-5 pb-5 md:px-7">
        <div className="-mt-10 flex flex-wrap items-end gap-4">
          <div className="rounded-full bg-white p-1 shadow-lift"><ChannelAvatar ch={ch} size={84} /></div>
          <div className="min-w-0 flex-1 pb-1 pt-11 md:pt-12">
            <h1 className="flex items-center gap-2 text-2xl font-bold">
              {ch.name}
              <span className={`chip ${st.label === "live" ? "bg-emerald-100 text-emerald-800" : st.label === "paused" ? "bg-rose-100 text-rose-800" : "bg-amber-100 text-amber-800"}`}>{st.label}</span>
              {card.boosted && <span className="chip bg-fuchsia-100 text-fuchsia-800"><Rocket className="h-3 w-3" /> boosted</span>}
              <SubscriberCount ch={ch} className="text-sm" />
            </h1>
            <div className="text-sm text-slate-500">
              {ch.handle && <a className="hover:underline" href={`https://www.youtube.com/${ch.handle}`} target="_blank" rel="noreferrer">{ch.handle} <ExternalLink className="inline h-3 w-3" /></a>}
              {" "}· priority #{ch.priority_rank} · {ch.language_name} · {ch.content_type === "story" ? "story serial" : "explainers"} · {ch.voice_mode === "own" ? "your voice" : "AI voice"}
            </div>
          </div>
          <div className="flex flex-wrap gap-2 pb-1 md:pt-12">
            <button className="btn-ghost" onClick={() => setGlobal(ch.slug)}><Lightbulb className="h-4 w-4" /> Focus portal</button>
            <button className="btn-ghost" onClick={() => save({ boost_until: card.boosted ? "" : new Date(Date.now() + 3 * 864e5).toISOString() })}><Rocket className="h-4 w-4" /> {card.boosted ? "Unboost" : "Boost 3 days"}</button>
            {ch.paused_reason ? (
              <button className="btn-primary" onClick={() => save({ paused_reason: "" })}><Play className="h-4 w-4" /> Resume</button>
            ) : (
              <button className="btn-danger" onClick={() => save({ paused_reason: "paused by you" })}><Pause className="h-4 w-4" /> Pause</button>
            )}
          </div>
        </div>
        {ch.paused_reason && <p className="mt-3 rounded-xl bg-rose-50 px-3 py-2 text-sm text-rose-700"><Pause className="mr-1 inline h-4 w-4" /> Paused: {ch.paused_reason}</p>}
        {ch.description && <p className="mt-4 max-w-3xl whitespace-pre-line text-sm leading-relaxed text-slate-600">{ch.description}</p>}
      </div>
    </section>
  );
}

function Stat({ icon: Icon, label, value, tone }) {
  return (
    <div className="card flex items-center gap-3 p-4">
      <span className={`flex h-9 w-9 items-center justify-center rounded-xl ${tone}`}><Icon className="h-4 w-4" /></span>
      <div><div className="text-xl font-bold tabular-nums">{value}</div><div className="text-xs text-slate-500">{label}</div></div>
    </div>
  );
}

function Overview({ card, page, ch }) {
  const planned = Object.entries(card.planned_now || {}).filter(([, v]) => v).map(([f, v]) => `${v} ${f}`).join(", ");
  return (
    <div className="space-y-6">
      <div className="stagger grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat icon={Sparkles} label="Made in 24 h" value={`${card.made_24h}/${card.target_shorts}`} tone="bg-indigo-50 text-indigo-600" />
        <Stat icon={Film} label="In production" value={card.in_production} tone="bg-sky-50 text-sky-600" />
        <Stat icon={Hand} label="Waiting for you" value={card.waiting_for_you} tone="bg-amber-50 text-amber-600" />
        <Stat icon={Upload} label="Published" value={card.published} tone="bg-emerald-50 text-emerald-600" />
        <Stat icon={Eye} label="Views" value={n(card.views)} tone="bg-violet-50 text-violet-600" />
        <Stat icon={Lightbulb} label="Ideas ready" value={card.ideas} tone="bg-orange-50 text-orange-600" />
      </div>
      <div className="grid gap-6 lg:grid-cols-3">
        <section className="card lg:col-span-2">
          <div className="label mb-3">Last 14 days</div>
          <div className="h-56">
            {page ? (
              <ResponsiveContainer>
                <BarChart data={page.timeline}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f033" />
                  <XAxis dataKey="day" fontSize={11} /><YAxis allowDecimals={false} fontSize={11} width={24} />
                  <Tooltip {...tooltipProps} /><Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey="made" name="Made" fill={ch.accent_color} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                  <Bar dataKey="published" name="Published" fill="#10b981" radius={[4, 4, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            ) : <div className="skeleton h-full" />}
          </div>
        </section>
        <section className="card space-y-3 text-sm">
          <div className="label">What happens next</div>
          {ch.paused_reason ? <p className="text-rose-700">Paused — nothing is made or published.</p>
            : card.skipped_today ? <p className="flex gap-2 text-slate-600"><Clock className="mt-0.5 h-4 w-4 shrink-0" /> Waiting: {card.skipped_today}. Higher-priority channels go first.</p>
            : planned ? <p className="flex gap-2 text-indigo-900"><Zap className="mt-0.5 h-4 w-4 shrink-0" /> Next cycle starts {planned}.</p>
            : <p className="text-slate-500">Today's target is in production or done.</p>}
          {card.next_auto_publish && <p className="flex gap-2 text-amber-900"><Hand className="mt-0.5 h-4 w-4 shrink-0" /> Auto-publishes {fromNow(card.next_auto_publish)} unless you reject it.</p>}
          <div className="rounded-xl bg-slate-50 p-3 text-xs text-slate-600">
            <div><b>Publishing:</b> {ch.publish_mode === "manual" ? "you approve every video" : ch.publish_mode === "auto" ? "automatic" : `automatic after ${ch.veto_minutes} min unless you reject`}</div>
            <div><b>Risk tier:</b> {ch.risk_tier} · <b>Delivery energy:</b> {ch.voice_exaggeration}</div>
            <div><b>Intro:</b> {ch.intro || "—"}</div>
            {card.last_published && <div><b>Last upload:</b> <Ago value={card.last_published} /></div>}
          </div>
        </section>
      </div>
      <PublishedViews channel={ch.slug} />
      <section>
        <div className="mb-3 flex items-center justify-between"><h3 className="font-semibold">Latest videos</h3></div>
        <VideoGrid videos={(page?.videos || []).slice(0, 8)} />
      </section>
    </div>
  );
}

function VideoGrid({ videos }) {
  if (!videos.length) return <Empty>No videos yet — the first ones appear after the next production cycle.</Empty>;
  return (
    <div className="stagger grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      {videos.map((v) => (
        <Link key={v.id} to={`/content/${v.id}`} className="card card-hover group overflow-hidden p-0">
          <div className="relative aspect-video bg-slate-100">
            {v.thumbnail ? <img src={fileUrl(v.thumbnail)} alt="" className="h-full w-full object-cover transition duration-300 group-hover:scale-105" /> : <div className="flex h-full items-center justify-center text-slate-300"><Film className="h-8 w-8" /></div>}
            <div className="absolute left-2 top-2"><Status value={v.status} /></div>
            {v.views != null && <span className="chip absolute bottom-2 right-2 bg-black/60 text-white"><Eye className="h-3 w-3" /> {n(v.views)}</span>}
          </div>
          <div className="p-3">
            <div className="line-clamp-2 text-sm font-medium">{v.title}</div>
            <div className="mt-1 flex items-center gap-2 text-xs text-slate-500">
              <Format value={v.format} /> #{v.id} · <Ago value={v.updated_at} />
            </div>
            {v.auto_publish_at && <div className="mt-1 text-xs text-amber-700">⏱ publishes {fromNow(v.auto_publish_at)}</div>}
          </div>
        </Link>
      ))}
    </div>
  );
}

const Videos = ({ page }) => (page ? <VideoGrid videos={page.videos} /> : <div className="skeleton h-64" />);

function Ideas({ page }) {
  const action = useAction();
  if (!page) return <div className="skeleton h-64" />;
  if (!page.ideas.length) return <Empty>No unused ideas yet — the next trend scan and reel scan fill this channel's library.</Empty>;
  return (
    <div className="stagger grid gap-3 md:grid-cols-2">
      {page.ideas.map((t) => (
        <div key={t.id} className="card flex gap-3 p-4">
          <div className="flex-1">
            <div className="flex items-center gap-2"><Format value={t.format} /><span className="text-xs text-slate-400">score {t.score.toFixed(1)}</span></div>
            <div className="mt-1 font-medium">{t.title}</div>
            {t.why && <div className="mt-1 line-clamp-2 text-xs text-slate-500">{t.why}</div>}
          </div>
          <div className="flex flex-col gap-1">
            <button className="btn-ghost py-1 text-xs" onClick={() => action.mutate(`/topics/${t.id}/boost`)}>Make next</button>
            <button className="btn-ghost py-1 text-xs text-slate-500" onClick={() => action.mutate(`/topics/${t.id}/skip`)}>Skip</button>
          </div>
        </div>
      ))}
    </div>
  );
}

function Series({ page }) {
  if (!page) return <div className="skeleton h-64" />;
  if (!page.series.length) return <Empty>The first series is created when this channel's first chapter is planned.</Empty>;
  return (
    <div className="space-y-4">
      {page.series.map((s) => (
        <section key={s.id} className="card">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-lg font-semibold">{s.title}</h3>
            <span className={`chip ${s.status === "active" ? "bg-emerald-100 text-emerald-800" : "bg-slate-200 text-slate-600"}`}>{s.status} · chapter {s.chapters_done}/{s.planned_chapters}</span>
          </div>
          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full bg-gradient-to-r from-orange-400 to-fuchsia-500" style={{ width: `${(s.chapters_done / s.planned_chapters) * 100}%` }} /></div>
          <p className="mt-3 text-sm text-slate-600">{s.premise}</p>
          <div className="mt-4 grid gap-3 md:grid-cols-2">
            {s.characters.map((c) => (
              <div key={c.name} className="rounded-xl border border-slate-200 p-3 text-sm">
                <div className="font-semibold">{c.name} <span className="font-normal text-slate-500">— {c.role}</span></div>
                <div className="mt-1 text-xs text-slate-500">{c.look}</div>
              </div>
            ))}
          </div>
          {s.story_so_far && (
            <details className="mt-4 text-sm"><summary className="cursor-pointer text-slate-600">Story so far</summary>
              <pre className="mt-2 whitespace-pre-wrap font-sans text-slate-600">{s.story_so_far}</pre>
            </details>
          )}
          {s.last_cliffhanger && <p className="mt-3 rounded-xl bg-orange-50 p-3 text-sm text-orange-900">Last cliffhanger: {s.last_cliffhanger}</p>}
          <p className="mt-3 text-xs text-slate-400">Art style: {s.art_style}</p>
        </section>
      ))}
    </div>
  );
}

function ChannelReels({ slug }) {
  const q = useApi(`/reels?channel=${slug}`, { refetchInterval: 60000 });
  if (!q.data) return <div className="skeleton h-64" />;
  return q.data.length ? <div className="stagger grid gap-3 md:grid-cols-2 xl:grid-cols-3">{q.data.map((r) => <ReelCard key={r.id} r={r} />)}</div>
    : <Empty>No breakout reels found for this channel yet. Add reel keywords and benchmark creators in Settings.</Empty>;
}

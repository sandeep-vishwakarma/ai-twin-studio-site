import { Link } from "react-router-dom";
import { useEffect, useState } from "react";
import { ArrowDown, ArrowUp, ChevronDown, ChevronRight, GripVertical, Mic, Save, TriangleAlert } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Loading } from "../components/ui.jsx";
import { ChannelAvatar, StateDot } from "../components/channels.jsx";
import { SubscriberCount } from "../components/subscribers.jsx";

// The fields you edit per channel, grouped. kind: text | int | float | bool | select:<a|b> (or a=Label|b=Label) | color | lang
const SECTIONS = [
  {
    title: "Content",
    fields: [
      ["description", "Channel description", "textarea", "Your channel's description (as on YouTube) — the writers stay true to its promise"],
      ["content_type", "Content type", "select:explainer|story", "explainer = trend-based how-to videos · story = a daily serial of cartoon chapters"],
      ["niche", "Niche", "text", "What this channel is about — steers trends, topics and scripts"],
      ["audience", "Audience", "text", "Who it's for"],
      ["writing_style_extra", "Extra writing style", "text", "Added to the language's style, e.g. “calm and serious; always give 3 warning signs”"],
      ["risk_tier", "Risk", "select:low|medium|high", "High = stricter checks (finance, schemes, news)"],
      ["desk", "Specialist desk", "select:|general|tech_howto|cyber_alert|science|auto_specs|business_story|finance|gov_schemes|cinema|world_affairs", "The team that writes and designs this channel's videos: its script formats, slide types (spec tables, alert cards, steps…) and footage. Empty = automatic for this channel"],
      ["art_style", "Art style (stories)", "textarea", "One illustration style for every image, e.g. “colorful 2D cartoon, bold outlines, soft cel shading”. Empty = chosen with the series"],
      ["made_for_kids", "Made for Kids (YouTube)", "bool", "Only if children are the main audience — turns off comments and personalised ads"],
      ["youtube_category", "YouTube category id", "text", "Empty = automatic (28 Science & Tech; 1 Film & Animation for stories)"],
    ],
  },
  {
    title: "Volume",
    fields: [
      ["min_shorts_per_day", "Guaranteed Shorts / day", "int", "Made even when the Mac is busy (0 = only with spare capacity)"],
      ["shorts_per_day", "Target Shorts / day", "int", "Extra Shorts come from spare capacity, top-ranked channels first"],
      ["long_per_week", "Long videos / week", "int", "8–15 min each; about an hour of Mac time"],
      ["community_per_week", "Community posts / week", "int", ""],
    ],
  },
  {
    title: "Voice & intro",
    fields: [
      ["voice_mode", "Voice", "select:own|ai", "own = your cloned voice (no YouTube AI label) · ai = preset AI voice"],
      ["voice_exaggeration", "Delivery energy", "float", "0 = flat · 0.35 = natural · 0.7+ = very lively"],
      ["voice_tempo", "Voice speed", "float", "Your voice only · 1 = as recorded · 1.08 = 8% faster (pitch stays the same)"],
      ["voice_pitch", "Voice depth (semitones)", "float", "0 = natural · −1.2 = a little deeper (mystery) · +1 = brighter"],
      ["voice_reverb", "Voice echo", "float", "0 = dry · 1 = soft mystery room"],
      ["music_volume", "Background music volume (dB)", "float", "0 = the global setting · −15 = clearly heard · −24 = subtle. Tracks: data/music/<channel>/, else data/music/"],
      ["voice_ref", "Own delivery sample (optional)", "text", "Path to a 20–30 s recording in this channel's tone; empty = your main sample"],
      ["presenter_name", "Your name", "text", "Said in the intro"],
      ["intro", "Intro line", "text", "Spoken right after the hook. {name} = your name, {channel} = channel name"],
      ["cta", "End-card text", "text", "Empty = the language default"],
      ["ai_voice", "AI voice id", "text", "Only when Voice = ai (Kokoro id, e.g. hf_alpha)"],
    ],
  },
  {
    title: "Trends & trending reels",
    fields: [
      ["reel_keywords", "Reel search keywords", "list", "Comma-separated, in Hindi/Hinglish/English — e.g. UPI fraud, OTP scam, साइबर ठगी"],
      ["benchmark_channels", "Benchmark creators", "list", "Comma-separated @handles or channel ids of successful channels in this niche (1 API unit each per scan)"],
      ["trend_queries", "YouTube trend searches", "list", "Comma-separated niche searches for the trend scan"],
      ["rss_feeds", "News / official RSS feeds", "list", "Comma-separated feed URLs (free) — e.g. PIB, NASA, a tech news site"],
      ["topic_include", "Always route here", "list", "Trends with these words go to this channel without asking the AI"],
      ["topic_exclude", "Never route here", "list", "Trends with these words never go to this channel"],
      ["reel_scan_every_hours", "Reel scan every (hours)", "float", "0 = by priority (top 3 every 2 h, next 4 every 6 h, rest every 12 h)"],
    ],
  },
  {
    title: "Publishing",
    fields: [
      ["publish_mode", "Needs my approval before YouTube?", "select:manual=Yes — I approve every video|veto_window=No — publishes after the veto window unless I reject|auto=No — publishes as soon as it's ready", "Yes = each finished video waits in Approvals until you tap Approve · Veto window = it goes up by itself after the minutes below unless you reject it"],
      ["veto_minutes", "Veto window (minutes)", "int", "Time you have to reject on Telegram before it publishes"],
      ["min_upload_gap_hours", "Hours between uploads", "float", "Auto-published uploads of this channel are spaced at least this far apart"],
    ],
  },
  {
    title: "Name on video & branding",
    fields: [
      ["show_name_bug", "Channel name on video", "bool", "Corner name for the whole video + a name card during the intro + name on the end card"],
      ["visual_mode", "Visuals for Shorts", "select:=Stock footage + slides|animation=3D animation made for the script", "3D animation: every line gets its own animated space scene (planets, stars, fields…), rendered in Blender (~25 min per Short). Scene plans need a cloud writer; when none is free, or the topic isn't about space, the Short uses stock footage. Long videos always use stock footage"],
      ["presenter_enabled", "You as the presenter", "bool", "Your cut-out photo in the bottom corner, pointing at slides and changing pose with the script (photos in data/twin/presenter/cutouts). If the photos are AI-made from yours, the video is declared as altered/synthetic content on YouTube"],
      ["accent_color", "Brand colour", "color", ""],
      ["handle", "Handle", "text", "@handle shown on the end card"],
    ],
  },
];

export default function Channels() {
  const q = useApi("/channels", { refetchInterval: false });
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Channels</h1>
        <p className="text-sm text-slate-500">
          Your priority order: the top channel is planned and made first. Every channel gets its guaranteed Shorts; spare Mac
          time goes to the top channels. Drag rows (or use the arrows) and press “Save order”.
        </p>
      </div>
      <TodayPlan />
      <Loading q={q}>{(d) => <ChannelList data={d} />}</Loading>
    </div>
  );
}

export function TodayPlan() {
  const q = useApi("/schedule", { refetchInterval: 30000 });
  if (!q.data) return null;
  const d = q.data;
  return (
    <section className="card">
      <div className="label mb-2">What the Mac makes next (by your priority)</div>
      <div className="mb-2 text-sm text-slate-500">
        Capacity {d.capacity_h} h/day · {d.used_h} h used in the last 24 h · {d.planned_h} h about to start · a Short ≈ {Math.round(d.cost_min.short)} min, a long video ≈ {Math.round(d.cost_min.long)} min
      </div>
      {d.lines.length ? (
        <ul className="list-disc space-y-0.5 pl-5 text-sm">{d.lines.map((l) => <li key={l} className={l.includes("skipped") ? "text-amber-700" : ""}>{l}</li>)}</ul>
      ) : (
        <p className="text-sm text-slate-400">Nothing new to start right now — every channel has today's videos in production.</p>
      )}
    </section>
  );
}

function ChannelList({ data }) {
  const action = useAction();
  const [order, setOrder] = useState(data.channels.map((c) => c.slug));
  const [dragging, setDragging] = useState(null);
  const [open, setOpen] = useState(null);
  useEffect(() => setOrder(data.channels.map((c) => c.slug)), [data]);
  const bySlug = Object.fromEntries(data.channels.map((c) => [c.slug, c]));
  const changed = order.join() !== data.channels.map((c) => c.slug).join();
  const move = (from, to) =>
    setOrder((o) => {
      if (to < 0 || to >= o.length) return o;
      const next = [...o];
      next.splice(to, 0, next.splice(from, 1)[0]);
      return next;
    });

  return (
    <div className="space-y-3">
      {changed && (
        <div className="flex items-center justify-between rounded-lg bg-indigo-50 p-3 text-sm text-indigo-900">
          New order: {order.map((s, i) => `${i + 1}. ${bySlug[s]?.name}`).join("  ·  ")}
          <button className="btn-primary" onClick={() => action.mutate({ path: "/channels/order", body: { slugs: order } })}>
            <Save className="h-4 w-4" /> Save order
          </button>
        </div>
      )}
      {order.map((slug, i) => {
        const ch = bySlug[slug];
        if (!ch) return null;
        return (
          <section
            key={slug}
            draggable
            onDragStart={() => setDragging(i)}
            onDragOver={(e) => e.preventDefault()}
            onDrop={() => {
              if (dragging !== null) move(dragging, i);
              setDragging(null);
            }}
            className={`card p-0 ${dragging === i ? "opacity-50" : ""}`}
          >
            <Row ch={ch} rank={i + 1} languages={data.languages} open={open === slug} toggle={() => setOpen(open === slug ? null : slug)} up={() => move(i, i - 1)} down={() => move(i, i + 1)} />
            {open === slug && <Details ch={ch} />}
          </section>
        );
      })}
      <p className="text-xs text-slate-500">
        Add a channel: <code>twin channel add &lt;slug&gt; "&lt;Name&gt;" --niche "…"</code> — new channels are Hindi and start switched off until you
        sign them in (<code>twin auth-youtube --channel &lt;slug&gt;</code>).
      </p>
    </div>
  );
}

function Row({ ch, rank, languages, open, toggle, up, down }) {
  const action = useAction();
  const save = (body) => action.mutate({ path: `/channels/${ch.slug}`, body });
  const boosted = ch.boost_until && new Date(ch.boost_until) > new Date();
  const chip = "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs";
  return (
    <div className="p-4">
      <div className="flex min-w-0 items-center gap-3">
        <GripVertical className="hidden h-5 w-5 shrink-0 cursor-grab text-slate-300 sm:block" />
        <div className="flex shrink-0 flex-col">
          <button className="text-slate-400 hover:text-slate-700" onClick={up} title="Higher priority"><ArrowUp className="h-3.5 w-3.5" /></button>
          <button className="text-slate-400 hover:text-slate-700" onClick={down} title="Lower priority"><ArrowDown className="h-3.5 w-3.5" /></button>
        </div>
        <div className="w-6 shrink-0 text-center text-lg font-bold tabular-nums text-slate-400">{rank}</div>
        <ChannelAvatar ch={ch} size={40} />
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-center gap-2">
            <Link to={`/channels/${ch.slug}`} className="truncate font-semibold hover:underline">{ch.name}</Link>
            <StateDot ch={ch} />
            <SubscriberCount ch={ch} className="shrink-0" />
          </div>
          <div className="truncate text-xs text-slate-500">{ch.content_type === "story" ? "📖 story serial · " : ""}{ch.niche || "—"} · {ch.made_24h} made today (IST)</div>
        </div>
        <div className="hidden flex-wrap justify-end gap-1.5 md:flex">
          <span className={`${chip} ${ch.voice_mode === "own" ? (ch.voice_ready ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800") : "bg-slate-100 text-slate-600"}`}>
            <Mic className="h-3 w-3" /> {ch.voice_mode === "own" ? (ch.voice_ready ? "your voice" : "no voice sample!") : "AI voice"}
          </span>
          <span className={`${chip} ${ch.publish_mode === "manual" ? "bg-sky-100 text-sky-800" : "bg-slate-100 text-slate-600"}`}>{ch.publish_mode === "veto_window" ? `auto after ${ch.veto_minutes} min` : ch.publish_mode === "manual" ? "you approve each" : "auto"}</span>
          {boosted && <span className={`${chip} bg-fuchsia-100 text-fuchsia-800`}>🚀 boosted</span>}
          {!ch.signed_in && <span className={`${chip} bg-amber-100 text-amber-800`}><TriangleAlert className="h-3 w-3" /> not signed in</span>}
        </div>
      </div>
      {ch.paused_reason && <div className="mt-2 rounded-lg bg-rose-50 px-2.5 py-1.5 text-xs text-rose-700">Paused: {ch.paused_reason}</div>}
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3 text-sm">
        <label className="flex items-center gap-1.5 text-slate-600">
          Language
          <select
            className="input py-1"
            value={ch.language}
            onChange={(e) => {
              const target = languages.find((l) => l.code === e.target.value);
              if (window.confirm(`Switch ${ch.name} to ${target.name}? Only new videos change; unused ${ch.language_name} ideas are set aside.`)) save({ language: e.target.value });
            }}
          >
            {languages.map((l) => <option key={l.code} value={l.code}>{l.name}{l.voice_sample ? "" : " (no voice sample)"}</option>)}
          </select>
        </label>
        <span className="text-slate-500">{ch.min_shorts_per_day}–{ch.shorts_per_day} Shorts/day · {ch.long_per_week} long/wk</span>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-slate-600"><input type="checkbox" checked={ch.enabled} onChange={(e) => save({ enabled: e.target.checked })} /> On</label>
          <button className="btn-ghost py-1" title="Treat this channel as #1 for 3 days" onClick={() => save({ boost_until: boosted ? "" : new Date(Date.now() + 3 * 86400000).toISOString() })}>
            {boosted ? "Unboost" : "Boost 3 days"}
          </button>
          {ch.paused_reason ? (
            <button className="btn-ghost py-1 text-emerald-700" onClick={() => save({ paused_reason: "" })}>Resume</button>
          ) : (
            <button className="btn-ghost py-1" onClick={() => save({ paused_reason: "paused by you" })}>Pause</button>
          )}
          <button className="btn-ghost py-1" onClick={toggle}>{open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />} Settings</button>
        </div>
      </div>
    </div>
  );
}

function Images({ ch }) {
  const action = useAction();
  const upload = (kind) => (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    action.mutate({ path: `/channels/${ch.slug}/image/${kind}`, body: form });
    e.target.value = "";
  };
  const src = (kind) => `/api/channels/${ch.slug}/image/${kind}?v=${encodeURIComponent(ch[`${kind}_path`] || "")}${action.isSuccess ? Date.now() : ""}`;
  return (
    <div>
      <div className="label mb-2">Logo & banner</div>
      <div className="flex flex-wrap items-start gap-6">
        <label className="block text-sm">
          <span className="mb-1 block font-medium">Logo</span>
          <div className="flex items-center gap-3">
            {ch.logo_path ? <img src={src("logo")} alt="logo" className="h-16 w-16 rounded-full border object-cover" /> : <div className="flex h-16 w-16 items-center justify-center rounded-full border border-dashed text-xs text-slate-400">none</div>}
            <input type="file" accept="image/png,image/jpeg,image/webp" onChange={upload("logo")} className="text-sm" />
          </div>
          <span className="mt-0.5 block text-xs text-slate-500">Square works best; saved as 512×512 PNG and shown next to the channel name on videos</span>
        </label>
        <label className="block text-sm">
          <span className="mb-1 block font-medium">Banner (channel art)</span>
          <div className="flex items-center gap-3">
            {ch.banner_path ? <img src={src("banner")} alt="banner" className="h-16 w-28 rounded border object-cover" /> : <div className="flex h-16 w-28 items-center justify-center rounded border border-dashed text-xs text-slate-400">none</div>}
            <input type="file" accept="image/png,image/jpeg,image/webp" onChange={upload("banner")} className="text-sm" />
          </div>
          <span className="mt-0.5 block text-xs text-slate-500">Saved at YouTube's 2560×1440; keep text inside the centre 1546×423 safe area</span>
        </label>
      </div>
    </div>
  );
}

export function Details({ ch }) {
  const action = useAction();
  const [values, setValues] = useState(ch);
  useEffect(() => setValues(ch), [ch]);
  const same = (a, b) => (Array.isArray(a) || Array.isArray(b) ? JSON.stringify(a || []) === JSON.stringify(b || []) : a === b);
  const changed = Object.fromEntries(Object.entries(values).filter(([k, v]) => SECTIONS.some((s) => s.fields.some(([f]) => f === k)) && !same(v, ch[k])));
  return (
    <div className="space-y-5 border-t border-slate-100 p-4">
      <Images ch={ch} />
      {SECTIONS.map((sec) => (
        <div key={sec.title}>
          <div className="label mb-2">{sec.title}</div>
          <div className="grid gap-3 md:grid-cols-2">
            {sec.fields.filter(([key]) => key in ch).map(([key, label, kind, help]) => (  // a field the server doesn't have yet stays hidden
              <Field key={key} label={label} kind={kind} help={help} value={values[key]} dirty={key in changed} onChange={(v) => setValues((x) => ({ ...x, [key]: v }))} />
            ))}
          </div>
        </div>
      ))}
      <div className="flex items-center gap-3">
        <button className="btn-primary" disabled={!Object.keys(changed).length || action.isPending} onClick={() => action.mutate({ path: `/channels/${ch.slug}`, body: changed })}>
          <Save className="h-4 w-4" /> Save {ch.name}
        </button>
        {Object.keys(changed).length > 0 && <span className="text-sm text-slate-500">{Object.keys(changed).length} change(s)</span>}
      </div>
    </div>
  );
}

function Field({ label, kind, help, value, dirty, onChange }) {
  let input;
  if (kind === "bool") {
    input = <input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} />;
  } else if (kind.startsWith("select:")) {
    input = (
      <select className="input w-full" value={value} onChange={(e) => onChange(e.target.value)}>
        {kind.slice(7).split("|").map((o) => {
          const [v, label] = o.includes("=") ? o.split("=") : [o, o || "automatic"];
          return <option key={v} value={v}>{label}</option>;
        })}
      </select>
    );
  } else if (kind === "textarea") {
    input = <textarea className="input w-full" rows={4} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
  } else if (kind === "list") {
    input = (
      <textarea
        className="input w-full"
        rows={2}
        value={Array.isArray(value) ? value.join(", ") : value || ""}
        onChange={(e) => onChange(e.target.value)} /* sent as text; the server splits it on commas */
      />
    );
  } else if (kind === "color") {
    input = <input type="color" className="h-9 w-16 rounded border" value={value || "#FFD400"} onChange={(e) => onChange(e.target.value)} />;
  } else {
    const num = kind === "int" || kind === "float";
    input = (
      <input
        className="input w-full"
        type={num ? "number" : "text"}
        step={kind === "float" ? "0.05" : "1"}
        value={value ?? ""}
        onChange={(e) => onChange(num ? (e.target.value === "" ? "" : Number(e.target.value)) : e.target.value)}
      />
    );
  }
  return (
    <label className="block text-sm">
      <span className={`mb-1 block font-medium ${dirty ? "text-indigo-700" : ""}`}>{label}{dirty ? " •" : ""}</span>
      {input}
      {help && <span className="mt-0.5 block text-xs text-slate-500">{help}</span>}
    </label>
  );
}

import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import {
  Activity, Bot, Brain, ChevronsUpDown, Clapperboard, Command, Factory, Film, Flame, Gauge, LayoutDashboard, Library as LibraryIcon, LineChart, Moon, Pause, Play, Rocket, Search, Settings as SettingsIcon, Sparkles, Sun, Tv, Zap,
} from "lucide-react";
import { useAction, useApi } from "../api.js";
import { ChannelAvatar, StateDot, useChannels } from "./channels.jsx";

// ---------- global channel selection (filters Production, Library, Reels, Posts) ----------
const ChannelCtx = createContext(["", () => {}]);
const read = (k, d) => { try { return localStorage.getItem(k) ?? d; } catch { return d; } };
const write = (k, v) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } };

export function GlobalChannelProvider({ children }) {
  const [slug, setSlug] = useState(() => read("channel", ""));
  const set = (v) => { setSlug(v); write("channel", v); };
  return <ChannelCtx.Provider value={[slug, set]}>{children}</ChannelCtx.Provider>;
}
export const useGlobalChannel = () => useContext(ChannelCtx);

// ---------- theme ----------
export function useTheme() {
  const [theme, setTheme] = useState(() => read("theme", window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  useEffect(() => { document.documentElement.classList.toggle("dark", theme === "dark"); write("theme", theme); }, [theme]);
  return [theme, () => setTheme((t) => (t === "dark" ? "light" : "dark"))];
}

// ---------- navigation ----------
export const NAV = [
  { group: "Production", items: [
    { to: "/production", label: "Production line", icon: Factory },
    { to: "/feed", label: "Shorts feed", icon: Clapperboard },
    { to: "/content", label: "Posts & videos", icon: Film },
    { to: "/ai", label: "AI writer", icon: Sparkles },
    { to: "/library", label: "Topic library", icon: LibraryIcon },
  ] },
  { group: "Network", items: [
    { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
    { to: "/channels", label: "Channels", icon: Tv, end: true },
    { to: "/analytics", label: "Analytics", icon: LineChart },
  ] },
  { group: "Intelligence", items: [
    { to: "/reels", label: "Trending reels", icon: Zap },
    { to: "/trends", label: "Trends", icon: Flame },
    { to: "/learning", label: "Learning", icon: Brain },
  ] },
  { group: "System", items: [
    { to: "/control", label: "Control room", icon: Gauge },
    { to: "/activity", label: "History", icon: Activity },
    { to: "/settings", label: "Settings", icon: SettingsIcon },
  ] },
];

export function Sidebar({ onPalette }) {
  const channels = useChannels();
  const [global, setGlobal] = useGlobalChannel();
  return (
    <aside className="sticky top-0 hidden h-screen w-64 shrink-0 flex-col border-r border-white/5 bg-[#0b1020] text-slate-300 lg:flex">
      <div className="flex items-center gap-2.5 px-5 pb-4 pt-5 text-white">
        <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-500 to-fuchsia-500 shadow-lg shadow-indigo-500/30">
          <Bot className="h-5 w-5" />
        </span>
        <div>
          <div className="font-semibold leading-tight">AI Twin Studio</div>
          <div className="text-[11px] text-slate-400">{channels.length} channels · local</div>
        </div>
      </div>
      <button onClick={onPalette} className="mx-4 mb-3 flex items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-left text-sm text-slate-400 transition hover:bg-white/10">
        <Search className="h-4 w-4" /> Search or jump to…
        <span className="ml-auto flex items-center gap-0.5 text-[10px]"><Command className="h-3 w-3" />K</span>
      </button>
      <nav className="flex-1 space-y-4 overflow-y-auto px-3 pb-4">
        {NAV.map((g) => (
          <div key={g.group}>
            <div className="px-3 pb-1 text-[10px] font-semibold uppercase tracking-widest text-slate-500">{g.group}</div>
            {g.items.map(({ to, label, icon: Icon, end }) => (
              <NavLink key={to} to={to} end={end}
                className={({ isActive }) => `group flex items-center gap-3 rounded-xl px-3 py-2 text-sm transition ${isActive ? "bg-white/10 text-white" : "hover:bg-white/5 hover:text-white"}`}>
                <Icon className="h-4 w-4 opacity-80 group-hover:opacity-100" /> {label}
              </NavLink>
            ))}
          </div>
        ))}
        <div>
          <div className="flex items-center justify-between px-3 pb-1 text-[10px] font-semibold uppercase tracking-widest text-slate-500">
            Your channels
            {global && <button className="normal-case tracking-normal text-indigo-300 hover:text-white" onClick={() => setGlobal("")}>show all</button>}
          </div>
          {channels.map((c) => (
            <NavLink key={c.slug} to={`/channels/${c.slug}`}
              className={({ isActive }) => `flex items-center gap-2.5 rounded-xl px-3 py-1.5 text-sm transition ${isActive ? "bg-white/10 text-white" : "hover:bg-white/5 hover:text-white"}`}>
              <ChannelAvatar ch={c} size={22} />
              <span className="min-w-0 flex-1 truncate">{c.name}</span>
              <StateDot ch={c} />
            </NavLink>
          ))}
        </div>
      </nav>
      <div className="border-t border-white/5 px-5 py-3 text-[11px] text-slate-500">Everything runs on this Mac · nothing publishes without your rules</div>
    </aside>
  );
}

function Meter({ label, value, max, tone, hint }) {
  const pct = Math.min(100, Math.round(((value || 0) / Math.max(max || 1, 1)) * 100));
  return (
    <div className="hidden min-w-[190px] md:block" title={hint}>
      <div className="flex justify-between gap-3 whitespace-nowrap text-[11px] text-slate-500"><span>{label}</span><span className="font-medium tabular-nums text-slate-700">{pct}%</span></div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-200"><div className={`h-full rounded-full transition-all duration-700 ${tone}`} style={{ width: `${pct}%` }} /></div>
    </div>
  );
}

export function Topbar({ onPalette, theme, toggleTheme }) {
  const net = useApi("/network", { refetchInterval: 15000 });
  const pilot = useApi("/autopilot", { refetchInterval: 15000 });
  const channels = useChannels();
  const [global, setGlobal] = useGlobalChannel();
  const on = pilot.data && pilot.data.manager !== "not installed";
  const q = net.data?.quota, cap = net.data?.capacity;
  return (
    <header className="sticky top-0 z-30 flex items-center gap-3 border-b border-slate-200/70 bg-white/80 px-4 py-2.5 backdrop-blur-md md:px-8">
      <label className="relative flex items-center">
        <ChevronsUpDown className="pointer-events-none absolute right-2 h-3.5 w-3.5 text-slate-400" />
        <select className="input max-w-[11rem] appearance-none truncate py-1 pr-7 font-medium sm:max-w-none" value={global} onChange={(e) => setGlobal(e.target.value)} title="Filter the whole portal by channel">
          <option value="">All channels</option>
          {channels.map((c) => <option key={c.slug} value={c.slug}>{c.name}</option>)}
        </select>
      </label>
      <button onClick={onPalette} className="btn-ghost hidden py-1 text-slate-500 sm:inline-flex lg:hidden"><Search className="h-4 w-4" /> Search</button>
      <div className="ml-auto flex shrink-0 items-center gap-3 md:gap-5">
        {q && <Meter label={`YouTube uploads · ${q.uploads_left} left today`} value={q.uploads_used} max={q.uploads_limit} tone={q.uploads_used / q.uploads_limit > 0.85 ? "bg-rose-500" : "bg-indigo-500"} hint={`${q.uploads_used} / ${q.uploads_limit} uploads · ${q.used.toLocaleString()} / ${q.limit.toLocaleString()} other API units today`} />}
        {cap && <Meter label={`Mac · ${(cap.used_h + cap.planned_h).toFixed(1)} / ${cap.hours} h`} value={cap.used_h + cap.planned_h} max={cap.hours} tone="bg-emerald-500" hint="Production hours used / planned today" />}
        <NavLink to="/control" className={`chip ${on ? "bg-emerald-100 text-emerald-800" : "bg-slate-200 text-slate-700"}`}>
          <span className={`h-1.5 w-1.5 rounded-full ${on ? "bg-emerald-500 animate-pulse-dot" : "bg-slate-500"}`} /> <span className="hidden sm:inline">{on ? "Autopilot on" : "Autopilot off"}</span>
        </NavLink>
        <button className="btn-icon" onClick={toggleTheme} title="Light / dark">{theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}</button>
      </div>
    </header>
  );
}

// ---------- ⌘K command palette ----------
export function CommandPalette({ open, setOpen }) {
  const [q, setQ] = useState("");
  const [i, setI] = useState(0);
  const nav = useNavigate();
  const action = useAction();
  const channels = useChannels();
  const [, setGlobal] = useGlobalChannel();
  const input = useRef(null);
  useEffect(() => { if (open) { setQ(""); setI(0); setTimeout(() => input.current?.focus(), 10); } }, [open]);

  const items = useMemo(() => {
    const go = (to) => () => nav(to);
    const list = [
      ...NAV.flatMap((g) => g.items.map((it) => ({ label: it.label, hint: g.group, icon: it.icon, run: go(it.to) }))),
      ...channels.flatMap((c) => [
        { label: c.name, hint: "Open channel", avatar: c, run: go(`/channels/${c.slug}`) },
        { label: `Filter portal: ${c.name}`, hint: "Show only this channel", avatar: c, run: () => setGlobal(c.slug) },
        c.paused_reason
          ? { label: `Resume ${c.name}`, hint: "Channel", icon: Play, run: () => action.mutate({ path: `/channels/${c.slug}`, body: { paused_reason: "" } }) }
          : { label: `Pause ${c.name}`, hint: "Channel", icon: Pause, run: () => action.mutate({ path: `/channels/${c.slug}`, body: { paused_reason: "paused by you" } }) },
        { label: `Boost ${c.name} for 3 days`, hint: "Priority", icon: Rocket, run: () => action.mutate({ path: `/channels/${c.slug}`, body: { boost_until: new Date(Date.now() + 3 * 864e5).toISOString() } }) },
      ]),
      { label: "Run a production cycle now", hint: "Autopilot", icon: Play, run: () => action.mutate("/cycle") },
      { label: "Show all channels", hint: "Filter", icon: Tv, run: () => setGlobal("") },
    ];
    const n = q.trim().replace(/^#/, "");
    if (/^\d+$/.test(n)) list.unshift({ label: `Open video #${n}`, hint: "Posts & videos", icon: Film, run: go(`/content/${n}`) });
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    return list.filter((x) => words.every((w) => `${x.label} ${x.hint}`.toLowerCase().includes(w))).slice(0, 12);
  }, [q, channels, nav, action, setGlobal]);

  if (!open) return null;
  const run = (it) => { it?.run(); setOpen(false); };
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-slate-950/40 p-4 pt-[12vh] backdrop-blur-sm" onMouseDown={() => setOpen(false)}>
      <div className="animate-pop w-full max-w-xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl" onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2 border-b border-slate-100 px-4">
          <Search className="h-4 w-4 text-slate-400" />
          <input ref={input} value={q} onChange={(e) => { setQ(e.target.value); setI(0); }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setI((x) => Math.min(x + 1, items.length - 1)); }
              if (e.key === "ArrowUp") { e.preventDefault(); setI((x) => Math.max(x - 1, 0)); }
              if (e.key === "Enter") run(items[i]);
              if (e.key === "Escape") setOpen(false);
            }}
            placeholder="Jump to a page, channel, video #… or type an action (pause, boost, run)" className="w-full bg-transparent py-3.5 text-sm outline-none" />
          <span className="kbd">esc</span>
        </div>
        <ul className="max-h-[52vh] overflow-y-auto p-2">
          {items.length === 0 && <li className="px-3 py-6 text-center text-sm text-slate-400">Nothing matches “{q}”</li>}
          {items.map((it, k) => {
            const Icon = it.icon;
            return (
              <li key={`${it.label}-${k}`} onMouseEnter={() => setI(k)} onClick={() => run(it)}
                className={`flex cursor-pointer items-center gap-3 rounded-xl px-3 py-2 text-sm ${k === i ? "bg-indigo-50 text-indigo-900" : "text-slate-700"}`}>
                {it.avatar ? <ChannelAvatar ch={it.avatar} size={22} /> : Icon ? <Icon className="h-4 w-4 text-slate-400" /> : null}
                <span className="flex-1">{it.label}</span>
                <span className="text-xs text-slate-400">{it.hint}</span>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}

export function usePaletteHotkey(setOpen) {
  const loc = useLocation();
  useEffect(() => setOpen(false), [loc.pathname, setOpen]);
  useEffect(() => {
    const h = (e) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); } };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [setOpen]);
}

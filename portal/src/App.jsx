import { NavLink, Route, Routes } from "react-router-dom";
import { Activity, Bot, Film, Flame, LayoutDashboard, Library as LibraryIcon } from "lucide-react";
import Dashboard from "./pages/Dashboard.jsx";
import ContentList from "./pages/ContentList.jsx";
import ContentDetail from "./pages/ContentDetail.jsx";
import Trends from "./pages/Trends.jsx";
import Library from "./pages/Library.jsx";
import ActivityPage from "./pages/Activity.jsx";

const NAV = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
  { to: "/content", label: "Posts & videos", icon: Film },
  { to: "/trends", label: "Trends", icon: Flame },
  { to: "/library", label: "Topic library", icon: LibraryIcon },
  { to: "/activity", label: "Agents & history", icon: Activity },
];

export default function App() {
  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col bg-slate-900 p-4 text-slate-300 md:flex">
        <div className="mb-8 flex items-center gap-2 px-2 text-white">
          <Bot className="h-6 w-6 text-indigo-400" />
          <div>
            <div className="font-semibold leading-tight">AI Twin Studio</div>
            <div className="text-xs text-slate-400">content portal</div>
          </div>
        </div>
        <nav className="space-y-1">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-lg px-3 py-2 text-sm ${isActive ? "bg-slate-800 text-white" : "hover:bg-slate-800/60 hover:text-white"}`
              }
            >
              <Icon className="h-4 w-4" /> {label}
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto px-2 text-xs text-slate-500">Auto-refreshes every 5 s · local only</div>
      </aside>
      <div className="min-w-0 flex-1">
        <nav className="flex gap-1 overflow-x-auto bg-slate-900 p-2 md:hidden">
          {NAV.map(({ to, label, end }) => (
            <NavLink key={to} to={to} end={end} className={({ isActive }) => `whitespace-nowrap rounded px-3 py-1.5 text-sm ${isActive ? "bg-slate-700 text-white" : "text-slate-300"}`}>
              {label}
            </NavLink>
          ))}
        </nav>
        <main className="mx-auto max-w-7xl p-4 md:p-8">
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/content" element={<ContentList />} />
            <Route path="/content/:id" element={<ContentDetail />} />
            <Route path="/trends" element={<Trends />} />
            <Route path="/library" element={<Library />} />
            <Route path="/activity" element={<ActivityPage />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}

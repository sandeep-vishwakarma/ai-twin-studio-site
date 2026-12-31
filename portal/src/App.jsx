import { useState } from "react";
import { NavLink, Route, Routes, useLocation } from "react-router-dom";
import { Toaster } from "./components/toast.jsx";
import { ScrollMemory } from "./components/nav.jsx";
import { CommandPalette, NAV, Sidebar, Topbar, usePaletteHotkey, useTheme } from "./components/shell.jsx";
import Network from "./pages/Network.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import ContentList from "./pages/ContentList.jsx";
import ContentDetail from "./pages/ContentDetail.jsx";
import Trends from "./pages/Trends.jsx";
import Library from "./pages/Library.jsx";
import ActivityPage from "./pages/Activity.jsx";
import Control from "./pages/Control.jsx";
import Settings from "./pages/Settings.jsx";
import Production from "./pages/Production.jsx";
import Learning from "./pages/Learning.jsx";
import Channels from "./pages/Channels.jsx";
import ChannelPage from "./pages/ChannelPage.jsx";
import Reels from "./pages/Reels.jsx";
import AIWriter from "./pages/AIWriter.jsx";
import ShortsFeed from "./pages/ShortsFeed.jsx";

function MobileNav() {
  return (
    <nav className="flex gap-1 overflow-x-auto bg-[#0b1020] p-2 lg:hidden">
      {NAV.flatMap((g) => g.items).map(({ to, label, end }) => (
        <NavLink key={to} to={to} end={end} className={({ isActive }) => `whitespace-nowrap rounded-lg px-3 py-1.5 text-sm ${isActive ? "bg-white/15 text-white" : "text-slate-300"}`}>{label}</NavLink>
      ))}
    </nav>
  );
}

export default function App() {
  const [palette, setPalette] = useState(false);
  const [theme, toggleTheme] = useTheme();
  const loc = useLocation();
  usePaletteHotkey(setPalette);
  return (
    <div className="flex min-h-screen">
      <ScrollMemory />
      <Sidebar onPalette={() => setPalette(true)} />
      <div className="min-w-0 flex-1">
        <MobileNav />
        <Topbar onPalette={() => setPalette(true)} theme={theme} toggleTheme={toggleTheme} />
        <main key={loc.pathname} className="animate-fade-up mx-auto max-w-[1400px] p-4 md:p-8">
          <Routes>
            <Route path="/" element={<Network />} />
            <Route path="/analytics" element={<Dashboard />} />
            <Route path="/channels" element={<Channels />} />
            <Route path="/channels/:slug" element={<ChannelPage />} />
            <Route path="/production" element={<Production />} />
            <Route path="/content" element={<ContentList />} />
            <Route path="/content/:id" element={<ContentDetail />} />
            <Route path="/reels" element={<Reels />} />
            <Route path="/feed" element={<ShortsFeed />} />
            <Route path="/ai" element={<AIWriter />} />
            <Route path="/trends" element={<Trends />} />
            <Route path="/library" element={<Library />} />
            <Route path="/learning" element={<Learning />} />
            <Route path="/control" element={<Control />} />
            <Route path="/activity" element={<ActivityPage />} />
            <Route path="/settings" element={<Settings />} />
          </Routes>
        </main>
      </div>
      <CommandPalette open={palette} setOpen={setPalette} />
      <Toaster />
    </div>
  );
}

import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { ChartLine, ChartPie, FileText, Landmark, LogOut, Menu, MessageSquarePlus, Sparkles, Target } from "lucide-react";
import { useAuth } from "../state/auth";
import { useChat } from "../state/chat";
import { useFilingAlerts } from "../lib/useFilingAlerts";

const SECTIONS = [
  { to: "/spending", label: "Spending insights", sub: "Where your money goes", icon: ChartPie },
  { to: "/market", label: "Market", sub: "Prices & news summaries", icon: ChartLine },
  { to: "/filings", label: "SEC filings", sub: "Insider & 13D alerts", icon: FileText },
  { to: "/goals", label: "Plans & goals", sub: "Budgets and savings", icon: Target },
  { to: "/finance", label: "Personal finance", sub: "Accounts & transactions", icon: Landmark },
];

export function BrandMark({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M4 16l5-5 4 3 7-8" stroke="#fff" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export default function Layout() {
  const { user, logout } = useAuth();
  const { reset } = useChat();
  const navigate = useNavigate();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const unreadFilings = useFilingAlerts();

  useEffect(() => setOpen(false), [location.pathname]);

  const newChat = () => {
    reset();
    navigate("/");
  };

  return (
    <div className="shell">
      <aside className={`sidebar${open ? " open" : ""}`} aria-label="Main navigation">
        <div className="brand">
          <div className="brand-mark">
            <BrandMark />
          </div>
          <div>
            Selfonomics
            <small>Your private money copilot</small>
          </div>
        </div>

        <button className="new-chat" onClick={newChat}>
          <MessageSquarePlus size={18} />
          New chat
        </button>

        <NavLink to="/" end className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}>
          <Sparkles size={18} />
          <span>
            Assistant
            <span className="nav-sub">Ask about your finances</span>
          </span>
        </NavLink>

        <div className="nav-label">Sections</div>
        {SECTIONS.map(({ to, label, sub, icon: Icon }) => (
          <NavLink key={to} to={to} className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}>
            <Icon size={18} />
            <span>
              {label}
              <span className="nav-sub">{sub}</span>
            </span>
            {to === "/filings" && unreadFilings > 0 && (
              <span className="nav-badge" aria-label={`${unreadFilings} new filing alerts`}>
                {unreadFilings > 99 ? "99+" : unreadFilings}
              </span>
            )}
          </NavLink>
        ))}

        <div className="sidebar-footer">
          <div className="avatar">{(user?.first_name || user?.username || "?").slice(0, 1).toUpperCase()}</div>
          <div className="who">
            {user?.first_name || user?.username}
            <small>Signed in</small>
          </div>
          <button className="icon-btn" onClick={() => void logout()} title="Sign out" aria-label="Sign out">
            <LogOut size={17} />
          </button>
        </div>
      </aside>
      {open && <div className="scrim" onClick={() => setOpen(false)} />}

      <main className="main">
        <div className="mobile-bar">
          <button className="icon-btn" onClick={() => setOpen(true)} aria-label="Open navigation">
            <Menu size={20} />
          </button>
          <strong>Selfonomics</strong>
        </div>
        <Outlet />
      </main>
    </div>
  );
}

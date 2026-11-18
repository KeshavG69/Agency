"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import type { User } from "@/lib/types";
import type { ViewKey } from "@/lib/stores/uiStore";
import { Icon } from "@/components/Icon";

// Simple stroke glyphs (24×24, drawn with currentColor) so the nav needs no icon package.
const GLYPHS: Record<ViewKey, ReactNode> = {
  today: <path d="M9 11l3 3 8-8M20 12v7a2 2 0 01-2 2H6a2 2 0 01-2-2V5a2 2 0 012-2h9" />,
  dashboard: <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />,
  pipeline: <path d="M4 4h4v16H4zM10 4h4v10h-4zM16 4h4v6h-4z" />,
  callplan: (
    <path d="M22 16.9v3a2 2 0 01-2.2 2 19.8 19.8 0 01-8.6-3.1 19.5 19.5 0 01-6-6A19.8 19.8 0 012.1 4.2 2 2 0 014.1 2h3a2 2 0 012 1.7c.1.9.4 1.8.7 2.7a2 2 0 01-.5 2.1L8 9.8a16 16 0 006 6l1.3-1.3a2 2 0 012.1-.4c.9.3 1.8.6 2.7.7a2 2 0 011.7 2z" />
  ),
  contacts: (
    <path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zM23 21v-2a4 4 0 00-3-3.9M16 3.1a4 4 0 010 7.8" />
  ),
  documents: <path d="M4 19.5A2.5 2.5 0 016.5 17H20V3H6.5A2.5 2.5 0 004 5.5zM4 19.5A2.5 2.5 0 006.5 22H20v-5" />,
  contracts: <path d="M14 3H7a2 2 0 00-2 2v14a2 2 0 002 2h10a2 2 0 002-2V8zM14 3v5h5M9 13h6M9 17h4" />,
  org: (
    <path d="M3 21h18M5 21V7l7-4 7 4v14M9 9h1M14 9h1M9 13h1M14 13h1M9 17h1M14 17h1" />
  ),
};

// Grouped the way people think about their day: what I do, the work itself, the company's
// shared stuff. Contracts / Proposals join "Work" when those modules exist — no dead links.
const GROUPS: { label: string; items: { key: ViewKey; label: string; admin?: boolean }[] }[] = [
  {
    label: "Me",
    items: [
      { key: "today", label: "Today" },
      { key: "dashboard", label: "Dashboard" },
    ],
  },
  {
    label: "Work",
    items: [
      { key: "pipeline", label: "Pipeline" },
      { key: "callplan", label: "Call Plan" },
      { key: "contracts", label: "Contracts" },
    ],
  },
  {
    label: "Company",
    items: [
      { key: "contacts", label: "Contacts" },
      { key: "documents", label: "Library", admin: true },
      { key: "org", label: "Organisation", admin: true },
    ],
  },
];

const COLLAPSE_KEY = "collecct.sidenav.collapsed";

/**
 * Primary navigation, down the left edge (replaces the old top bar). Brand at the top,
 * sections grouped Me / Work / Company, the user menu pinned to the bottom. Collapses to
 * an icon strip; the choice is remembered per browser.
 */
export default function SideNav({
  user,
  isAdmin,
  view,
  onNavigate,
  onSignOut,
}: {
  user: User;
  isAdmin: boolean;
  view: ViewKey;
  onNavigate: (v: ViewKey) => void;
  onSignOut: () => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  // Read the remembered width once on mount (localStorage is client-only, and can throw in
  // private windows — a failure just means the default, expanded).
  useEffect(() => {
    try {
      setCollapsed(localStorage.getItem(COLLAPSE_KEY) === "1");
    } catch {
      /* default */
    }
  }, []);

  useEffect(() => {
    const h = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setMenuOpen(false);
    };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);

  const toggle = () => {
    setCollapsed((c) => {
      try {
        localStorage.setItem(COLLAPSE_KEY, c ? "0" : "1");
      } catch {
        /* not persisted */
      }
      return !c;
    });
  };

  const initials =
    `${(user.firstName?.[0] ?? "").toUpperCase()}${(user.lastName?.[0] ?? "").toUpperCase()}` || "?";

  return (
    <aside className={`sidenav ${collapsed ? "collapsed" : ""}`}>
      <div className="sn-top">
        <div className="sn-brand">
          {collapsed ? "C" : <span className="sn-word">Collecct</span>}
          <span className="dot">.</span>
        </div>
        <button
          className="sn-collapse"
          onClick={toggle}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          <Icon viewBox="0 0 24 24" width={16} height={16} fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" motion="none">
            <path d={collapsed ? "M9 6l6 6-6 6" : "M15 6l-6 6 6 6"} />
          </Icon>
        </button>
      </div>

      <nav className="sn-nav">
        {GROUPS.map((g) => {
          const items = g.items.filter((i) => !i.admin || isAdmin);
          if (items.length === 0) return null;
          return (
            <div className="sn-group" key={g.label}>
              <div className="sn-label">{g.label}</div>
              {items.map((i) => (
                <button
                  key={i.key}
                  className={`sn-item ${view === i.key ? "on" : ""}`}
                  onClick={() => onNavigate(i.key)}
                  title={i.label}
                  aria-current={view === i.key ? "page" : undefined}
                >
                  <Icon
                    viewBox="0 0 24 24"
                    width={17}
                    height={17}
                    fill="none"
                    stroke="currentColor"
                    strokeWidth={1.8}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    name={i.key}
                  >
                    {GLYPHS[i.key]}
                  </Icon>
                  <span className="sn-text">{i.label}</span>
                </button>
              ))}
            </div>
          );
        })}
      </nav>

      <div className="sn-user" ref={ref}>
        <button className="sn-userbtn" onClick={() => setMenuOpen((v) => !v)} title={collapsed ? `${user.firstName} ${user.lastName}` : undefined}>
          <span className="sn-avatar">{initials}</span>
          <span className="sn-uinfo">
            <span className="sn-uname">
              {user.firstName} {user.lastName}
            </span>
            <span className="sn-urole">{isAdmin ? "Admin" : "Member"}</span>
          </span>
        </button>
        {menuOpen && (
          <div className="sn-menu">
            <button
              className="sn-menu-item"
              onClick={() => {
                setMenuOpen(false);
                onSignOut();
              }}
            >
              Sign out
            </button>
          </div>
        )}
      </div>
    </aside>
  );
}

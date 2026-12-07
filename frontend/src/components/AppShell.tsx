"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Bell,
  Bot,
  Boxes,
  Cpu,
  FileCheck2,
  FolderGit2,
  GitPullRequest,
  History,
  Inbox,
  LayoutDashboard,
  LogOut,
  Menu,
  MessageSquareText,
  Moon,
  Plug,
  Settings,
  Sun,
  Users,
  X,
} from "lucide-react";
import { apiFetch, WS_BASE } from "@/lib/api";
import { AuthUser, useAppStore } from "@/lib/store";

const NAV_ITEMS = [
  { href: "/", label: "Organization Dashboard", icon: LayoutDashboard },
  { href: "/projects", label: "Projects", icon: Boxes },
  { href: "/intents", label: "Intent Inbox", icon: Inbox },
  { href: "/conflicts", label: "Conflict Center", icon: AlertTriangle },
  { href: "/discussions", label: "Discussion Rooms", icon: MessageSquareText },
  { href: "/project-state", label: "Project State", icon: Activity },
  { href: "/decisions", label: "Decision History", icon: FileCheck2 },
  { href: "/execution-queue", label: "Execution Queue", icon: Cpu },
  { href: "/repository", label: "Code & Repository", icon: GitPullRequest },
  { href: "/analytics", label: "Analytics", icon: BarChart3 },
  { href: "/team", label: "Team Members", icon: Users },
  { href: "/agent-settings", label: "AI Agent Settings", icon: Bot },
  { href: "/integrations", label: "Integrations", icon: Plug },
  { href: "/audit-logs", label: "Audit Logs", icon: History },
  { href: "/settings", label: "Settings", icon: Settings },
];

export interface ProjectSummary {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  description: string;
  status: string;
  canonical_branch: string;
  your_roles: string[];
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const qc = useQueryClient();
  const {
    user,
    token,
    activeProjectId,
    setActiveProjectId,
    setAuth,
    logout,
    theme,
    setTheme,
    pushWsEvent,
  } = useAppStore();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [switchingUser, setSwitchingUser] = useState(false);

  const projectsQuery = useQuery({
    queryKey: ["projects"],
    queryFn: () => apiFetch<ProjectSummary[]>("/projects"),
    enabled: !!token,
  });

  const notificationsQuery = useQuery({
    queryKey: ["notifications"],
    queryFn: () =>
      apiFetch<
        Array<{
          id: string;
          title: string;
          body: string;
          event_type: string;
          is_read: boolean;
          created_at: string;
        }>
      >("/notifications"),
    enabled: !!token,
    refetchInterval: 10000,
  });

  useEffect(() => {
    if (projectsQuery.data?.length && !activeProjectId) {
      setActiveProjectId(projectsQuery.data[0].id);
    }
  }, [projectsQuery.data, activeProjectId, setActiveProjectId]);

  // Real-time WebSocket connection for active project
  useEffect(() => {
    if (!activeProjectId || !token) return;
    const ws = new WebSocket(`${WS_BASE}/projects/${activeProjectId}?token=${encodeURIComponent(token)}`);
    ws.onmessage = (msg) => {
      try {
        const parsed = JSON.parse(msg.data);
        if (parsed.event && parsed.event !== "pong") {
          pushWsEvent(parsed);
          qc.invalidateQueries();
        }
      } catch {
        // ignore malformed frames
      }
    };
    return () => {
      ws.close();
    };
  }, [activeProjectId, token, pushWsEvent, qc]);

  const unreadCount = (notificationsQuery.data || []).filter((n) => !n.is_read).length;

  async function handleDemoUserSwitch(username: string) {
    setSwitchingUser(true);
    try {
      const res = await apiFetch<{ access_token: string; user: AuthUser }>("/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username_or_email: username,
          password: "crowdcode-demo-password",
        }),
      });
      setAuth(res.access_token, res.user);
      qc.invalidateQueries();
    } finally {
      setSwitchingUser(false);
    }
  }

  return (
    <div className="min-h-screen flex">
      {/* Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 w-64 border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] flex flex-col transition-transform md:static md:translate-x-0 ${
          mobileOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="h-14 px-4 flex items-center justify-between border-b border-[var(--border-subtle)]">
          <Link href="/" className="flex items-center gap-2 font-bold tracking-tight">
            <FolderGit2 className="w-5 h-5 text-blue-600 dark:text-blue-400" />
            <span>CrowdCode</span>
          </Link>
          <button
            type="button"
            className="md:hidden p-1"
            onClick={() => setMobileOpen(false)}
            aria-label="Close navigation"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-3 border-b border-[var(--border-subtle)]">
          <label className="block text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1">
            Active Project
          </label>
          <select
            className="cc-select text-xs font-medium"
            value={activeProjectId || ""}
            onChange={(e) => setActiveProjectId(e.target.value)}
            aria-label="Select active project"
          >
            {(projectsQuery.data || []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>

        <nav aria-label="Primary Navigation" className="flex-1 overflow-y-auto p-2 space-y-0.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = pathname === item.href;
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileOpen(false)}
                className={`flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium transition ${
                  active
                    ? "bg-blue-600 text-white"
                    : "text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-muted)]"
                }`}
              >
                <Icon className="w-4 h-4 shrink-0" />
                <span className="truncate">{item.label}</span>
              </Link>
            );
          })}
        </nav>

        <div className="p-3 border-t border-[var(--border-subtle)] space-y-2">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
            Switch Demo Persona
          </div>
          <div className="flex gap-1 flex-wrap">
            {["ben", "jimmy", "bear", "observer"].map((uname) => (
              <button
                key={uname}
                type="button"
                disabled={switchingUser}
                onClick={() => handleDemoUserSwitch(uname)}
                className={`px-2 py-0.5 rounded text-xs font-medium border ${
                  user?.username === uname
                    ? "bg-blue-600 text-white border-blue-600"
                    : "border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                }`}
              >
                {uname}
              </button>
            ))}
          </div>
          <div className="flex items-center justify-between pt-1">
            <div className="min-w-0">
              <div className="text-xs font-semibold truncate">{user?.full_name}</div>
              <div className="text-[11px] text-[var(--text-muted)] truncate">@{user?.username}</div>
            </div>
            <button
              type="button"
              onClick={logout}
              title="Sign Out"
              className="p-1.5 rounded-md hover:bg-[var(--bg-muted)] text-[var(--text-muted)]"
            >
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-14 px-4 md:px-6 border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] flex items-center justify-between gap-3 sticky top-0 z-30">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              className="md:hidden p-1.5 rounded-md hover:bg-[var(--bg-muted)]"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="text-sm font-semibold truncate">
              {NAV_ITEMS.find((n) => n.href === pathname)?.label || "CrowdCode"}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
              className="p-2 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
              title="Toggle light/dark theme"
            >
              {theme === "dark" ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            </button>

            <div className="relative">
              <button
                type="button"
                onClick={() => setNotifOpen(!notifOpen)}
                className="relative p-2 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                aria-label="Notifications"
              >
                <Bell className="w-4 h-4" />
                {unreadCount > 0 && (
                  <span className="absolute -top-1 -right-1 w-4 h-4 rounded-full bg-rose-600 text-white text-[10px] font-bold flex items-center justify-center">
                    {unreadCount}
                  </span>
                )}
              </button>

              {notifOpen && (
                <div className="absolute right-0 mt-2 w-80 cc-card shadow-xl p-3 z-50 max-h-96 overflow-y-auto">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-xs font-semibold">Notifications</span>
                    <button
                      type="button"
                      onClick={() => setNotifOpen(false)}
                      className="text-xs text-[var(--text-muted)]"
                    >
                      Close
                    </button>
                  </div>
                  <div className="space-y-2">
                    {(notificationsQuery.data || []).length === 0 ? (
                      <p className="text-xs text-[var(--text-muted)] py-3 text-center">No notifications yet.</p>
                    ) : (
                      (notificationsQuery.data || []).map((n) => (
                        <div
                          key={n.id}
                          onClick={async () => {
                            if (!n.is_read) {
                              await apiFetch(`/notifications/${n.id}/read`, { method: "POST" });
                              notificationsQuery.refetch();
                            }
                          }}
                          className={`p-2 rounded-md border text-xs cursor-pointer ${
                            n.is_read
                              ? "border-[var(--border-subtle)] opacity-70"
                              : "border-blue-500/40 bg-blue-500/5"
                          }`}
                        >
                          <div className="font-semibold">{n.title}</div>
                          <div className="text-[var(--text-muted)] mt-0.5">{n.body}</div>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        </header>

        <main className="flex-1 p-4 md:p-6 max-w-7xl w-full mx-auto">{children}</main>
      </div>
    </div>
  );
}

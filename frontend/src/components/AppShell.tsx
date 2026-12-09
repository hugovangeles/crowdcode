"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bell,
  Bot,
  Check,
  ChevronDown,
  ChevronsUpDown,
  Cpu,
  FolderGit2,
  GitPullRequest,
  History,
  Inbox,
  LayoutDashboard,
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Moon,
  Plug,
  Plus,
  Settings,
  Sun,
  Users,
  X,
} from "lucide-react";
import { apiFetch, WS_BASE } from "@/lib/api";
import { AuthUser, useAppStore } from "@/lib/store";
import { NewProjectWizard } from "@/components/NewProjectWizard";
import { TutorialPanel } from "@/components/TutorialPanel";

const NAV_SECTIONS: Array<{ title: string | null; items: Array<{ href: string; label: string; icon: typeof Bell }> }> = [
  { title: null, items: [{ href: "/", label: "Overview", icon: LayoutDashboard }] },
  {
    title: "Collaborate & Develop",
    items: [
      { href: "/prompts", label: "Prompts", icon: Inbox },
      { href: "/conflicts", label: "Conflicts", icon: AlertTriangle },
    ],
  },
  {
    title: "Delivery",
    items: [
      { href: "/execution", label: "Execution", icon: Cpu },
      { href: "/repository", label: "Code", icon: GitPullRequest },
      { href: "/history", label: "History", icon: History },
    ],
  },
  {
    title: "Admin",
    items: [
      { href: "/team", label: "Team", icon: Users },
      { href: "/agent-settings", label: "AI agents", icon: Bot },
      { href: "/integrations", label: "LLM Provision", icon: Plug },
      { href: "/settings", label: "Settings", icon: Settings },
    ],
  },
];

export const OPEN_NEW_PROJECT_EVENT = "crowdcode:new-project";

/** Opens the shared new-project dialog from anywhere inside AppShell. */
export function openNewProjectDialog() {
  window.dispatchEvent(new Event(OPEN_NEW_PROJECT_EVENT));
}

const NAV_ITEMS = NAV_SECTIONS.flatMap((s) => s.items);

function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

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

export function AppShell({
  children,
  title,
  description,
  wide = false,
}: {
  children: React.ReactNode;
  /** Use the full window width (no max-width), e.g. for the agent chat. */
  wide?: boolean;
  /** Page title shown in the top bar; defaults to the sidebar label of the current page. */
  title?: string;
  /** One- or two-sentence intro shown under the title in the top bar. */
  description?: string;
}) {
  const pathname = usePathname();
  const qc = useQueryClient();
  const {
    user,
    token,
    activeProjectId,
    setActiveProjectId,
    logout,
    theme,
    setTheme,
    pushWsEvent,
    tutorialProjectId,
    tutorialMinimized,
    sidebarCollapsed,
    setSidebarCollapsed,
  } = useAppStore();
  // The tutorial panel is fixed to the right edge: keep page content clear of it on wide screens.
  const tutorialDocked = !!tutorialProjectId && !tutorialMinimized;
  const [mobileOpen, setMobileOpen] = useState(false);
  // Icons-only mode applies to the desktop sidebar; the mobile drawer always shows labels.
  const collapsed = sidebarCollapsed && !mobileOpen;
  const [notifOpen, setNotifOpen] = useState(false);
  const [wizardOpen, setWizardOpen] = useState(false);

  // Deep link: any page can open the new-project dialog with ?new=1
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("new") === "1") {
      setWizardOpen(true);
      params.delete("new");
      const qs = params.toString();
      window.history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}`);
    }
    const open = () => setWizardOpen(true);
    window.addEventListener(OPEN_NEW_PROJECT_EVENT, open);
    return () => window.removeEventListener(OPEN_NEW_PROJECT_EVENT, open);
  }, []);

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
    const list = projectsQuery.data;
    if (projectsQuery.isFetching) return;
    if (list?.length && (!activeProjectId || !list.some((p) => p.id === activeProjectId))) {
      setActiveProjectId(projectsQuery.data[0].id);
    }
  }, [projectsQuery.data, projectsQuery.isFetching, activeProjectId, setActiveProjectId]);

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

  return (
    <div className="min-h-screen flex">
      {/* Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 w-64 ${collapsed ? "md:w-16" : ""} shrink-0 border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] flex flex-col transition-[transform,width] md:sticky md:top-0 md:h-screen md:translate-x-0 ${
          mobileOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div
          className={`h-16 flex items-center border-b border-[var(--border-subtle)] ${
            collapsed ? "justify-center px-2" : "justify-between px-4"
          }`}
        >
          <Link href="/" title="CrowdCode" className="flex items-center gap-2 font-bold tracking-tight">
            <FolderGit2 className="w-5 h-5 text-blue-600 dark:text-blue-400" />
            {!collapsed && <span>CrowdCode</span>}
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

        <div className={`${collapsed ? "p-2" : "p-3"} border-b border-[var(--border-subtle)]`}>
          <ProjectSwitcher
            compact={collapsed}
            projects={projectsQuery.data || []}
            activeProjectId={activeProjectId}
            onSelect={(id) => {
              setActiveProjectId(id);
              setMobileOpen(false);
            }}
            onCreate={() => {
              setWizardOpen(true);
              setMobileOpen(false);
            }}
          />
        </div>

        <nav aria-label="Primary Navigation" className="flex-1 overflow-y-auto p-2 space-y-3">
          {NAV_SECTIONS.map((section) => (
            <div key={section.title || "top"} className="space-y-0.5">
              {section.title && collapsed && <div className="mx-2 my-2 border-t border-[var(--border-subtle)]" />}
              {section.title && !collapsed && (
                <div className="px-3 pt-1 pb-1 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                  {section.title}
                </div>
              )}
              {section.items.map((item) => {
                const Icon = item.icon;
                const active = isActive(pathname, item.href);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    onClick={() => setMobileOpen(false)}
                    title={collapsed ? item.label : undefined}
                    aria-label={collapsed ? item.label : undefined}
                    className={`flex items-center gap-2.5 ${collapsed ? "justify-center px-0" : "px-3"} py-2 rounded-lg text-sm font-medium transition ${
                      active
                        ? "bg-blue-600 text-white"
                        : "text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-muted)]"
                    }`}
                  >
                    <Icon className="w-4 h-4 shrink-0" />
                    {!collapsed && <span className="truncate">{item.label}</span>}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>

        <div
          className={`hidden md:flex p-2 border-t border-[var(--border-subtle)] ${
            collapsed ? "justify-center" : "justify-end"
          }`}
        >
          <button
            type="button"
            onClick={() => setSidebarCollapsed(!collapsed)}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            className="p-2 rounded-lg text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-muted)]"
          >
            {collapsed ? <PanelLeftOpen className="w-4 h-4" /> : <PanelLeftClose className="w-4 h-4" />}
          </button>
        </div>
      </aside>

      {/* Main Content */}
      <div className={`flex-1 flex flex-col min-w-0 ${tutorialDocked ? "lg:pr-[424px]" : ""}`}>
        <header className="h-16 px-4 md:px-6 border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] flex items-center justify-between gap-3 sticky top-0 z-30">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              className="md:hidden p-1.5 rounded-md hover:bg-[var(--bg-muted)]"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="min-w-0">
              <h1 className="text-base font-bold leading-tight truncate">
                {title || NAV_ITEMS.find((n) => isActive(pathname, n.href))?.label || "CrowdCode"}
              </h1>
              {description && (
                <p className="text-xs leading-snug text-[var(--text-muted)] line-clamp-2 max-w-4xl" title={description}>
                  {description}
                </p>
              )}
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

            <UserMenu user={user} onSignOut={() => {
              logout();
              qc.clear();
            }} />
          </div>
        </header>

        <main className={`flex-1 p-4 md:p-6 w-full mx-auto ${wide ? "max-w-none" : "max-w-7xl"}`}>{children}</main>
      </div>

      {mobileOpen && (
        <div className="fixed inset-0 z-30 bg-black/40 md:hidden" onClick={() => setMobileOpen(false)} aria-hidden />
      )}
      <NewProjectWizard open={wizardOpen} onClose={() => setWizardOpen(false)} />
      <TutorialPanel />
    </div>
  );
}

/** Account menu in the top-right corner: the one place to see who is signed in and to sign out. */
function UserMenu({ user, onSignOut }: { user: AuthUser | null; onSignOut: () => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function onDown(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (!user) return null;
  const initial = (user.full_name || user.username).trim().charAt(0).toUpperCase() || "?";

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Account menu"
        className="flex items-center gap-2 pl-1 pr-2 py-1 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
      >
        <span
          className="w-7 h-7 rounded-full bg-blue-600 text-white text-xs font-bold inline-flex items-center justify-center shrink-0"
          style={user.avatar_color ? { backgroundColor: user.avatar_color } : undefined}
        >
          {initial}
        </span>
        <span className="hidden sm:block text-sm font-medium max-w-[10rem] truncate">{user.full_name || user.username}</span>
        <ChevronDown className="w-3.5 h-3.5 text-[var(--text-muted)]" />
      </button>

      {open && (
        <div role="menu" className="absolute right-0 mt-2 w-64 cc-card shadow-xl p-1.5 z-50">
          <div className="px-2.5 py-2 border-b border-[var(--border-subtle)] mb-1">
            <div className="text-sm font-semibold truncate">{user.full_name || user.username}</div>
            <div className="text-xs text-[var(--text-muted)] truncate">@{user.username}</div>
            {user.email && <div className="text-xs text-[var(--text-muted)] truncate">{user.email}</div>}
          </div>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false);
              onSignOut();
            }}
            className="w-full flex items-center gap-2 px-2.5 py-2 rounded-md text-sm hover:bg-[var(--bg-muted)]"
          >
            <LogOut className="w-4 h-4" />
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}

const PROJECT_TINTS = [
  "bg-blue-600",
  "bg-violet-600",
  "bg-emerald-600",
  "bg-amber-500",
  "bg-rose-600",
  "bg-cyan-600",
];

export function projectTint(id: string) {
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0;
  return PROJECT_TINTS[h % PROJECT_TINTS.length];
}

export function ProjectAvatar({ project, size = "md" }: { project: Pick<ProjectSummary, "id" | "name">; size?: "md" | "lg" }) {
  const dim = size === "lg" ? "w-10 h-10 text-base rounded-xl" : "w-7 h-7 text-xs rounded-lg";
  return (
    <span className={`${dim} ${projectTint(project.id)} shrink-0 inline-flex items-center justify-center font-bold text-white`}>
      {project.name.trim().charAt(0).toUpperCase() || "?"}
    </span>
  );
}

/** The single entry point for switching and creating projects. */
function ProjectSwitcher({
  projects,
  activeProjectId,
  onSelect,
  onCreate,
  compact = false,
}: {
  compact?: boolean;
  projects: ProjectSummary[];
  activeProjectId: string | null;
  onSelect: (id: string) => void;
  onCreate: () => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const active = projects.find((p) => p.id === activeProjectId);

  useEffect(() => {
    if (!open) return;
    function onDown(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="listbox"
        aria-expanded={open}
        title={compact ? active?.name || "Select a project" : undefined}
        className={`w-full flex items-center gap-2.5 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] transition text-left ${
          compact ? "justify-center p-1.5" : "p-2"
        }`}
      >
        {active ? (
          <ProjectAvatar project={active} />
        ) : (
          <span className="w-7 h-7 rounded-lg bg-[var(--bg-muted)] shrink-0" />
        )}
        {!compact && (
          <>
            <span className="min-w-0 flex-1">
              <span className="block text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">Project</span>
              <span className="block text-sm font-semibold truncate">{active?.name || (projects.length ? "Select a project" : "No projects yet")}</span>
            </span>
            <ChevronsUpDown className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
          </>
        )}
      </button>

      {open && (
        <div className={`absolute left-0 mt-1.5 z-50 cc-card shadow-xl p-1.5 ${compact ? "w-64" : "right-0"}`}>
          <div className="px-2 pt-1 pb-1.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
            Your projects
          </div>
          <ul role="listbox" aria-label="Projects" className="max-h-72 overflow-y-auto space-y-0.5">
            {projects.map((p) => {
              const selected = p.id === activeProjectId;
              return (
                <li key={p.id}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={selected}
                    onClick={() => {
                      onSelect(p.id);
                      setOpen(false);
                    }}
                    className={`w-full flex items-center gap-2.5 px-2 py-1.5 rounded-md text-left transition ${
                      selected ? "bg-blue-500/10" : "hover:bg-[var(--bg-muted)]"
                    }`}
                  >
                    <ProjectAvatar project={p} />
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm font-medium truncate">{p.name}</span>
                      <span className="block text-[11px] text-[var(--text-muted)] truncate">
                        {p.your_roles.length ? p.your_roles.join(", ") : p.status}
                      </span>
                    </span>
                    {selected && <Check className="w-4 h-4 text-blue-600 dark:text-blue-400 shrink-0" />}
                  </button>
                </li>
              );
            })}
          </ul>
          <div className="mt-1 pt-1 border-t border-[var(--border-subtle)]">
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                onCreate();
              }}
              className="w-full flex items-center gap-2.5 px-2 py-1.5 rounded-md text-sm font-medium text-blue-600 dark:text-blue-400 hover:bg-[var(--bg-muted)]"
            >
              <span className="w-7 h-7 rounded-lg border border-dashed border-current inline-flex items-center justify-center shrink-0">
                <Plus className="w-4 h-4" />
              </span>
              New project
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

"use client";

import { create } from "zustand";
import { persist } from "zustand/middleware";

export interface AuthUser {
  id: string;
  email: string;
  username: string;
  full_name: string;
  avatar_color: string;
}

interface AppState {
  token: string | null;
  user: AuthUser | null;
  activeOrgId: string | null;
  activeProjectId: string | null;
  theme: "system" | "light" | "dark";
  wsEvents: Array<{ event: string; payload: Record<string, unknown>; timestamp: string }>;
  /** Text the tutorial panel asks the Prompts page to put into its input box. */
  tutorialPrefill: string | null;
  /** Project of the learner's running tutorial, if any. */
  tutorialProjectId: string | null;
  tutorialMinimized: boolean;
  /** Desktop sidebar shows icons only. */
  sidebarCollapsed: boolean;
  setSidebarCollapsed: (v: boolean) => void;
  setTutorialPrefill: (text: string | null) => void;
  setTutorialProjectId: (id: string | null) => void;
  setTutorialMinimized: (v: boolean) => void;
  setAuth: (token: string, user: AuthUser) => void;
  logout: () => void;
  setActiveOrgId: (id: string | null) => void;
  setActiveProjectId: (id: string | null) => void;
  setTheme: (theme: "system" | "light" | "dark") => void;
  pushWsEvent: (ev: { event: string; payload: Record<string, unknown>; timestamp: string }) => void;
}

export const useAppStore = create<AppState>()(
  persist(
    (set) => ({
      token: null,
      user: null,
      activeOrgId: null,
      activeProjectId: null,
      theme: "system",
      wsEvents: [],
      tutorialPrefill: null,
      tutorialProjectId: null,
      tutorialMinimized: false,
      sidebarCollapsed: false,
      setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),
      setTutorialPrefill: (tutorialPrefill) => set({ tutorialPrefill }),
      setTutorialProjectId: (tutorialProjectId) => set({ tutorialProjectId }),
      setTutorialMinimized: (tutorialMinimized) => set({ tutorialMinimized }),
      setAuth: (token, user) => set({ token, user }),
      logout: () => set({ token: null, user: null, activeProjectId: null }),
      setActiveOrgId: (activeOrgId) => set({ activeOrgId }),
      setActiveProjectId: (activeProjectId) => set({ activeProjectId }),
      setTheme: (theme) => set({ theme }),
      pushWsEvent: (ev) =>
        set((s) => ({ wsEvents: [ev, ...s.wsEvents].slice(0, 30) })),
    }),
    {
      name: "crowdcode-session",
      partialize: (state) => ({
        token: state.token,
        user: state.user,
        activeOrgId: state.activeOrgId,
        activeProjectId: state.activeProjectId,
        theme: state.theme,
        tutorialMinimized: state.tutorialMinimized,
        sidebarCollapsed: state.sidebarCollapsed,
      }),
    }
  )
);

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
      }),
    }
  )
);

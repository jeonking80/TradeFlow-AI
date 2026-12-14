"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { useRouter } from "next/navigation";

import { apiFetch, getStoredToken, setStoredToken } from "./api";
import type { LoginResponse, User } from "./types";

interface AuthContextValue {
  user: User | null;
  isManager: boolean;
  loading: boolean;
  login: (email: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<User | null>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

function normalizeUser(raw: User): User {
  const numericId = raw.id ?? raw.user_id ?? 0;
  return {
    ...raw,
    id: numericId,
    user_id: raw.user_id ?? numericId,
  };
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  const refreshUser = useCallback(async (): Promise<User | null> => {
    const token = getStoredToken();
    if (!token) {
      setUser(null);
      setLoading(false);
      return null;
    }

    try {
      const me = await apiFetch<User>("/api/v1/auth/me", {
        skipAuthRedirect: true,
      });
      const normalized = normalizeUser(me);
      setUser(normalized);
      return normalized;
    } catch {
      setStoredToken(null);
      setUser(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshUser();
  }, [refreshUser]);

  const login = useCallback(
    async (email: string, password: string): Promise<User> => {
      const data = await apiFetch<LoginResponse>("/api/v1/auth/login", {
        method: "POST",
        body: { email, password },
        skipAuth: true,
        skipAuthRedirect: true,
      });
      setStoredToken(data.access_token);
      const normalized = normalizeUser(data.user);
      setUser(normalized);
      return normalized;
    },
    [],
  );

  const logout = useCallback(async (): Promise<void> => {
    try {
      if (getStoredToken()) {
        await apiFetch<void>("/api/v1/auth/logout", {
          method: "POST",
          skipAuthRedirect: true,
        });
      }
    } catch {
      // Logout is always completed client-side even if backend is unreachable.
    } finally {
      setStoredToken(null);
      setUser(null);
      router.push("/login");
    }
  }, [router]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isManager: user?.role === "MANAGER",
      loading,
      login,
      logout,
      refreshUser,
    }),
    [user, loading, login, logout, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}

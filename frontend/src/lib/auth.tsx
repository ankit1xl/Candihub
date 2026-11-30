/* featureos:sign-in-code@1.0.0 */
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, setUnauthorizedHandler } from "./api";
import type { Role, User } from "./types";

interface AuthState {
  user: User | null;
  loading: boolean;
  /** `beforeEnter` runs after the server accepts the credentials and before the app swaps to the signed-in view
   *  (the sign-in page uses it to finish its success animation). */
  login: (email: string, password: string, beforeEnter?: () => Promise<void>) => Promise<void>;
  /** Sign in with a 6-digit email code ("Try another way"). Same hand-over as `login`. */
  loginWithCode: (email: string, code: string, beforeEnter?: () => Promise<void>) => Promise<void>;
  logout: () => Promise<void>;
  can: (role: Role) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);
const ORDER: Role[] = ["viewer", "recruiter", "super_admin"];

export const ROLE_LABEL: Record<Role, string> = { super_admin: "Super admin", recruiter: "Recruiter", viewer: "User" };
export const roleLabel = (role: string | null | undefined) => (role && role in ROLE_LABEL ? ROLE_LABEL[role as Role] : role ?? "");

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const qc = useQueryClient();

  useEffect(() => {
    api
      .get<User>("/auth/me")
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
    setUnauthorizedHandler(() => {
      setUser(null);
      qc.clear();
    });
  }, [qc]);

  const login = useCallback(async (email: string, password: string, beforeEnter?: () => Promise<void>) => {
    const u = await api.post<User>("/auth/login", { email, password });
    if (beforeEnter) await beforeEnter().catch(() => undefined);
    setUser(u);
  }, []);

  const loginWithCode = useCallback(async (email: string, code: string, beforeEnter?: () => Promise<void>) => {
    const u = await api.post<User>("/auth/login/code/verify", { email, code });
    if (beforeEnter) await beforeEnter().catch(() => undefined);
    setUser(u); // the signed-in user is in place before the page changes, so no route guard sends them back
  }, []);

  const logout = useCallback(async () => {
    await api.post("/auth/logout").catch(() => undefined);
    setUser(null);
    qc.clear();
  }, [qc]);

  const can = useCallback((role: Role) => !!user && ORDER.includes(user.role) && ORDER.indexOf(user.role) >= ORDER.indexOf(role), [user]);

  return <AuthContext.Provider value={{ user, loading, login, loginWithCode, logout, can }}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

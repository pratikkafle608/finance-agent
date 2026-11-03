import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { User } from "../api/types";

type AuthState = {
  user: User | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  /** Emails a 6-digit code; resolves to the address it went to. */
  signup: (username: string, email: string, password: string) => Promise<string>;
  verifySignup: (email: string, code: string) => Promise<void>;
  resendCode: (email: string) => Promise<void>;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    // Also sets the csrftoken cookie every later POST needs.
    api<{ user: User | null }>("/api/auth/session/")
      .then((data) => setUser(data.user))
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
  }, []);

  const login = useCallback(async (username: string, password: string) => {
    const data = await api<{ user: User }>("/api/auth/login/", { method: "POST", body: { username, password } });
    setUser(data.user);
  }, []);

  const signup = useCallback(async (username: string, email: string, password: string) => {
    const data = await api<{ email: string }>("/api/auth/signup/", { method: "POST", body: { username, email, password } });
    return data.email;
  }, []);

  const verifySignup = useCallback(async (email: string, code: string) => {
    const data = await api<{ user: User }>("/api/auth/signup/verify/", { method: "POST", body: { email, code } });
    setUser(data.user);
  }, []);

  const resendCode = useCallback(async (email: string) => {
    await api("/api/auth/signup/resend/", { method: "POST", body: { email } });
  }, []);

  const logout = useCallback(async () => {
    await api("/api/auth/logout/", { method: "POST" });
    setUser(null);
  }, []);

  return <AuthContext.Provider value={{ user, loading, login, signup, verifySignup, resendCode, logout }}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}

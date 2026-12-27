import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, ApiError, hasSession, setSessionLostHandler, type User } from "./api";

type Status = "loading" | "signed-in" | "signed-out" | "error";

interface Auth {
  status: Status;
  user: User | null;
  error: ApiError | null;
  login(email: string, password: string): Promise<void>;
  logout(): Promise<void>;
  retry(): void;
}

const AuthContext = createContext<Auth | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>(hasSession() ? "loading" : "signed-out");
  const [user, setUser] = useState<User | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const signedOut = useCallback(() => {
    setUser(null);
    setStatus("signed-out");
  }, []);

  const loadUser = useCallback(async () => {
    setStatus("loading");
    try {
      setUser(await api.me());
      setStatus("signed-in");
    } catch (cause) {
      if (!hasSession()) return signedOut();
      setError(cause as ApiError);
      setStatus("error");
    }
  }, [signedOut]);

  useEffect(() => {
    setSessionLostHandler(signedOut);
    if (hasSession()) void loadUser();
  }, [loadUser, signedOut]);

  const value: Auth = {
    status,
    user,
    error,
    async login(email, password) {
      await api.login(email, password);
      await loadUser();
    },
    async logout() {
      const done = api.logout();
      signedOut();
      await done;
    },
    retry: loadUser,
  };
  return <AuthContext value={value}>{children}</AuthContext>;
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth must be used inside AuthProvider");
  return auth;
}

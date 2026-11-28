import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, setToken, getToken } from "./api";
import type { TokenInfo } from "./types";

interface AuthState {
  user: TokenInfo | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<TokenInfo | null>(null);

  useEffect(() => {
    // 刷新页面后凭本地令牌恢复会话；令牌过期则回到登录页
    if (getToken()) {
      api
        .items()
        .then(() => {
          const payload = JSON.parse(atob(getToken()!.split(".")[1]));
          setUser({
            access_token: getToken()!,
            token_type: "bearer",
            wallet_id: payload.wallet_id,
            name: payload.name,
            is_host: payload.is_host,
          });
        })
        .catch(() => setToken(null));
    }
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      user,
      login: async (username, password) => {
        const info = await api.login(username, password);
        setToken(info.access_token);
        setUser(info);
      },
      logout: () => {
        setToken(null);
        setUser(null);
      },
    }),
    [user]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth 必须在 AuthProvider 内使用");
  return ctx;
}

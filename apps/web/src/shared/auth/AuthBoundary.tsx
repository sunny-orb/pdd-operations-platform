import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Navigate, useLocation } from "react-router-dom";
import { z } from "zod";
import { ArrowRightOutlined, LogoutOutlined, UserOutlined } from "@ant-design/icons";
import { Avatar } from "antd";
import { apiFetch, authExpiredEvent, setCsrfToken } from "../api/auth";
import "./auth.css";

const schema = z.object({
  data: z.object({
    enabled: z.boolean(),
    authenticated: z.boolean(),
    user: z
      .object({ name: z.string().min(1), avatar_url: z.string().nullable().optional() })
      .nullable(),
    csrf_token: z.string().nullable(),
  }),
});
type Session = z.infer<typeof schema>["data"];
const signedOut: Session = { enabled: true, authenticated: false, user: null, csrf_token: null };
const AuthContext = createContext<{
  name: string;
  avatar_url?: string | null;
  logout: () => Promise<void>;
} | null>(null);
const changeKey = "pdd-auth-change";
const reasons: Record<string, string> = {
  access_denied: "你已取消飞书授权，可以重新登录。",
  forbidden: "当前飞书账号没有访问权限，请使用公司账号。",
  invalid_state: "本次登录已失效，请重新登录。",
  provider_unavailable: "飞书登录暂时不可用，请稍后重试。",
};

/** 先核验会话再装载看板及助手；失败不放行，退出和401清理整个查询缓存。 */
export function AuthBoundary({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const generation = useRef(0);
  const activeSession = useRef<string | null>(null);
  const queryClient = useQueryClient();
  const location = useLocation();

  useEffect(() => {
    const controller = new AbortController();
    let disposed = false;
    function clear() {
      generation.current++;
      activeSession.current = null;
      setCsrfToken(null);
      void queryClient.cancelQueries();
      queryClient.clear();
      setSession(signedOut);
      setFailed(false);
    }
    async function check() {
      const current = ++generation.current;
      try {
        const response = await apiFetch("/api/v1/auth/session", {
          signal: controller.signal,
          cache: "no-store",
        });
        if (!response.ok) throw new Error("session unavailable");
        const next = schema.parse(await response.json()).data;
        if (next.enabled && next.authenticated && (!next.user || !next.csrf_token))
          throw new Error("invalid session");
        if (disposed || current !== generation.current) return;
        if (next.enabled && !next.authenticated) clear();
        else {
          if (activeSession.current !== next.csrf_token) {
            void queryClient.cancelQueries();
            queryClient.clear();
          }
          activeSession.current = next.csrf_token;
          setCsrfToken(next.csrf_token);
          setSession(next);
          setFailed(false);
        }
      } catch {
        if (!disposed && current === generation.current) {
          setCsrfToken(null);
          void queryClient.cancelQueries();
          queryClient.clear();
          setSession(null);
          setFailed(true);
        }
      }
    }
    const visible = () => {
      if (document.visibilityState === "visible") void check();
    };
    const changed = (event: StorageEvent) => {
      if (event.key === changeKey) clear();
    };
    void check();
    window.addEventListener(authExpiredEvent, clear);
    window.addEventListener("storage", changed);
    window.addEventListener("focus", visible);
    window.addEventListener("pageshow", visible);
    document.addEventListener("visibilitychange", visible);
    return () => {
      disposed = true;
      controller.abort();
      window.removeEventListener(authExpiredEvent, clear);
      window.removeEventListener("storage", changed);
      window.removeEventListener("focus", visible);
      window.removeEventListener("pageshow", visible);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [queryClient, attempt]);

  async function logout() {
    const response = await apiFetch("/api/v1/auth/logout", { method: "POST" });
    if (!response.ok && response.status !== 401) throw new Error("退出失败，请重试。");
    setCsrfToken(null);
    activeSession.current = null;
    generation.current++;
    await queryClient.cancelQueries();
    queryClient.clear();
    setSession(signedOut);
    try {
      localStorage.setItem(changeKey, crypto.randomUUID());
    } catch {
      /* 禁用存储时仍完成本页退出。 */
    }
  }

  if (session && (!session.enabled || session.authenticated)) {
    if (location.pathname === "/login") return <Navigate to="/" replace />;
    return (
      <AuthContext.Provider
        key={session.csrf_token ?? "gateway"}
        value={session.user ? { ...session.user, logout } : null}
      >
        {children}
      </AuthContext.Provider>
    );
  }
  const parameters = new URLSearchParams(location.search);
  const reason =
    location.pathname === "/login" ? reasons[parameters.get("reason") ?? ""] : undefined;
  const returnTo = location.pathname === "/login" ? "/" : location.pathname + location.search;
  return (
    <main className="auth-page">
      <div className="auth-brand">
        <img src="/favicon.svg" width={26} height={26} alt="" aria-hidden />
        <span>拼多多运营平台</span>
      </div>
      <div className="auth-stage">
        <section className="auth-card" aria-labelledby="auth-title">
          <div className="auth-mark" aria-hidden>
            <img src="/feishu-logo.svg" width={48} height={48} alt="" />
          </div>
          <h1 id="auth-title">登录运营工作台</h1>
          <p>经营全貌，一处掌握</p>
          {failed ? (
            <>
              <p className="auth-message" role="alert">
                连接暂时不可用，请重新连接。
              </p>
              <button
                className="auth-primary"
                onClick={() => {
                  setFailed(false);
                  setAttempt((value) => value + 1);
                }}
              >
                重新连接
              </button>
            </>
          ) : session ? (
            <>
              {reason && (
                <p className="auth-message" role="alert">
                  {reason}
                </p>
              )}
              <a
                className="auth-primary"
                href={`/api/v1/auth/feishu/start?${new URLSearchParams({ return_to: returnTo })}`}
              >
                使用飞书登录 <ArrowRightOutlined aria-hidden />
              </a>
              <span className="auth-note">使用公司飞书账号继续</span>
            </>
          ) : (
            <p role="status">正在确认登录状态…</p>
          )}
        </section>
      </div>
      <span className="auth-footer">商品 · 推广 · 销售 · 售后</span>
    </main>
  );
}

export function AccountMenu() {
  const account = useContext(AuthContext);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [avatarFailed, setAvatarFailed] = useState(false);
  if (!account) return null;
  return (
    <div className="dashboard-account" aria-label="当前用户" title={account.name}>
      <Avatar
        className="dashboard-account-avatar"
        size={32}
        src={
          !avatarFailed && account.avatar_url ? (
            <img
              src={account.avatar_url}
              alt={`${account.name}的头像`}
              referrerPolicy="no-referrer"
              onError={() => setAvatarFailed(true)}
            />
          ) : undefined
        }
        icon={<UserOutlined />}
      />
      <span className="dashboard-account-name" title={account.name}>
        {account.name}
      </span>
      <button
        type="button"
        disabled={busy}
        aria-label="退出登录"
        onClick={async () => {
          setBusy(true);
          setError(false);
          try {
            await account.logout();
          } catch {
            setError(true);
          } finally {
            setBusy(false);
          }
        }}
      >
        <LogoutOutlined aria-hidden />
        <span>{busy ? "正在退出" : "退出"}</span>
      </button>
      {error && <span role="alert">退出失败，请重试</span>}
    </div>
  );
}

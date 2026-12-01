/** CSRF 只在当前页面内存中保留；401 广播给登录边界，禁止透明重试登录。 */
export const authExpiredEvent = "pdd-auth-expired";
let csrfToken: string | null = null;

export function setCsrfToken(value: string | null) {
  csrfToken = value;
}

/** 同源请求共用会话；写请求附当前会话 CSRF，任何业务401立即收起经营页面。 */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const method = (init.method ?? "GET").toUpperCase();
  let headers = init.headers;
  if (csrfToken && !["GET", "HEAD", "OPTIONS"].includes(method)) {
    const updated = new Headers(headers);
    updated.set("X-CSRF-Token", csrfToken);
    headers = updated;
  }
  const response = await fetch(path, { ...init, headers, credentials: "same-origin" });
  if (response.status === 401) window.dispatchEvent(new Event(authExpiredEvent));
  return response;
}

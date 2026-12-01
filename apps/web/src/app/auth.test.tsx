// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Grid } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { App } from "./App";
import { useState } from "react";
import { AuthBoundary, AccountMenu } from "../shared/auth/AuthBoundary";
import { DashboardLayout } from "../shared/layouts/DashboardLayout";

vi.mock("../features/overview/OverviewPage", () => ({
  OverviewPage: () => <h1>经营内容</h1>,
}));
vi.mock("../features/products/ProductsPage", () => ({
  ProductsPage: () => <h1>商品经营内容</h1>,
}));

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation(() => ({
    matches: false,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function mount(path = "/") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  queryClient.setQueryData(["private-board"], "旧会话的经营数据");
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return queryClient;
}
function response(data: unknown) {
  return new Response(JSON.stringify({ data }), { status: 200 });
}

it("未登录先显示飞书入口，阻止看板装载并保留筛选回跳", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      response({ enabled: true, authenticated: false, user: null, csrf_token: null }),
    ),
  );
  const cache = mount("/products?keyword=abc");
  const login = await screen.findByRole("link", { name: "使用飞书登录" });
  expect(login.getAttribute("href")).toBe(
    "/api/v1/auth/feishu/start?return_to=%2Fproducts%3Fkeyword%3Dabc",
  );
  expect(screen.queryByRole("heading", { name: "商品经营内容" })).toBeNull();
  expect(cache.getQueryData(["private-board"])).toBeUndefined();
});

it("会话检查失败只显示重试，不能放行经营页面", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      throw new TypeError("offline");
    }),
  );
  mount();
  expect(await screen.findByRole("button", { name: "重新连接" })).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "经营内容" })).toBeNull();
});

it("会话有效后显示页面，收到401信号清空经营查询并返回登录", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      response({
        enabled: true,
        authenticated: true,
        user: { name: "测试运营" },
        csrf_token: "csrf",
      }),
    ),
  );
  const cache = mount();
  expect(await screen.findByRole("heading", { name: "经营内容" })).toBeTruthy();
  fireEvent(window, new Event("pdd-auth-expired"));
  expect(await screen.findByRole("link", { name: "使用飞书登录" })).toBeTruthy();
  await waitFor(() => expect(cache.getQueryData(["private-board"])).toBeUndefined());
});

it("兼容模式仍可进入现有看板", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      response({ enabled: false, authenticated: false, user: null, csrf_token: null }),
    ),
  );
  mount();
  expect(await screen.findByRole("heading", { name: "经营内容" })).toBeTruthy();
});

it("其他标签重新登录后，复核会话会清除旧缓存和旧对话", async () => {
  let csrf = "first-session";
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      response({ enabled: true, authenticated: true, user: { name: "运营" }, csrf_token: csrf }),
    ),
  );
  const cache = new QueryClient();
  function Conversation() {
    const [answer, setAnswer] = useState("");
    return (
      <>
        <button onClick={() => setAnswer("上一会话的对话")}>提问</button>
        <p>{answer}</p>
        <AccountMenu />
      </>
    );
  }
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <AuthBoundary>
          <Conversation />
        </AuthBoundary>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "提问" }));
  expect(screen.getByText("上一会话的对话")).toBeTruthy();
  cache.setQueryData(["old-session"], "旧查询");
  csrf = "second-session";
  fireEvent(window, new Event("focus"));
  await waitFor(() => expect(screen.queryByText("上一会话的对话")).toBeNull());
  expect(cache.getQueryData(["old-session"])).toBeUndefined();
  fireEvent.click(screen.getByRole("button", { name: "退出登录" }));
  expect(await screen.findByRole("link", { name: "使用飞书登录" })).toBeTruthy();
});

it("用户头像和退出入口位于侧栏底部，头像加载失败仍可退出", async () => {
  const breakpoint = vi.spyOn(Grid, "useBreakpoint").mockReturnValue({ lg: true });
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      response({
        enabled: true,
        authenticated: true,
        user: { name: "测试运营", avatar_url: "https://example.test/avatar.png" },
        csrf_token: "csrf",
      }),
    ),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <AuthBoundary>
          <DashboardLayout currentPage="products" sections={[{ id: "summary", title: "摘要" }]}>
            <main>经营内容</main>
          </DashboardLayout>
        </AuthBoundary>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const avatar = await screen.findByRole("img", { name: "测试运营的头像" });
  expect(avatar.getAttribute("src")).toBe("https://example.test/avatar.png");
  const sidebar = avatar.closest("aside")!;
  expect(sidebar.lastElementChild?.getAttribute("aria-label")).toBe("当前用户");
  expect(within(sidebar).getByText("测试运营")).toBeTruthy();
  expect(within(screen.getByRole("banner")).queryByText("测试运营")).toBeNull();
  fireEvent.error(avatar);
  expect(screen.queryByRole("img", { name: "测试运营的头像" })).toBeNull();
  fireEvent.click(within(sidebar).getByRole("button", { name: "退出登录" }));
  expect(await screen.findByRole("link", { name: "使用飞书登录" })).toBeTruthy();
  breakpoint.mockRestore();
});

// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { testMeta, testMetrics, testShops } from "../testFixtures";
import { getSalesResult } from "./salesApi";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("店铺明细瞬时失败时只重取明细，经营卡同一范围仅请求一次", async () => {
  vi.useFakeTimers();
  const paths: string[] = [];
  let shopReads = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const path = new URL(url, "http://localhost").pathname.split("/").at(-1)!;
      paths.push(path);
      if (path === "shops" && ++shopReads === 1)
        return new Response(JSON.stringify({ error: { code: "QUERY_TIMEOUT" } }), { status: 503 });
      const data = path === "shops" ? { items: testShops, missing_shop_days: 0 } : testMetrics;
      return new Response(JSON.stringify({ data, meta: testMeta }));
    }),
  );
  const answer = getSalesResult(
    { month: "2026-10", from: "2026-10-01", to: "2026-10-26", shop: "" },
    testMeta.data_version,
    new AbortController().signal,
  );
  const assertion = expect(answer).resolves.toMatchObject({
    performance: testMetrics,
    shops: testShops,
  });
  await vi.advanceTimersByTimeAsync(1100);
  await assertion;
  expect(paths).toEqual(["performance", "shops", "shops"]);
});

it("数据版本冲突后取消另一项的等待和重试", async () => {
  vi.useFakeTimers();
  const paths: string[] = [];
  vi.stubGlobal("fetch", async (url: string) => {
    const path = new URL(url, "http://localhost").pathname;
    paths.push(path);
    return new Response("{}", { status: path.endsWith("/performance") ? 409 : 503 });
  });
  const answer = getSalesResult(
    { month: "2026-10", from: "2026-10-01", to: "2026-10-26", shop: "" },
    testMeta.data_version,
    new AbortController().signal,
  );
  await expect(answer).rejects.toMatchObject({ status: 409 });
  await vi.advanceTimersByTimeAsync(3100);
  expect(paths).toEqual(["/api/v1/sales/performance", "/api/v1/sales/shops"]);
});

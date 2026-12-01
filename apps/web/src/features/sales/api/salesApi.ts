import { getJson, withRequestRetry } from "../../../shared/api/client";
import {
  filtersSchema,
  performanceSchema,
  shopsSchema,
  type SalesResult,
  type Scope,
} from "./contracts";

export async function getSalesFilters(signal: AbortSignal) {
  return filtersSchema.parse(await getJson("/api/v1/sales/filters", signal));
}
/** 同版经营卡与明细独立限次重试；合并前核对两个结果版本。 */
export async function getSalesResult(
  scope: Scope,
  version: string,
  signal: AbortSignal,
  cachedShops?: Pick<SalesResult, "shops" | "missingShopDays" | "meta">,
) {
  const query = new URLSearchParams({
    date_from: scope.from,
    date_to: scope.to,
    data_version: version,
  });
  const selected = new URLSearchParams(query);
  if (scope.shop) selected.set("shop_id", scope.shop);
  signal.throwIfAborted();
  const group = new AbortController();
  const cancel = () => group.abort(signal.reason);
  signal.addEventListener("abort", cancel, { once: true });
  const read = (path: string) => withRequestRetry(() => getJson(path, group.signal), group.signal);
  try {
    const [performance, shops] = await Promise.all([
      read(`/api/v1/sales/performance?${selected}`).then((value) => performanceSchema.parse(value)),
      cachedShops ??
        read(`/api/v1/sales/shops?${query}`).then((value) => {
          const { data, meta } = shopsSchema.parse(value);
          return { shops: data.items, missingShopDays: data.missing_shop_days, meta };
        }),
    ]);
    if (performance.meta.data_version !== version || shops.meta.data_version !== version)
      throw new Error("数据版本不一致");
    return {
      missingShopDays: shops.missingShopDays,
      shops: shops.shops,
      performance: performance.data,
      meta: performance.meta,
    };
  } finally {
    signal.removeEventListener("abort", cancel);
    group.abort();
  }
}

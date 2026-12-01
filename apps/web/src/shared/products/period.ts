import dayjs from "dayjs";
/** 商品主区与中心风险共用默认31个日历日，来源不足31日时从实际起日开始。 */
export function defaultProductPeriod(meta: { date_from: string; date_to: string }) {
  const from = dayjs(meta.date_to).subtract(30, "day").format("YYYY-MM-DD");
  return { start: from < meta.date_from ? meta.date_from : from, end: meta.date_to };
}

/** 本期主来源的实际观察日。旧版元信息缺少来源日期时沿用其原日期契约。 */
export function latestProductObservation(meta: {
  date_from: string;
  date_to: string;
  sources: { dataset: string; observed_through?: string | null }[];
}): string | null {
  const day = meta.sources.find((source) => source.dataset === "product_daily")?.observed_through;
  if (day === undefined) return meta.date_to || null;
  return day && day >= meta.date_from && day <= meta.date_to ? day : null;
}

import { defaultProductPeriod, latestProductObservation } from "../../shared/products/period";
import { z } from "zod";
import { ApiError, getJson } from "../../shared/api/client";
import { meta as productMeta, board, riskFeed } from "../products/contracts";
import {
  metadata as promotionMeta,
  overview as promotionOverview,
  diagnosis,
} from "../promotion/contracts";
import { filtersSchema, performanceSchema, shopsSchema } from "../sales/api/contracts";
import { targetsSchema } from "../sales/api/details";
import {
  metadata as aftersalesMeta,
  overview as aftersalesOverview,
} from "../aftersales/contracts";
import type { DomainSpec } from "./data";
import { sourceNames } from "./updateStatus";
import {
  actionFromObservation,
  aftersalesLink,
  aftersalesObjectKey,
  listingObjectKey,
  formatMetric,
  localTime,
  productRiskLink,
  promotionLink,
  salesLink,
  centerCounts,
  type DomainCard,
  type DomainMeta,
  type DomainPayload,
  type Observation,
  type DomainId,
} from "./model";

const token = z.object({ data_version: z.string().nullable() });
/** 负责域仍保有业务计算权；中心只校验同一发布版并挑选原字段。 */
async function request<T>(
  path: string,
  schema: z.ZodType<T>,
  signal: AbortSignal,
  version?: string,
) {
  const response = z
    .object({ data: schema, meta: token })
    .parse(await getJson(`/api/v1/${path}`, signal));
  if (version && response.meta.data_version !== version)
    throw new ApiError("发布版本已变化，请重新读取。", 409);
  return response;
}
const query = (version: string, date: string) =>
  new URLSearchParams({ data_version: version, date_from: date, date_to: date });
const text = (value: unknown): string | null => (typeof value === "string" ? value : null);
const empty = (
  card: DomainCard,
  observationState: DomainPayload["observationState"] = "not_available",
): DomainPayload => ({ card, observations: [], actions: [], observationState });
const observedCount = (
  domain: DomainId,
  observations: Observation[],
  state: "observed" | "pending_validation" = "observed",
) => {
  const count = centerCounts(observations, [], [{ domain, status: state }]);
  return {
    label: "观察异常对象",
    value: count.exceptionCount === null ? null : String(count.exceptionCount),
    type: "number" as const,
    note:
      state === "pending_validation"
        ? "异常证据待核；空占位清单不代表零异常，原值及分类观察仍按来源显示"
        : `已接范围；列表${observations.length}条，未映射${count.unmappedObservations}条；非完整正式总数`,
  };
};
const dailyNote = "最新观察日；完整截至日未知，不能视为完整日。";

export const productsSpec: DomainSpec<z.infer<typeof productMeta>> = {
  id: "products",
  async meta(signal) {
    const { data: m } = await request("products/meta?homepage=true", productMeta, signal);
    return {
      id: "products",
      version: m.data_version,
      scopeKey: JSON.stringify(defaultProductPeriod(m)),
      date: latestProductObservation(m),
      completeThrough: m.complete_through,
      success: m.success_at,
      attempt: m.latest_attempt.finished_at ?? m.latest_attempt.started_at ?? null,
      attemptStatus: m.latest_attempt.status ?? null,
      status: m.completeness,
      notes: m.sources.map(
        (s) => `${s.dataset}：观察截至 ${s.observed_through ?? "未知"} · ${s.status}`,
      ),
      updates: m.sources.map((s) => ({
        id: s.dataset,
        name: sourceNames[s.dataset] ?? s.dataset,
        kind: s.dataset === "profile_records" ? "reference" : undefined,
        date: s.observed_through ?? null,
        success: null,
        received: s.received_at,
        sourceStatus: s.status,
        locator: s.table,
      })),
      raw: m,
    };
  },
  async load(m, signal) {
    const period = defaultProductPeriod(m.raw);
    const base: DomainCard = {
      title: "商品数据",
      heading: "商品数据看板",
      value: null,
      valueType: "currency",
      valueLabel: `${m.date ?? "尚无观察日"} GMV`,
      pairs: [],
      note: dailyNote,
      sourceNote: "来源：数仓商品日报",
      link: m.date ? productRiskLink(period) : "/products",
      status: "观察",
    };
    if (!m.date) return empty(base);
    const { data: d } = await request(
      `products/overview?${query(m.version, m.date)}`,
      board.pick({ metrics: true }),
      signal,
      m.version,
    );
    const metric = d.metrics.revenue;
    return empty({
      ...base,
      value: metric?.value ?? null,
      pairs: [
        { label: "日环比", value: metric?.mom ?? null, type: "percent" },
        { label: "同比", value: metric?.yoy ?? null, type: "percent" },
        { label: "观察异常对象", value: null, type: "number" },
        { label: "最近更新", value: m.date, type: "text" },
      ],
      note: `来源：数仓商品日报。${metric?.reason ?? dailyNote}`,
    });
  },
  async loadDiagnostics(m, signal) {
    if (!m.date) return { observations: [], actions: [], observationState: "not_available" };
    const period = defaultProductPeriod(m.raw);
    const riskQuery = query(m.version, period.end);
    riskQuery.set("date_from", period.start);
    const { data: riskData } = await request(
      `products/risks?${riskQuery}`,
      riskFeed,
      signal,
      m.version,
    );
    const observationState =
      riskData.status === "insufficient_data" ? "pending_validation" : "observed";
    const observations: Observation[] = riskData.risks.map((r) => ({
      id: `products:${r.listing_id}:${r.alert.label}`,
      domain: "products",
      level: "observation",
      sourcePriority: r.alert.priority,
      ruleVersion: riskData.rule_version,
      sourceRules: [r.alert.label],
      objectKey: listingObjectKey(r),
      objectLevel: "listing",
      title: `${r.product_name ?? r.product_id} · ${r.alert.label}`,
      detail: `观察值 ${formatMetric(r.alert.current, r.alert.type)}；基准 ${formatMetric(r.alert.baseline, r.alert.type, r.alert.type === "number" ? 2 : undefined)}；变化 ${formatMetric(r.alert.change, "percent")}。${r.alert.reasons.join("；")}。${r.alert.basis}`,
      scope: `${r.shop_name ?? r.shop_id} · 观察 ${riskData.evaluation_date}；对比 ${riskData.baseline_period.start} 至 ${riskData.baseline_period.end}；名单 ${riskData.period.start} 至 ${riskData.period.end}`,

      impact: r.alert.expected_loss,
      impactKind: "规则估算影响，非已实现损失",
      link: productRiskLink(riskData.period, r.listing_id),
    }));
    return {
      cardPatch: {
        pairs: [observedCount("products", observations, observationState)],
        note: `风险名单 ${riskData.period.start} 至 ${riskData.period.end}；观察日 ${riskData.evaluation_date}；比较期 ${riskData.baseline_period.start} 至 ${riskData.baseline_period.end}。规则 ${riskData.rule_version}；选中 ${riskData.counts.selected}，可评 ${riskData.counts.evaluated}，未评估 ${riskData.counts.unevaluated}，不适用 ${riskData.counts.excluded}。影响金额为规则估算，不是已实现损失。`,
      },
      observations,
      observationState,
      actions: observations.map((o, i) =>
        actionFromObservation(
          o,
          riskData.risks[i].alert.action,
          riskData.risks[i].alert.reasons.join("；") || "待核查原因",
          "在对应商品风险窗复核交易额、流量与转化；完整性确认后验证变化",
        ),
      ),
    };
  },
};

type PromotionMeta = z.infer<typeof promotionMeta>;
function promotionSources(m: PromotionMeta) {
  return m.sources.map((s) => {
    const a =
      s.latest_attempt && typeof s.latest_attempt === "object"
        ? (s.latest_attempt as Record<string, unknown>)
        : {};
    return {
      success: text(s.last_success_at),
      attempt: text(a.finished_at) ?? text(a.started_at),
      attemptStatus: text(a.status),
      note: `${text(s.dataset) ?? "推广来源"}：观察截至 ${text(s.observed_through) ?? "未知"} · ${text(s.status) ?? "未知"}`,
    };
  });
}
export const promotionSpec: DomainSpec<PromotionMeta> = {
  id: "promotion",
  async meta(signal) {
    const { data: m, meta } = await request(
      "promotion/meta?mode=product&homepage=true",
      promotionMeta,
      signal,
    );
    const sources = promotionSources(m);
    // 不从多源拼接业务日期；主源已由负责域给出date_to。
    return {
      id: "promotion",
      version: meta.data_version ?? "",
      date: m.date_to,
      completeThrough: m.complete_through,
      success: sources[0]?.success ?? null,
      attempt: sources[0]?.attempt ?? null,
      attemptStatus: sources[0]?.attemptStatus ?? null,
      status: m.completeness,
      notes: sources.map((s) => s.note),
      raw: m,
    };
  },
  async load(m, signal) {
    const base: DomainCard = {
      title: "推广效率",
      heading: "推广数据看板",
      value: null,
      valueType: "ratio",
      valueLabel: `${m.date ?? "尚无观察日"} 推广日报`,
      pairs: [],
      note: dailyNote,
      sourceNote: "来源：数仓商品推广日报",
      link: m.date ? promotionLink(m.date) : "/promotion?mode=product",
      status: "观察",
    };
    if (!m.date) return empty(base);
    const p = query(m.version, m.date);
    p.set("mode", "product");
    const { data: d } = await request(
      `promotion/overview?${p}`,
      promotionOverview.pick({ metrics: true }),
      signal,
      m.version,
    );
    return empty({
      ...base,
      value: d.metrics.roi?.value ?? null,
      pairs: [
        { label: "花费", value: d.metrics.spend?.value ?? null, type: "currency" },
        { label: "交易额", value: d.metrics.revenue?.value ?? null, type: "currency" },
        {
          label: "CTR / CVR",
          value: `${formatMetric(d.metrics.ctr?.value, "percent")} / ${formatMetric(d.metrics.cvr?.value, "percent")}`,
          type: "text",
        },
        { label: "最近更新", value: m.date, type: "text" },
      ],
      note: "来源：数仓商品推广 · 最新观察单日。",
    });
  },
  async loadDiagnostics(m, signal) {
    if (!m.date) return { observations: [], actions: [], observationState: "not_available" };
    const p = query(m.version, m.date);
    p.set("mode", "product");
    const { data: di } = await request(
      `promotion/diagnosis?${p}&detail=alerts`,
      diagnosis.pick({
        current_window: true,
        previous_window: true,
        flagged_products: true,
        rule_version: true,
        status: true,
      }),
      signal,
      m.version,
    );
    const window = `${di.current_window.start ?? "未知"} 至 ${di.current_window.end ?? "未知"}`;
    const observations: Observation[] = di.flagged_products.map((r) => ({
      id: `promotion:${r.object_key}`,
      domain: "promotion",
      level: "observation",
      sourcePriority: r.priority || null,
      sourceRules: r.findings.map((finding) => finding.rule),
      ruleVersion: di.rule_version,
      objectKey: listingObjectKey(r),
      objectLevel: "listing",
      title: `${r.label} · 推广观察`,
      detail:
        [...r.findings.map((f) => f.evidence), ...r.clues.map((c) => c.evidence), ...r.notes].join(
          "；",
        ) || "记录完整性及规则证据待核验",
      scope: `${r.shop_name ?? r.shop_id ?? "未提供店铺"} · ${window}（诊断窗）`,
      impact: r.current.spend?.value ?? null,
      impactKind: "诊断窗花费，非损失金额",
      link: promotionLink(m.date!, r),
    }));
    return {
      cardPatch: { note: `诊断另按 ${window}，不等于当日结果；来源完整性及正式评级待核验。` },
      observations,
      observationState:
        !observations.length && di.status === "insufficient_evidence"
          ? "pending_validation"
          : "observed",
      actions: observations.map((o, i) => {
        const r = di.flagged_products[i];
        return actionFromObservation(
          o,
          [...r.findings.map((f) => f.action), ...r.clues.map((c) => c.action)]
            .filter(Boolean)
            .join("；") || "按源诊断复核证据",
          r.findings.map((f) => f.rule).join("；") || "源域规则线索，待验证",
          "在诊断窗复核花费、归因交易额和 ROI；不将相关变化视为因果",
        );
      }),
    };
  },
};

type SalesRaw = z.infer<typeof filtersSchema>;
export const salesSpec: DomainSpec<SalesRaw> = {
  id: "sales",
  async meta(signal) {
    const r = filtersSchema.parse(await getJson("/api/v1/sales/filters", signal));
    const m = r.meta;
    return {
      id: "sales",
      version: m.data_version,
      scopeKey: JSON.stringify([
        r.data.default_month,
        r.data.calendar_through,
        r.data.sources?.sales_targets,
      ]),
      date: m.observed_through,
      completeThrough: m.complete_through,
      success: m.last_success_at,
      attempt: m.last_attempt_at,
      attemptStatus: m.last_attempt_status,
      status: m.completeness_state,
      notes: [
        `店铺日销售：观察截至 ${m.observed_through ?? "未知"}；月目标按 ${r.data.default_month} 经营月。`,
        `GMV目标最近尝试：${r.data.sources?.sales_targets?.last_attempt_status ?? "未知"}；最近成功：${r.data.sources?.sales_targets?.last_success_at ?? "未知"}。`,
      ],
      updates: [
        {
          id: "shop_daily",
          name: sourceNames.shop_daily,
          date: m.observed_through,
          success: m.last_success_at,
          attempt: m.last_attempt_at,
          attemptStatus: m.last_attempt_status,
          sourceStatus: "observed",
          sourceUpdated: m.source_updated_text,
        },
        ...Object.entries(r.data.sources ?? {}).map(([id, s]) => ({
          id,
          name: sourceNames[id] ?? id,
          kind: id === "sales_targets" ? ("target" as const) : undefined,
          date: s.observed_through,
          success: s.last_success_at ?? null,
          attempt: s.last_attempt_at,
          attemptStatus: s.last_attempt_status,
          sourceStatus: s.state,
          sourceUpdated: s.source_updated_text,
        })),
      ],
      raw: r,
    };
  },
  async load(m, signal) {
    const { default_month: month, latest_day: latestDay, shops: shopOptions } = m.raw.data;
    const base: DomainCard = {
      title: "店铺销售 GMV",
      heading: `${Number(month.slice(5))} 月累计 GMV`,
      value: null,
      valueType: "currency",
      valueLabel: `${Number(month.slice(5))} 月累计 GMV`,
      pairs: [],
      note: "来源：数仓店铺销售。月累计和最新单日分别显示，目标缺失依原来源状态。",
      sourceNote: "来源：数仓销售＋飞书目标",
      link: salesLink(month, m.date),
      status: "目标跟踪",
    };
    const summary = latestDay?.date === m.date ? latestDay : null;
    // 兼容还未提供同日摘要的API，回退时同样并行请求。
    const dailyQuery = m.date && !summary ? query(m.version, m.date) : null;
    const [t, dailyResults] = await Promise.all([
      getJson(
        `/api/v1/sales/targets?${new URLSearchParams({ month, data_version: m.version })}`,
        signal,
      ).then((value) => {
        const targets = targetsSchema.parse(value);
        if (targets.meta.data_version !== m.version) throw new ApiError("店铺发布版本变化", 409);
        return targets;
      }),
      dailyQuery
        ? Promise.all([
            getJson(`/api/v1/sales/performance?${dailyQuery}`, signal).then((v) =>
              performanceSchema.parse(v),
            ),
            getJson(`/api/v1/sales/shops?${dailyQuery}`, signal).then((v) => shopsSchema.parse(v)),
          ])
        : null,
    ]);
    let daily = summary?.shop_revenue ?? null;
    let shopsText = summary
      ? `最新日含 ${summary.observed_shop_count}/${shopOptions.length} 店铺`
      : "尚无最新观察日";
    if (dailyResults) {
      const [performance, shops] = dailyResults;
      if (performance.meta.data_version !== m.version || shops.meta.data_version !== m.version)
        throw new ApiError("店铺发布版本变化", 409);
      daily = performance.data.shop_revenue;
      const observed = shops.data.items.filter(
        (s) => s.coverage.observed_days > 0 && s.coverage.latest_observed_date === m.date,
      ).length;
      shopsText = `最新日含 ${observed}/${shopOptions.length} 店铺`;
    }
    return empty(
      {
        ...base,
        value: t.data.month_actual,
        sourceNote: `${base.sourceNote}；本月缺 ${t.data.month_missing_days ?? "未知"} 个店铺日，${shopsText}。`,
        pairs: [
          { label: "最新入仓日 GMV", value: daily, type: "currency" },
          { label: "月度目标", value: t.data.month_target, type: "currency" },
          { label: "目标达成", value: t.data.month_ratio, type: "percent" },
          { label: "最近更新", value: m.date, type: "text" },
        ],
        note: `${base.note} ${t.data.note ?? ""} 本月缺 ${t.data.month_missing_days ?? "未知"} 个店铺日；${shopsText}。`,
      },
      "not_implemented",
    );
  },
};

export const aftersalesSpec: DomainSpec<z.infer<typeof aftersalesMeta>> = {
  id: "aftersales",
  async meta(signal) {
    const { data: m } = await request("aftersales/meta?homepage=true", aftersalesMeta, signal);
    return {
      id: "aftersales",
      version: m.data_version ?? "",
      scopeKey: m.default_report_id ?? "",
      date: m.observed_to,
      completeThrough: m.complete_through,
      success: m.last_success_at,
      attempt: m.last_attempt_at,
      attemptStatus: m.sources.some((s) => s.status === "failed_retained" || s.error_code)
        ? "failed"
        : m.sources.some((s) => s.status === "new_input_pending_report")
          ? "pending_report"
          : null,
      status: m.status,
      notes: m.sources.map(
        (s) =>
          `${s.label}：${s.status} · 观察截至 ${s.observed_to ?? "未知"}；${s.error_code ? `错误：${s.error_code}；` : ""}${s.note}`,
      ),
      updates: m.sources.map((s) => ({
        id: s.code,
        name: s.label,
        date: s.observed_to,
        success: s.last_success_at,
        attempt: s.last_attempt_at,
        attemptStatus: s.error_code ? "failed" : null,
        sourceStatus: s.status,
        locator: s.locator,
      })),
      raw: m,
    };
  },
  async load(m, signal) {
    const report = m.raw.default_report_id;
    const rpa = m.raw.sources.some((source) => source.locator === "public.aftersales_reports_rpa");
    const base: DomainCard = {
      title: "售后退款",
      heading: "退货分析看板",
      value: null,
      valueType: "percent",
      valueLabel: "总退款率",
      pairs: [],
      note: rpa
        ? "来源：RPA售后报表；按实际报告期间分析。"
        : "来源：聚水潭经数仓同步生成的固定期间报告；金额和比率按源域核验门禁。",
      sourceNote: rpa ? "来源：RPA售后报表" : "来源：聚水潭（经数仓同步）",
      link: report ? aftersalesLink(report) : "/aftersales",
      status: "观察",
    };
    if (!report) return empty(base);
    const { data: d } = await request(
      `aftersales/overview?${new URLSearchParams({ report_id: report, data_version: m.version })}`,
      aftersalesOverview.extend({
        priorities: z.array(
          aftersalesOverview.shape.priorities.element.extend({
            object_level: z.enum(["overview", "category", "style"]).optional(),
            object_key: z.string().nullable().optional(),
            report_id: z.string().optional(),
          }),
        ),
      }),
      signal,
      m.version,
    );
    const metric = (key: string) => d.metrics.find((x) => x.key === key);
    const amount = d.risk_metrics.find((x) => x.key === "total_amount");
    const scope = d.report ? `${d.report.period_start} 至 ${d.report.period_end}` : "报告期间未知";
    const observations: Observation[] = d.priorities.map((r) => ({
      id: `aftersales:${r.id}`,
      domain: "aftersales",
      level: "observation",
      sourcePriority: null,
      objectKey:
        r.object_level && r.report_id === report
          ? aftersalesObjectKey(report, r.object_level, r.object_key ?? null)
          : null,
      objectLevel: r.object_level && r.report_id === report ? r.object_level : "unknown",
      title: r.title,
      detail: r.detail,
      scope: `${scope} · 报告范围${r.object_level && r.report_id === report && r.object_key ? "" : "，未提供完整对象映射"}`,
      impact: null,
      impactKind: "未提供对应已核金额",
      link: aftersalesLink(report),
    }));
    const actions = d.actions.map((r) => ({
      id: `aftersales:action:${r.id}`,
      issue: r.object,
      impact: r.amount,
      impactKind: "报告源金额，按核验门禁",
      hypothesis: r.hypothesis,
      suggestion: r.action,
      assignee: "未分配" as const,
      due: "未登记" as const,
      progress: "建议，未登记" as const,
      verification: r.verification,
      link: aftersalesLink(report),
    }));
    const observationState =
      !observations.length && d.decision.status === "pending_validation"
        ? "pending_validation"
        : "observed";
    return {
      card: {
        ...base,
        value: metric("total_rate")?.value ?? null,
        valueLabel: d.report
          ? `总退款率（${d.report.period_start.slice(5)}–${d.report.period_end.slice(5)}）`
          : "总退款率（报告期间未知）",
        pairs: [
          { label: "退款总额", value: amount?.value ?? null, type: "currency" },
          { label: "售后退款", value: metric("inbound_amount")?.value ?? null, type: "currency" },
          observedCount("aftersales", observations, observationState),
          {
            label: "最近更新",
            value: d.report?.generated_at ? localTime(d.report.generated_at) : null,
            type: "text",
            note: "报告生成时间",
          },
        ],
        note: `${base.note} ${d.scope_note} ${d.quality_note}`,
      },
      observations,
      observationState,
      actions,
    };
  },
};

export type OverviewMeta = DomainMeta;

import { supplementSchema } from "../../../shared/promotion/contracts";
import { z } from "zod";

export const numeric = z
  .string()
  .regex(/^-?\d+(\.\d+)?$/)
  .nullable();
const date = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
export const metaSchema = z.object({
  data_version: z.string().min(1),
  input_versions: z.record(z.string(), z.string()).optional(),
  observed_from: date.nullable(),
  observed_through: date.nullable(),
  completeness_state: z.literal("unknown"),
  complete_through: z.null(),
  source_updated_text: z.string().nullable(),
  source_updated_at: z.null(),
  last_attempt_status: z.string().nullable(),
  last_attempt_at: z.string().nullable(),
  last_success_at: z.string().nullable(),
  request_id: z.string(),
});
export const coverageSchema = z.object({
  latest_observed_date: date.nullable(),
  observed_days: z.number().int(),
  missing_dates: z.array(z.string()),
  field_null_counts: z.record(z.string(), z.number().int()),
  reason_code: z.string(),
  window_start: date,
  window_end: date,
});
export const metricsSchema = z.object({
  shop_revenue: numeric,
  shop_visitors: numeric,
  buyers: numeric,
  orders: numeric,
  buyer_conversion: numeric,
  aov: numeric,
  refund_rate: numeric,
  promotion_spend: numeric,
  promotion_ctr: numeric,
  promotion_roi: numeric,
  refund_coverage: z
    .object({
      state: z.enum(["observed", "not_connected"]),
      missing_record_dates: z.array(date),
      null_amount_dates: z.array(date),
    })
    .nullable()
    .optional(),
  refund_match: z
    .object({
      matched_refunds: numeric,
      matched_sales: numeric,
      matched_days: z.number(),
      sales_coverage: numeric,
      excluded_days: z.number(),
      excluded_sales: numeric,
      missing_dates: z.array(z.string()),
      state: z.string(),
      source: z
        .object({
          state: z.string(),
          last_success_at: z.string().nullable(),
          last_attempt_status: z.string().nullable(),
          last_attempt_at: z.string().nullable().optional(),
        })
        .optional(),
    })
    .nullable()
    .optional(),
  promotion_supplements: z.array(supplementSchema).optional(),
  promotion_channels: z
    .array(
      z.object({
        code: z.string(),
        latest_observed_date: date.nullable().optional(),
        business_date_basis: z.literal("payment_date").optional(),
        attribution_state: z.literal("source_reported_payment_date").optional(),
        spend: numeric,
        revenue: numeric,
        ctr: numeric,
        roi: numeric,
        missing_shop_days: z.number(),
        record_issues: z
          .array(
            z.object({
              shop_id: z.string(),
              date,
              kind: z.enum(["missing_record", "null_fields"]),
              fields: z.array(z.enum(["spend", "attributed_revenue", "clicks", "impressions"])),
            }),
          )
          .optional(),
        null_counts: z.record(z.string(), z.number()),
        source: z.object({
          state: z.string(),
          observed_through: z.string().nullable(),
          source_updated_text: z.string().nullable(),
          last_success_at: z.string().nullable().optional(),
          last_attempt_status: z.string().nullable().optional(),
          last_attempt_at: z.string().nullable().optional(),
        }),
      }),
    )
    .optional(),
  coverage: coverageSchema,
  field_states: z.record(z.string(), z.string()),
});
const trendValueSchema = z.object({
  value: numeric,
  state: z.enum([
    "observed",
    "partial",
    "no_records",
    "field_null",
    "unmatched",
    "not_connected",
    "zero_denominator",
  ]),
  observed: z.number().int().nonnegative(),
  expected: z.number().int().nonnegative(),
});
const trendMetricsSchema = z.object({
  shop_revenue: trendValueSchema,
  shop_visitors: trendValueSchema,
  buyer_conversion: trendValueSchema,
  aov: trendValueSchema,
  refund_rate: trendValueSchema,
  promotion_spend: trendValueSchema,
  promotion_ctr: trendValueSchema,
  promotion_roi: trendValueSchema,
});
export const comparisonSchema = z.object({
  previous_value: numeric,
  change_rate: numeric,
  state: z.enum([
    "observed",
    "current_missing",
    "previous_missing",
    "partial",
    "zero_baseline",
    "unmatched_date",
  ]),
});
const comparisonPairSchema = z.object({ mom: comparisonSchema, yoy: comparisonSchema });
const comparisonWindowSchema = z.object({ start: date, end: date });
const periodComparisonsSchema = z.object({
  current: comparisonWindowSchema,
  mom: comparisonWindowSchema.nullable(),
  yoy: comparisonWindowSchema.nullable(),
  metrics: z.record(z.string(), comparisonPairSchema),
});
export type SalesPeriodComparisons = z.infer<typeof periodComparisonsSchema>;
const trendPointSchema = z.object({
  date,
  metrics: trendMetricsSchema,
  comparison_dates: z.object({ mom: date, yoy: date.nullable() }).optional(),
  comparisons: z.record(z.string(), comparisonPairSchema).optional(),
});
export const performanceTrendSchema = z.object({
  data: z.object({
    points: z.array(trendPointSchema).min(1),
    period_comparisons: periodComparisonsSchema.optional(),
  }),
  meta: metaSchema,
});
export type SalesComparison = z.infer<typeof comparisonSchema>;
export type SalesTrendResponse = z.infer<typeof performanceTrendSchema>;
export type SalesTrendMetric = keyof z.infer<typeof trendMetricsSchema>;
export type SalesTrendValue = z.infer<typeof trendValueSchema>;
export type SalesTrendPoint = z.infer<typeof trendPointSchema>;

const shopSchema = metricsSchema.extend({
  shop_id: z.string(),
  shop_name: z.string(),
  display_name: z.string(),
  rank: z.number().int().nullable(),
  sales_share: numeric,
});
export const filtersSchema = z.object({
  data: z.object({
    sources: z
      .record(
        z.string(),
        z.object({
          state: z.string(),
          observed_from: z.string().nullable(),
          observed_through: z.string().nullable(),
          source_updated_text: z.string().nullable(),
          last_success_at: z.string().nullable().optional(),
          last_attempt_status: z.string().nullable().optional(),
          last_attempt_at: z.string().nullable().optional(),
        }),
      )
      .optional(),
    shops: z.array(
      z.object({
        source_shop_id: z.string().optional(),
        shop_id: z.string(),
        shop_name: z.string(),
        display_name: z.string(),
      }),
    ),
    months: z.array(z.object({ month: z.string(), date_from: date, date_to: date })).min(1),
    default_month: z.string(),
    recommended_date_from: date,
    recommended_date_to: date,
    calendar_through: date,
    observed_from: date.nullable(),
    observed_through: date.nullable(),
    latest_day: z
      .object({ date, shop_revenue: numeric, observed_shop_count: z.number().int().nonnegative() })
      .nullish(),
    capabilities: z.record(z.string(), z.boolean()),
  }),
  meta: metaSchema,
});
export const performanceSchema = z.object({ data: metricsSchema, meta: metaSchema });
export const shopsSchema = z.object({
  data: z.object({ items: z.array(shopSchema), missing_shop_days: z.number().int() }),
  meta: metaSchema,
});
export type FiltersResponse = z.infer<typeof filtersSchema>;
export type SalesMetrics = z.infer<typeof metricsSchema>;
export type ShopItem = z.infer<typeof shopSchema>;
export type SalesMeta = z.infer<typeof metaSchema>;
export type Scope = { month: string; from: string; to: string; shop: string };
export type SalesResult = {
  performance: SalesMetrics;
  shops: ShopItem[];
  meta: SalesMeta;
  missingShopDays: number;
  key: string;
};

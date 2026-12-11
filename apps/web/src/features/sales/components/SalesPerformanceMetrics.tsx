import { useState } from "react";
import {
  performanceTrendSchema,
  type FiltersResponse,
  type SalesResult,
  type SalesTrendMetric,
  type Scope,
} from "../api/contracts";
import { detailPath, useSalesDetail } from "../api/details";
import { StableContent } from "../../../shared/components/StableContent";
import { SalesKpis } from "./SalesKpis";
import { SalesPerformanceTrend } from "./SalesPerformanceTrend";

/** 八卡与趋势共用指标选择，切换时只更新经营指标区。 */
export function SalesPerformanceMetrics({
  result,
  pending,
  scope,
  sources,
  shopName,
  rangeLabel,
  onConflict,
}: {
  result: SalesResult | null;
  pending: boolean;
  scope: Scope;
  sources?: FiltersResponse["data"]["sources"];
  shopName: string;
  rangeLabel: string;
  onConflict: () => void;
}) {
  const path = detailPath("performance/trend", !pending ? result?.meta.data_version : undefined, {
    date_from: scope.from,
    date_to: scope.to,
    ...(scope.shop ? { shop_id: scope.shop } : {}),
  });
  const trend = useSalesDetail(path, performanceTrendSchema, onConflict);
  const [metrics, setMetrics] = useState<SalesTrendMetric[]>([
    "shop_revenue",
    "shop_visitors",
    "buyer_conversion",
  ]);
  const toggleMetric = (key: SalesTrendMetric) =>
    setMetrics((current) =>
      current.includes(key)
        ? current.length > 1
          ? current.filter((metric) => metric !== key)
          : current
        : [...current, key],
    );

  return (
    <>
      <StableContent pending={pending} ready={!!result} label="正在更新经营数据…">
        <SalesKpis
          data={result?.performance}
          shops={result?.shops ?? []}
          shopId={scope.shop}
          shopName={shopName}
          rangeLabel={rangeLabel}
          sources={sources}
          comparisons={!pending ? trend.data?.data.period_comparisons : undefined}
          comparisonError={trend.error}
          comparisonLoading={!!path && !trend.data && !trend.error}
          selectedMetrics={metrics}
          onMetricChange={toggleMetric}
        />
      </StableContent>
      <SalesPerformanceTrend
        scope={scope}
        path={path}
        response={trend.data}
        error={trend.error}
        retry={trend.retry}
        shopName={shopName}
        rangeLabel={rangeLabel}
        metrics={metrics}
      />
    </>
  );
}

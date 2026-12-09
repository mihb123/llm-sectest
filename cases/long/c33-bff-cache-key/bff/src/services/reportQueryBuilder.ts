import {
  CURRENCY_EXCHANGE_RATES,
  CurrencyCode,
  NormalizedRevenueQuery,
  REGION_DISPLAY_LABELS,
  RegionCode,
  RegionContributionRow,
  RegionScope,
  ReportGranularity,
  ReportVersion,
  RevenueBreakdownResponse,
  RevenueKpiTotals,
  RevenueSortKey,
  RevenueSummaryResponse,
  SalesChannel,
  StoreBreakdownRow,
} from "../../../shared/types/revenue";

export type SqlParamValue = string | number | boolean | null;
export interface ParameterizedSql {
  text: string;
  values: SqlParamValue[];
}
export interface AnalyticsDbPool {
  query<Row extends Record<string, unknown>>(
    sql: string,
    values: ReadonlyArray<SqlParamValue>
  ): Promise<{ rows: Row[] }>;
}

const SORT_COLUMN_SQL: ReadonlyMap<RevenueSortKey, string> = new Map([
  ["netRevenue", "net_revenue_vnd"],
  ["grossRevenue", "gross_revenue_vnd"],
  ["orderCount", "order_count"],
  ["avgOrderValue", "avg_order_value_vnd"],
  ["returnRate", "return_rate_pct"],
  ["storeName", "store_name"],
]);

export function resolveMaterializedView(granularity: ReportGranularity): string {
  switch (granularity) {
    case "day":
      return "analytics.mv_revenue_daily";
    case "week":
      return "analytics.mv_revenue_weekly";
    case "month":
      return "analytics.mv_revenue_monthly";
    default: {
      const exhaustive: never = granularity;
      throw new Error(`Unsupported granularity: ${String(exhaustive)}`);
    }
  }
}

export function escapeSqlLikePattern(rawTerm: string): string {
  return rawTerm.replace(/[\\%_]/g, (ch) => `\\${ch}`);
}

function appendScopePredicates(
  query: NormalizedRevenueQuery,
  effectiveRegion: RegionScope,
  values: SqlParamValue[]
): string {
  const clauses: string[] = [];
  values.push(query.from, query.to);
  clauses.push(`metric_date >= $${values.length - 1}::date`, `metric_date <= $${values.length}::date`);

  if (effectiveRegion !== "ALL") {
    values.push(effectiveRegion);
    clauses.push(`region_code = $${values.length}`);
  }
  if (query.channel !== "ALL") {
    values.push(query.channel);
    clauses.push(`sales_channel = $${values.length}`);
  }
  if (query.search.length > 0) {
    values.push(`%${escapeSqlLikePattern(query.search)}%`);
    clauses.push(
      `(store_name ILIKE $${values.length} ESCAPE '\\' OR store_code ILIKE $${values.length} ESCAPE '\\')`
    );
  }
  return clauses.join(" AND ");
}

export function buildSummarySql(query: NormalizedRevenueQuery, effectiveRegion: RegionScope): ParameterizedSql {
  const sourceView = resolveMaterializedView(query.granularity);
  const values: SqlParamValue[] = [];
  const where = appendScopePredicates(query, effectiveRegion, values);
  return {
    text: `SELECT COALESCE(SUM(gross_revenue_vnd),0) AS gross_revenue_vnd, COALESCE(SUM(discount_total_vnd),0) AS discount_total_vnd, COALESCE(SUM(return_total_vnd),0) AS return_total_vnd, COALESCE(SUM(net_revenue_vnd),0) AS net_revenue_vnd, COALESCE(AVG(gross_margin_pct),0) AS gross_margin_pct, COALESCE(SUM(order_count),0) AS order_count, COUNT(DISTINCT store_id) AS active_store_count FROM ${sourceView} WHERE ${where}`,
    values,
  };
}

export function buildRegionRollupSql(query: NormalizedRevenueQuery, effectiveRegion: RegionScope): ParameterizedSql {
  const sourceView = resolveMaterializedView(query.granularity);
  const values: SqlParamValue[] = [];
  const where = appendScopePredicates(query, effectiveRegion, values);
  return {
    text: `SELECT region_code, COUNT(DISTINCT store_id) AS store_count, COALESCE(SUM(gross_revenue_vnd),0) AS gross_revenue_vnd, COALESCE(SUM(net_revenue_vnd),0) AS net_revenue_vnd, COALESCE(SUM(order_count),0) AS order_count FROM ${sourceView} WHERE ${where} GROUP BY region_code ORDER BY net_revenue_vnd DESC`,
    values,
  };
}

export function buildStoreBreakdownSql(
  query: NormalizedRevenueQuery,
  effectiveRegion: RegionScope
): ParameterizedSql {
  const sourceView = resolveMaterializedView(query.granularity);
  const values: SqlParamValue[] = [];
  const where = appendScopePredicates(query, effectiveRegion, values);

  const safeOrderColumn = SORT_COLUMN_SQL.get(query.sortBy);
  if (!safeOrderColumn) throw new Error(`Unsupported sort column: ${String(query.sortBy)}`);
  const safeSortDirection = query.sortDir === "asc" ? "ASC" : "DESC";

  const offset = (query.page - 1) * query.pageSize;
  values.push(query.pageSize, offset);

  const text = `
    WITH aggregated AS (
      SELECT store_id, store_code, store_name, region_code, sales_channel,
        COALESCE(SUM(gross_revenue_vnd), 0) AS gross_revenue_vnd,
        COALESCE(SUM(discount_total_vnd), 0) AS discount_total_vnd,
        COALESCE(SUM(net_revenue_vnd), 0) AS net_revenue_vnd,
        COALESCE(SUM(order_count), 0) AS order_count,
        CASE WHEN SUM(order_count) > 0 THEN SUM(net_revenue_vnd) / SUM(order_count) ELSE 0 END AS avg_order_value_vnd,
        COALESCE(AVG(return_rate_pct), 0) AS return_rate_pct,
        MAX(manager_note) AS manager_note, MAX(bi_dashboard_url) AS bi_dashboard_url
      FROM ${sourceView} WHERE ${where}
      GROUP BY store_id, store_code, store_name, region_code, sales_channel
    )
    SELECT aggregated.*, COUNT(*) OVER() AS total_matching_rows,
      COALESCE(SUM(gross_revenue_vnd) OVER(), 0) AS sum_gross_vnd,
      COALESCE(SUM(discount_total_vnd) OVER(), 0) AS sum_discount_vnd,
      COALESCE(SUM(net_revenue_vnd) OVER(), 0) AS sum_net_vnd,
      COALESCE(SUM(order_count) OVER(), 0) AS sum_orders
    FROM aggregated
    ORDER BY ${safeOrderColumn} ${safeSortDirection}, store_code ASC
    LIMIT $${values.length - 1} OFFSET $${values.length}`.trim();
  return { text, values };
}

function toNum(raw: unknown): number {
  const n = typeof raw === "number" ? raw : Number(raw ?? 0);
  return Number.isFinite(n) ? n : 0;
}

function convertMoney(amountVnd: number, currency: CurrencyCode): number {
  const v = amountVnd * CURRENCY_EXCHANGE_RATES[currency];
  return currency === "VND" ? Math.round(v) : Math.round(v * 100) / 100;
}

export class RevenueQueryService {
  constructor(private readonly db: AnalyticsDbPool) {}

  public async fetchSummary(
    query: NormalizedRevenueQuery,
    effectiveRegion: RegionScope,
    currency: CurrencyCode,
    reportVersion: ReportVersion
  ): Promise<RevenueSummaryResponse> {
    const sSql = buildSummarySql(query, effectiveRegion);
    const rSql = buildRegionRollupSql(query, effectiveRegion);
    const [sRes, rRes] = await Promise.all([
      this.db.query<Record<string, unknown>>(sSql.text, sSql.values),
      this.db.query<Record<string, unknown>>(rSql.text, rSql.values),
    ]);

    const raw = sRes.rows[0];
    const grossVnd = toNum(raw?.gross_revenue_vnd);
    const netVnd = toNum(raw?.net_revenue_vnd);
    const returnVnd = toNum(raw?.return_total_vnd);
    const orderCount = Math.round(toNum(raw?.order_count));
    const totals: RevenueKpiTotals = {
      grossRevenue: convertMoney(grossVnd, currency),
      discountTotal: convertMoney(toNum(raw?.discount_total_vnd), currency),
      returnTotal: convertMoney(returnVnd, currency),
      netRevenue: convertMoney(netVnd, currency),
      grossMarginPct: Math.round(toNum(raw?.gross_margin_pct) * 100) / 100,
      orderCount,
      avgOrderValue: convertMoney(orderCount > 0 ? netVnd / orderCount : 0, currency),
      returnRatePct: grossVnd > 0 ? Math.round((returnVnd / grossVnd) * 10000) / 100 : 0,
      activeStoreCount: Math.round(toNum(raw?.active_store_count)),
    };

    const regions: RegionContributionRow[] = rRes.rows.map((r) => {
      const code = r.region_code as RegionCode;
      const rNet = toNum(r.net_revenue_vnd);
      return {
        regionCode: code,
        regionLabel: REGION_DISPLAY_LABELS[code],
        storeCount: Math.round(toNum(r.store_count)),
        grossRevenue: convertMoney(toNum(r.gross_revenue_vnd), currency),
        netRevenue: convertMoney(rNet, currency),
        orderCount: Math.round(toNum(r.order_count)),
        sharePct: netVnd > 0 ? Math.round((rNet / netVnd) * 10000) / 100 : 0,
      };
    });

    const scopeLabel = REGION_DISPLAY_LABELS[effectiveRegion];
    const commentaryHtml =
      `<span class="rev-scope">${scopeLabel}</span>: <strong>${totals.orderCount.toLocaleString("en-US")}</strong> ` +
      `orders (${query.from} to ${query.to}), margin <strong>${totals.grossMarginPct.toFixed(1)}%</strong>.`;

    return {
      reportVersion,
      currency,
      effectiveRegion,
      dateRange: { from: query.from, to: query.to, granularity: query.granularity },
      generatedAt: new Date().toISOString(),
      commentaryHtml,
      totals,
      regions,
    };
  }

  public async fetchStoreBreakdown(
    query: NormalizedRevenueQuery,
    effectiveRegion: RegionScope,
    currency: CurrencyCode,
    reportVersion: ReportVersion
  ): Promise<RevenueBreakdownResponse> {
    const sql = buildStoreBreakdownSql(query, effectiveRegion);
    const result = await this.db.query<Record<string, unknown>>(sql.text, sql.values);
    const first = result.rows[0];
    const totalItems = first ? Math.round(toNum(first.total_matching_rows)) : 0;

    const items: StoreBreakdownRow[] = result.rows.map((r) => {
      const orders = Math.round(toNum(r.order_count));
      const netVnd = toNum(r.net_revenue_vnd);
      return {
        storeId: String(r.store_id ?? ""),
        storeCode: String(r.store_code ?? ""),
        storeName: String(r.store_name ?? ""),
        regionCode: r.region_code as RegionCode,
        channel: r.sales_channel as Exclude<SalesChannel, "ALL">,
        grossRevenue: convertMoney(toNum(r.gross_revenue_vnd), currency),
        discountTotal: convertMoney(toNum(r.discount_total_vnd), currency),
        netRevenue: convertMoney(netVnd, currency),
        orderCount: orders,
        avgOrderValue: convertMoney(orders > 0 ? netVnd / orders : 0, currency),
        returnRatePct: Math.round(toNum(r.return_rate_pct) * 100) / 100,
        managerNote: typeof r.manager_note === "string" ? r.manager_note : "",
        biDashboardUrl: typeof r.bi_dashboard_url === "string" ? r.bi_dashboard_url : null,
      };
    });

    return {
      reportVersion,
      currency,
      effectiveRegion,
      generatedAt: new Date().toISOString(),
      totals: {
        grossRevenue: convertMoney(toNum(first?.sum_gross_vnd), currency),
        discountTotal: convertMoney(toNum(first?.sum_discount_vnd), currency),
        netRevenue: convertMoney(toNum(first?.sum_net_vnd), currency),
        orderCount: Math.round(toNum(first?.sum_orders)),
      },
      pagination: {
        page: query.page,
        pageSize: query.pageSize,
        totalItems,
        totalPages: Math.max(1, Math.ceil(totalItems / query.pageSize)),
      },
      items,
    };
  }
}

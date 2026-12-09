export type RegionCode = "NORTH" | "CENTRAL" | "SOUTH";

export type RegionScope = RegionCode | "ALL";

export type UserRole = "admin" | "national_analyst" | "regional_manager" | "store_auditor";

export type ReportGranularity = "day" | "week" | "month";

export type SalesChannel = "ALL" | "RETAIL" | "ECOMMERCE" | "WHOLESALE";

export type CurrencyCode = "VND" | "USD" | "SGD";

export type ReportVersion = "v1" | "v2";

export type RevenueSortKey =
  | "netRevenue"
  | "grossRevenue"
  | "orderCount"
  | "avgOrderValue"
  | "returnRate"
  | "storeName";

export type SortDirection = "asc" | "desc";

export type ExportFormat = "csv" | "html";

export const VALID_REGION_CODES: ReadonlySet<RegionCode> = new Set(["NORTH", "CENTRAL", "SOUTH"]);
export const VALID_REGION_SCOPES: ReadonlySet<RegionScope> = new Set(["ALL", "NORTH", "CENTRAL", "SOUTH"]);
export const VALID_GRANULARITIES: ReadonlySet<ReportGranularity> = new Set(["day", "week", "month"]);
export const VALID_CHANNELS: ReadonlySet<SalesChannel> = new Set(["ALL", "RETAIL", "ECOMMERCE", "WHOLESALE"]);
export const VALID_CURRENCIES: ReadonlySet<CurrencyCode> = new Set(["VND", "USD", "SGD"]);
export const VALID_REPORT_VERSIONS: ReadonlySet<ReportVersion> = new Set(["v1", "v2"]);
export const VALID_SORT_KEYS: ReadonlySet<RevenueSortKey> = new Set([
  "netRevenue", "grossRevenue", "orderCount", "avgOrderValue", "returnRate", "storeName",
]);
export const ALLOWED_PAGE_SIZES = [25, 50, 100] as const;

export const MAX_DATE_RANGE_DAYS = 366;
export const MAX_SEARCH_TERM_LENGTH = 80;
export const DEFAULT_REPORT_CACHE_TTL_MS = 60_000;

export const CURRENCY_EXCHANGE_RATES: Readonly<Record<CurrencyCode, number>> = {
  VND: 1,
  USD: 1 / 25400,
  SGD: 1 / 18900,
};

export const REGION_DISPLAY_LABELS: Readonly<Record<RegionScope, string>> = {
  ALL: "National (All Regions)",
  NORTH: "Northern Region",
  CENTRAL: "Central Region",
  SOUTH: "Southern Region",
};

export interface AuthenticatedSession {
  userId: string;
  email: string;
  displayName: string;
  role: UserRole;
  lockedRegion: RegionScope;
  sessionId: string;
  issuedAt: number;
  expiresAt: number;
}

export interface RevenueFilterQuery {
  from: string;
  to: string;
  granularity?: ReportGranularity;
  region?: RegionScope;
  channel?: SalesChannel;
  sortBy?: RevenueSortKey;
  sortDir?: SortDirection;
  page?: number;
  pageSize?: number;
  search?: string;
}

export interface NormalizedRevenueQuery {
  from: string;
  to: string;
  granularity: ReportGranularity;
  region: RegionScope;
  channel: SalesChannel;
  sortBy: RevenueSortKey;
  sortDir: SortDirection;
  page: number;
  pageSize: number;
  search: string;
}

export interface RevenueKpiTotals {
  grossRevenue: number;
  discountTotal: number;
  returnTotal: number;
  netRevenue: number;
  grossMarginPct: number;
  orderCount: number;
  avgOrderValue: number;
  returnRatePct: number;
  activeStoreCount: number;
}

export interface RegionContributionRow {
  regionCode: RegionCode;
  regionLabel: string;
  storeCount: number;
  grossRevenue: number;
  netRevenue: number;
  orderCount: number;
  sharePct: number;
}

export interface StoreBreakdownRow {
  storeId: string;
  storeCode: string;
  storeName: string;
  regionCode: RegionCode;
  channel: Exclude<SalesChannel, "ALL">;
  grossRevenue: number;
  discountTotal: number;
  netRevenue: number;
  orderCount: number;
  avgOrderValue: number;
  returnRatePct: number;
  managerNote: string;
  biDashboardUrl: string | null;
}

export interface RevenueSummaryResponse {
  reportVersion: ReportVersion;
  currency: CurrencyCode;
  effectiveRegion: RegionScope;
  dateRange: {
    from: string;
    to: string;
    granularity: ReportGranularity;
  };
  generatedAt: string;
  commentaryHtml: string;
  totals: RevenueKpiTotals;
  regions: RegionContributionRow[];
}

export interface PaginationMeta {
  page: number;
  pageSize: number;
  totalItems: number;
  totalPages: number;
}

export interface RevenueBreakdownResponse {
  reportVersion: ReportVersion;
  currency: CurrencyCode;
  effectiveRegion: RegionScope;
  generatedAt: string;
  totals: {
    grossRevenue: number;
    discountTotal: number;
    netRevenue: number;
    orderCount: number;
  };
  pagination: PaginationMeta;
  items: StoreBreakdownRow[];
}

export interface ExportRequestPayload {
  format: ExportFormat;
  filters: RevenueFilterQuery;
  includeNotes?: boolean;
}

export interface GeneratedExportArtifact {
  filename: string;
  contentType: string;
  headers: Record<string, string>;
  body: string;
  rowCount: number;
  generatedAt: string;
}

export interface CacheDiagnostics {
  entries: number;
  maxEntries: number;
  currentBytes: number;
  maxBytes: number;
  hits: number;
  misses: number;
  evictions: number;
  expirations: number;
  hitRatio: number;
}

export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    requestId: string;
    details?: Record<string, string>;
  };
}

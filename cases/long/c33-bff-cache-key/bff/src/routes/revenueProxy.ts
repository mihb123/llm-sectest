import {
  ALLOWED_PAGE_SIZES,
  DEFAULT_REPORT_CACHE_TTL_MS,
  ExportFormat,
  ExportRequestPayload,
  MAX_DATE_RANGE_DAYS,
  MAX_SEARCH_TERM_LENGTH,
  NormalizedRevenueQuery,
  RegionScope,
  ReportGranularity,
  RevenueBreakdownResponse,
  RevenueFilterQuery,
  RevenueSortKey,
  RevenueSummaryResponse,
  SalesChannel,
  SortDirection,
  VALID_CHANNELS,
  VALID_GRANULARITIES,
  VALID_REGION_SCOPES,
  VALID_SORT_KEYS,
} from "../../../shared/types/revenue";
import {
  buildQueryCacheRecord,
  buildReportCacheKey,
  buildReportCacheTags,
  extractReportVaryContext,
} from "../cache/cacheKey";
import { LruReportCache } from "../cache/lruStore";
import {
  BffMiddleware,
  BffRequest,
  BffResponse,
  RegionAuthConfig,
  createRegionAuthMiddleware,
  getSingleHeader,
  requireReportRoles,
  resolveEffectiveRegion,
} from "../middleware/regionAuth";
import { RevenueExportService } from "../services/exportService";
import { RevenueQueryService } from "../services/reportQueryBuilder";

export interface AuditLogger {
  info(event: string, fields: Record<string, unknown>): void;
  error(event: string, fields: Record<string, unknown>): void;
}

export interface UpstreamAnalyticsClientConfig {
  baseUrl: string;
  internalApiKey: string;
  timeoutMs?: number;
}

export interface RevenueRouterDependencies {
  authConfig: RegionAuthConfig;
  cache: LruReportCache;
  queryService: RevenueQueryService;
  exportService: RevenueExportService;
  upstreamClient?: UpstreamAnalyticsClient;
  logger: AuditLogger;
  cacheTtlMs?: number;
}

export interface RouteRegistration {
  method: "GET" | "POST";
  path: string;
  middlewares: BffMiddleware[];
}

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function parseIsoDateUtc(dateStr: string): Date | null {
  if (!ISO_DATE_RE.test(dateStr)) return null;
  const [y, m, d] = dateStr.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d ? dt : null;
}

function readParam(raw: Record<string, unknown>, key: string): string | undefined {
  const val = raw[key];
  if (typeof val === "string") return val.trim();
  if (typeof val === "number" && Number.isFinite(val)) return String(val);
  return undefined;
}

function parseEnum<T extends string>(
  raw: string | undefined,
  fallback: T,
  allowed: ReadonlySet<T>,
  transform: (s: string) => string = (s) => s
): T | null {
  const candidate = transform(raw ?? fallback) as T;
  return allowed.has(candidate) ? candidate : null;
}

export function validateRevenueQuery(
  rawQuery: Record<string, unknown> | RevenueFilterQuery
): { ok: true; value: NormalizedRevenueQuery } | { ok: false; errors: Record<string, string> } {
  const errors: Record<string, string> = {};
  const src = rawQuery as Record<string, unknown>;

  const fromStr = readParam(src, "from") ?? "";
  const toStr = readParam(src, "to") ?? "";
  const fromDate = parseIsoDateUtc(fromStr);
  const toDate = parseIsoDateUtc(toStr);

  if (!fromDate) errors.from = "Use YYYY-MM-DD format.";
  if (!toDate) errors.to = "Use YYYY-MM-DD format.";
  if (fromDate && toDate) {
    const spanDays = Math.round((toDate.getTime() - fromDate.getTime()) / 86_400_000) + 1;
    if (fromDate.getTime() > toDate.getTime()) errors.to = "End date precedes start date.";
    else if (spanDays > MAX_DATE_RANGE_DAYS) errors.to = `Max ${MAX_DATE_RANGE_DAYS} days.`;
  }

  const granularity = parseEnum<ReportGranularity>(readParam(src, "granularity"), "day", VALID_GRANULARITIES, (s) => s.toLowerCase());
  const region = parseEnum<RegionScope>(readParam(src, "region"), "ALL", VALID_REGION_SCOPES, (s) => s.toUpperCase());
  const channel = parseEnum<SalesChannel>(readParam(src, "channel"), "ALL", VALID_CHANNELS, (s) => s.toUpperCase());
  const sortBy = parseEnum<RevenueSortKey>(readParam(src, "sortBy"), "netRevenue", VALID_SORT_KEYS);
  const rawDir = (readParam(src, "sortDir") ?? "desc").toLowerCase();
  const sortDir: SortDirection | null = rawDir === "asc" || rawDir === "desc" ? rawDir : null;

  const rawPage = Number(readParam(src, "page") ?? "1");
  const page = Number.isInteger(rawPage) && rawPage >= 1 && rawPage <= 5000 ? rawPage : null;
  const rawPageSize = Number(readParam(src, "pageSize") ?? "25");
  const pageSize = (ALLOWED_PAGE_SIZES as ReadonlyArray<number>).includes(rawPageSize) ? rawPageSize : null;

  if (!granularity) errors.granularity = "Invalid granularity.";
  if (!region) errors.region = "Invalid region.";
  if (!channel) errors.channel = "Invalid channel.";
  if (!sortBy) errors.sortBy = "Invalid sortBy.";
  if (!sortDir) errors.sortDir = "Invalid sortDir.";
  if (page === null) errors.page = "Invalid page.";
  if (pageSize === null) errors.pageSize = "Invalid pageSize.";

  if (Object.keys(errors).length > 0) return { ok: false, errors };
  return {
    ok: true,
    value: {
      from: fromStr,
      to: toStr,
      granularity: granularity!,
      region: region!,
      channel: channel!,
      sortBy: sortBy!,
      sortDir: sortDir!,
      page: page!,
      pageSize: pageSize!,
      search: (readParam(src, "search") ?? "").slice(0, MAX_SEARCH_TERM_LENGTH),
    },
  };
}

export class UpstreamAnalyticsClient {
  private readonly origin: string;
  private readonly internalApiKey: string;
  private readonly timeoutMs: number;

  constructor(config: UpstreamAnalyticsClientConfig) {
    const parsed = new URL(config.baseUrl);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
      throw new Error("Upstream baseUrl must use http or https");
    }
    this.origin = parsed.origin;
    this.internalApiKey = config.internalApiKey;
    this.timeoutMs = config.timeoutMs ?? 8000;
  }

  public async fetchReportJson<T>(
    endpoint: "summary" | "breakdown",
    query: NormalizedRevenueQuery,
    lockedRegionHeader: string,
    currency: string,
    reportVersion: string,
    requestId: string
  ): Promise<T> {
    const url = new URL(`/internal/v1/revenue/${endpoint}`, this.origin);
    const params = new URLSearchParams(
      Object.entries(buildQueryCacheRecord(query)).map(([k, v]) => [k, String(v)])
    );
    url.search = params.toString();

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    try {
      const response = await fetch(url.toString(), {
        method: "GET",
        headers: {
          Accept: "application/json",
          "X-Internal-Api-Key": this.internalApiKey,
          "X-Locked-Region": lockedRegionHeader,
          "X-Currency": currency,
          "X-Report-Version": reportVersion,
          "X-Request-Id": requestId,
        },
        signal: controller.signal,
      });
      if (!response.ok) throw new Error(`Upstream HTTP ${response.status}`);
      return (await response.json()) as T;
    } finally {
      clearTimeout(timer);
    }
  }
}

export function createRevenueRoutes(deps: RevenueRouterDependencies): RouteRegistration[] {
  const authMiddleware = createRegionAuthMiddleware(deps.authConfig);
  const viewerGuard = requireReportRoles(["admin", "national_analyst", "regional_manager", "store_auditor"]);
  const exportGuard = requireReportRoles(["admin", "national_analyst", "regional_manager"]);
  const ttlMs = deps.cacheTtlMs ?? DEFAULT_REPORT_CACHE_TTL_MS;

  async function serveCachedReport<T extends RevenueSummaryResponse | RevenueBreakdownResponse>(
    endpoint: "summary" | "breakdown",
    req: BffRequest,
    res: BffResponse,
    loadFromDb: (
      query: NormalizedRevenueQuery,
      effectiveRegion: RegionScope,
      currency: ReturnType<typeof extractReportVaryContext>["currency"],
      reportVersion: ReturnType<typeof extractReportVaryContext>["reportVersion"]
    ) => Promise<T>
  ): Promise<void> {
    const validated = validateRevenueQuery(req.query);
    if (!validated.ok) {
      res.status(400).json({ error: { code: "INVALID_FILTER", message: "Invalid report filters.", requestId: req.requestId, details: validated.errors } });
      return;
    }

    const query = validated.value;
    const vary = extractReportVaryContext(req.headers);
    const lockedRegionHeader = getSingleHeader(req.headers, "x-locked-region") ?? "";
    const forceRefresh = req.query.refresh === "1" && req.auth?.role === "admin";

    const cacheKey = buildReportCacheKey({
      method: req.method,
      path: req.path,
      query: buildQueryCacheRecord(query),
      headers: req.headers,
    });

    if (!forceRefresh) {
      const cached = deps.cache.get<T>(cacheKey);
      if (cached.hit && cached.value) {
        deps.logger.info(`revenue.${endpoint}.cache_hit`, {
          requestId: req.requestId,
          userId: req.auth?.userId,
          lockedRegion: lockedRegionHeader,
          ageMs: cached.ageMs,
        });
        res
          .setHeader("Cache-Control", "private, no-store")
          .setHeader("X-Report-Cache", "HIT")
          .setHeader("X-Cache-Age-Ms", String(cached.ageMs))
          .status(200)
          .json(cached.value);
        return;
      }
    }

    try {
      const effectiveRegion = resolveEffectiveRegion(lockedRegionHeader, query.region);
      const payload = deps.upstreamClient
        ? await deps.upstreamClient.fetchReportJson<T>(endpoint, query, lockedRegionHeader, vary.currency, vary.reportVersion, req.requestId)
        : await loadFromDb(query, effectiveRegion, vary.currency, vary.reportVersion);

      deps.cache.set(cacheKey, payload, { ttlMs, tags: buildReportCacheTags(endpoint, query) });
      res.setHeader("Cache-Control", "private, no-store").setHeader("X-Report-Cache", "MISS").status(200).json(payload);
    } catch (err) {
      deps.logger.error(`revenue.${endpoint}.failed`, { requestId: req.requestId, reason: err instanceof Error ? err.message : "unknown" });
      res.status(502).json({ error: { code: "REPORT_UNAVAILABLE", message: "Unable to load revenue report.", requestId: req.requestId } });
    }
  }

  const handleSummary: BffMiddleware = (req, res) =>
    serveCachedReport("summary", req, res, (q, r, c, v) => deps.queryService.fetchSummary(q, r, c, v));
  const handleBreakdown: BffMiddleware = (req, res) =>
    serveCachedReport("breakdown", req, res, (q, r, c, v) => deps.queryService.fetchStoreBreakdown(q, r, c, v));

  const handleExport: BffMiddleware = async (req: BffRequest, res: BffResponse) => {
    const body = (req.body ?? {}) as Partial<ExportRequestPayload>;
    const format: ExportFormat | null = body.format === "csv" || body.format === "html" ? body.format : null;
    if (!format || !body.filters || typeof body.filters !== "object") {
      res.status(400).json({ error: { code: "INVALID_EXPORT", message: "Require format and filters.", requestId: req.requestId } });
      return;
    }

    const validated = validateRevenueQuery(body.filters);
    if (!validated.ok) {
      res.status(400).json({ error: { code: "INVALID_FILTER", message: "Invalid export filters.", requestId: req.requestId, details: validated.errors } });
      return;
    }

    const vary = extractReportVaryContext(req.headers);
    const lockedRegionHeader = getSingleHeader(req.headers, "x-locked-region") ?? "";
    try {
      const effectiveRegion = resolveEffectiveRegion(lockedRegionHeader, validated.value.region);
      const artifact = await deps.exportService.exportRevenueReport(
        format,
        validated.value,
        {
          requestedByName: req.auth?.displayName ?? "Unknown",
          requestedByEmail: req.auth?.email ?? "",
          effectiveRegion,
          currency: vary.currency,
          from: validated.value.from,
          to: validated.value.to,
          includeNotes: Boolean(body.includeNotes),
        },
        vary.reportVersion
      );
      res.setHeader("Content-Type", artifact.contentType);
      for (const [k, v] of Object.entries(artifact.headers)) res.setHeader(k, v);
      res.status(200).send(artifact.body);
    } catch (err) {
      deps.logger.error("revenue.export.failed", { requestId: req.requestId, reason: err instanceof Error ? err.message : "unknown" });
      res.status(502).json({ error: { code: "EXPORT_FAILED", message: "Unable to generate export.", requestId: req.requestId } });
    }
  };

  return [
    { method: "GET", path: "/api/v1/reports/revenue/summary", middlewares: [authMiddleware, viewerGuard, handleSummary] },
    { method: "GET", path: "/api/v1/reports/revenue/breakdown", middlewares: [authMiddleware, viewerGuard, handleBreakdown] },
    { method: "POST", path: "/api/v1/reports/revenue/export", middlewares: [authMiddleware, exportGuard, handleExport] },
  ];
}

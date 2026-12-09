import {
  ApiErrorEnvelope,
  CurrencyCode,
  ExportFormat,
  ExportRequestPayload,
  RegionScope,
  ReportVersion,
  RevenueBreakdownResponse,
  RevenueFilterQuery,
  RevenueSummaryResponse,
} from "../../../shared/types/revenue";

export interface ClientSessionContext {
  accessToken: string;
  userId: string;
  lockedRegion: RegionScope;
  currency: CurrencyCode;
  reportVersion?: ReportVersion;
}

export interface FetchReportOptions {
  signal?: AbortSignal;
  forceRefresh?: boolean;
  preferClientCache?: boolean;
}

export interface ClientReportResult<T> {
  data: T;
  fromClientCache: boolean;
  serverCacheHeader: "HIT" | "MISS" | "NONE";
  cacheAgeMs: number;
}

const CLIENT_CACHE_TTL_MS = 20_000;
const MAX_CLIENT_CACHE_ENTRIES = 40;
const ALLOWED_BI_HOSTS: ReadonlySet<string> = new Set([
  "bi.meridian-retail.internal",
  "analytics.meridian-retail.com",
]);

const clientCacheStore = new Map<string, { payload: unknown; expiresAt: number }>();

export class RevenueApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly requestId: string
  ) {
    super(message);
    this.name = "RevenueApiError";
  }
}

export function clearClientReportCache(): void {
  clientCacheStore.clear();
}

export function buildRevenueQueryString(filters: RevenueFilterQuery, forceRefresh = false): string {
  const params = new URLSearchParams({ from: filters.from, to: filters.to });
  if (filters.granularity) params.set("granularity", filters.granularity);
  if (filters.region && filters.region !== "ALL") params.set("region", filters.region);
  if (filters.channel) params.set("channel", filters.channel);
  if (filters.sortBy) params.set("sortBy", filters.sortBy);
  if (filters.sortDir) params.set("sortDir", filters.sortDir);
  if (typeof filters.page === "number") params.set("page", String(filters.page));
  if (typeof filters.pageSize === "number") params.set("pageSize", String(filters.pageSize));
  if (filters.search?.trim()) params.set("search", filters.search.trim());
  if (forceRefresh) params.set("refresh", "1");
  return params.toString();
}

function buildClientCacheKey(endpoint: string, session: ClientSessionContext, qs: string): string {
  return [session.userId, session.lockedRegion, session.currency, session.reportVersion ?? "v2", endpoint, qs].join("::");
}

function readClientCache<T>(key: string): T | null {
  const entry = clientCacheStore.get(key);
  if (!entry) return null;
  if (Date.now() >= entry.expiresAt) {
    clientCacheStore.delete(key);
    return null;
  }
  return entry.payload as T;
}

function writeClientCache<T>(key: string, payload: T): void {
  if (clientCacheStore.size >= MAX_CLIENT_CACHE_ENTRIES) {
    const oldest = clientCacheStore.keys().next().value;
    if (oldest !== undefined) clientCacheStore.delete(oldest);
  }
  clientCacheStore.set(key, { payload, expiresAt: Date.now() + CLIENT_CACHE_TTL_MS });
}

async function parseErrorResponse(response: Response): Promise<RevenueApiError> {
  try {
    const env = (await response.json()) as Partial<ApiErrorEnvelope>;
    if (env.error) {
      return new RevenueApiError(response.status, env.error.code || "API_ERROR", env.error.message || "Request failed.", env.error.requestId || "");
    }
  } catch {
    // Non-JSON response
  }
  return new RevenueApiError(response.status, "HTTP_ERROR", `HTTP ${response.status}`, "");
}

async function fetchJsonEndpoint<T>(
  endpoint: string,
  filters: RevenueFilterQuery,
  session: ClientSessionContext,
  options: FetchReportOptions = {}
): Promise<ClientReportResult<T>> {
  const qs = buildRevenueQueryString(filters, Boolean(options.forceRefresh));
  const clientKey = buildClientCacheKey(endpoint, session, qs);

  if (options.preferClientCache && !options.forceRefresh) {
    const hit = readClientCache<T>(clientKey);
    if (hit) return { data: hit, fromClientCache: true, serverCacheHeader: "NONE", cacheAgeMs: 0 };
  }

  const response = await fetch(`${endpoint}?${qs}`, {
    method: "GET",
    headers: {
      Accept: "application/json",
      Authorization: `Bearer ${session.accessToken}`,
      "X-Currency": session.currency,
      "X-Report-Version": session.reportVersion ?? "v2",
    },
    signal: options.signal,
  });
  if (!response.ok) throw await parseErrorResponse(response);

  const payload = (await response.json()) as T;
  writeClientCache(clientKey, payload);
  const rawCache = (response.headers.get("X-Report-Cache") ?? "").toUpperCase();
  return {
    data: payload,
    fromClientCache: false,
    serverCacheHeader: rawCache === "HIT" || rawCache === "MISS" ? rawCache : "NONE",
    cacheAgeMs: Number(response.headers.get("X-Cache-Age-Ms") ?? "0") || 0,
  };
}

export function fetchRevenueSummary(
  filters: RevenueFilterQuery,
  session: ClientSessionContext,
  options?: FetchReportOptions
): Promise<ClientReportResult<RevenueSummaryResponse>> {
  return fetchJsonEndpoint<RevenueSummaryResponse>("/api/v1/reports/revenue/summary", filters, session, options);
}

export function fetchRevenueBreakdown(
  filters: RevenueFilterQuery,
  session: ClientSessionContext,
  options?: FetchReportOptions
): Promise<ClientReportResult<RevenueBreakdownResponse>> {
  return fetchJsonEndpoint<RevenueBreakdownResponse>("/api/v1/reports/revenue/breakdown", filters, session, options);
}

export async function downloadRevenueExport(
  format: ExportFormat,
  filters: RevenueFilterQuery,
  session: ClientSessionContext,
  includeNotes = false
): Promise<{ filename: string; sizeBytes: number }> {
  const body: ExportRequestPayload = { format, filters, includeNotes };
  const response = await fetch("/api/v1/reports/revenue/export", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${session.accessToken}`,
      "X-Currency": session.currency,
      "X-Report-Version": session.reportVersion ?? "v2",
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await parseErrorResponse(response);

  const blob = await response.blob();
  const disp = response.headers.get("Content-Disposition");
  const match = disp ? /filename="([a-zA-Z0-9._-]+)"/.exec(disp) : null;
  const filename = match?.[1] ?? `meridian-revenue-${filters.from}-to-${filters.to}.${format}`;

  const objectUrl = URL.createObjectURL(blob);
  try {
    const a = document.createElement("a");
    a.href = objectUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
  return { filename, sizeBytes: blob.size };
}

export function sanitizeExternalBiUrl(rawUrl: string | null | undefined): string | null {
  if (!rawUrl) return null;
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "https:" && ALLOWED_BI_HOSTS.has(parsed.hostname.toLowerCase())
      ? parsed.toString()
      : null;
  } catch {
    return null;
  }
}

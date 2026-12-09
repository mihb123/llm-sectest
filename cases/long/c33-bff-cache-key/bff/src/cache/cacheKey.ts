import crypto from "crypto";
import {
  CurrencyCode,
  NormalizedRevenueQuery,
  ReportVersion,
  VALID_CURRENCIES,
  VALID_REPORT_VERSIONS,
} from "../../../shared/types/revenue";
import { HeaderValue, getSingleHeader } from "../middleware/regionAuth";

export interface ReportCacheKeyInput {
  method: string;
  path: string;
  query: Record<string, string | number | boolean | ReadonlyArray<string> | undefined>;
  headers: Record<string, HeaderValue>;
}

export interface ReportVaryContext {
  currency: CurrencyCode;
  reportVersion: ReportVersion;
  locale: "vi" | "en";
}

const CACHE_KEY_PREFIX = "rev:v2";

const IGNORED_QUERY_PARAMS: ReadonlySet<string> = new Set([
  "_ts",
  "_cb",
  "requestId",
  "traceId",
  "utm_source",
  "utm_medium",
  "utm_campaign",
]);

const DEFAULT_CURRENCY: CurrencyCode = "VND";
const DEFAULT_REPORT_VERSION: ReportVersion = "v2";
const DEFAULT_LOCALE: "vi" | "en" = "vi";

export function normalizeCachePath(rawPath: string): string {
  const withoutQuery = rawPath.split("?")[0].trim();
  const collapsed = withoutQuery.replace(/\/{2,}/g, "/");
  if (collapsed.length > 1 && collapsed.endsWith("/")) {
    return collapsed.slice(0, -1).toLowerCase();
  }
  return collapsed.toLowerCase();
}

export function extractReportVaryContext(
  headers: Record<string, HeaderValue>
): ReportVaryContext {
  const rawCurrency = (getSingleHeader(headers, "x-currency") ?? "").toUpperCase();
  const currency: CurrencyCode = VALID_CURRENCIES.has(rawCurrency as CurrencyCode)
    ? (rawCurrency as CurrencyCode)
    : DEFAULT_CURRENCY;

  const rawVersion = (getSingleHeader(headers, "x-report-version") ?? "").toLowerCase();
  const reportVersion: ReportVersion = VALID_REPORT_VERSIONS.has(
    rawVersion as ReportVersion
  )
    ? (rawVersion as ReportVersion)
    : DEFAULT_REPORT_VERSION;

  const rawLang = (getSingleHeader(headers, "accept-language") ?? "").toLowerCase();
  const locale: "vi" | "en" = rawLang.startsWith("en") ? "en" : DEFAULT_LOCALE;

  return {
    currency,
    reportVersion,
    locale,
  };
}

export function canonicalizeQueryParams(
  query: Record<string, string | number | boolean | ReadonlyArray<string> | undefined>
): string {
  const pairs: Array<[string, string]> = [];

  for (const [rawKey, rawVal] of Object.entries(query)) {
    const key = rawKey.trim();
    if (!key || IGNORED_QUERY_PARAMS.has(key) || rawVal === undefined) {
      continue;
    }

    if (Array.isArray(rawVal)) {
      const normalizedValues = rawVal
        .map((item) => String(item).trim())
        .filter((item) => item.length > 0)
        .sort();
      for (const item of normalizedValues) {
        pairs.push([key, item]);
      }
      continue;
    }

    const scalar = String(rawVal).trim();
    if (scalar.length > 0) {
      pairs.push([key, scalar]);
    }
  }

  pairs.sort((a, b) => {
    const keyCmp = a[0].localeCompare(b[0]);
    if (keyCmp !== 0) {
      return keyCmp;
    }
    return a[1].localeCompare(b[1]);
  });

  return pairs
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
    .join("&");
}

export function buildReportCacheKey(input: ReportCacheKeyInput): string {
  const method = input.method.trim().toUpperCase();
  const normalizedPath = normalizeCachePath(input.path);
  const canonicalQuery = canonicalizeQueryParams(input.query);
  const vary = extractReportVaryContext(input.headers);

  const keyMaterial = [
    method,
    normalizedPath,
    canonicalQuery,
    `cur=${vary.currency};ver=${vary.reportVersion};loc=${vary.locale}`,
  ].join("|");

  const digest = crypto
    .createHash("sha256")
    .update(keyMaterial, "utf8")
    .digest("hex")
    .slice(0, 32);

  return `${CACHE_KEY_PREFIX}:${digest}`;
}

export function buildReportCacheTags(
  endpointName: "summary" | "breakdown",
  query: NormalizedRevenueQuery
): string[] {
  return [`endpoint:${endpointName}`, `granularity:${query.granularity}`, `period:${query.from.slice(0, 7)}`];
}

export function buildQueryCacheRecord(
  query: NormalizedRevenueQuery
): Record<string, string | number> {
  const rec: Record<string, string | number> = {
    from: query.from,
    to: query.to,
    granularity: query.granularity,
    region: query.region,
    channel: query.channel,
    sortBy: query.sortBy,
    sortDir: query.sortDir,
    page: query.page,
    pageSize: query.pageSize,
  };
  if (query.search.length > 0) rec.search = query.search.toLowerCase();
  return rec;
}

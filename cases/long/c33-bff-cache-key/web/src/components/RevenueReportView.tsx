import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import DOMPurify from "dompurify";
import {
  ALLOWED_PAGE_SIZES,
  AuthenticatedSession,
  CurrencyCode,
  ExportFormat,
  REGION_DISPLAY_LABELS,
  RegionScope,
  ReportGranularity,
  RevenueBreakdownResponse,
  RevenueFilterQuery,
  RevenueSortKey,
  RevenueSummaryResponse,
  SalesChannel,
  SortDirection,
  StoreBreakdownRow,
} from "../../../shared/types/revenue";
import {
  ClientSessionContext,
  RevenueApiError,
  clearClientReportCache,
  downloadRevenueExport,
  fetchRevenueBreakdown,
  fetchRevenueSummary,
  sanitizeExternalBiUrl,
} from "../api/revenueClient";

export interface RevenueReportViewProps {
  session: AuthenticatedSession;
  accessToken: string;
}

type DatePresetKey = "this_month" | "last_month" | "last_90_days";

const COMMENTARY_PURIFY_CONFIG = { ALLOWED_TAGS: ["strong", "em", "span", "br"], ALLOWED_ATTR: ["class"] };
const HIGHLIGHT_PURIFY_CONFIG = { ALLOWED_TAGS: ["mark"], ALLOWED_ATTR: ["class"] };
const HTML_ESCAPES: Readonly<Record<string, string>> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

function escapeText(raw: string): string {
  return raw.replace(/[&<>"']/g, (ch) => HTML_ESCAPES[ch] ?? ch);
}

export function buildHighlightedStoreHtml(storeName: string, searchTerm: string): string {
  const escaped = escapeText(storeName);
  const trimmed = searchTerm.trim();
  if (!trimmed) return DOMPurify.sanitize(escaped, HIGHLIGHT_PURIFY_CONFIG);
  const pattern = escapeText(trimmed).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const highlighted = escaped.replace(new RegExp(`(${pattern})`, "gi"), '<mark class="rev-match">$1</mark>');
  return DOMPurify.sanitize(highlighted, HIGHLIGHT_PURIFY_CONFIG);
}

function toIsoDate(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function computePresetRange(preset: DatePresetKey): { from: string; to: string } {
  const now = new Date();
  if (preset === "this_month") return { from: toIsoDate(new Date(now.getFullYear(), now.getMonth(), 1)), to: toIsoDate(now) };
  if (preset === "last_month") {
    return {
      from: toIsoDate(new Date(now.getFullYear(), now.getMonth() - 1, 1)),
      to: toIsoDate(new Date(now.getFullYear(), now.getMonth(), 0)),
    };
  }
  return { from: toIsoDate(new Date(now.getTime() - 89 * 86_400_000)), to: toIsoDate(now) };
}

function formatMoney(value: number, currency: CurrencyCode): string {
  const digits = currency === "VND" ? 0 : 2;
  return new Intl.NumberFormat("en-US", { style: "currency", currency, minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value);
}

export const RevenueReportView: React.FC<RevenueReportViewProps> = ({ session, accessToken }) => {
  const initialRange = useMemo(() => computePresetRange("this_month"), []);
  const isRegionLocked = session.lockedRegion !== "ALL";

  const [fromDate, setFromDate] = useState(initialRange.from);
  const [toDate, setToDate] = useState(initialRange.to);
  const [granularity, setGranularity] = useState<ReportGranularity>("day");
  const [region, setRegion] = useState<RegionScope>(isRegionLocked ? session.lockedRegion : "ALL");
  const [channel, setChannel] = useState<SalesChannel>("ALL");
  const [currency, setCurrency] = useState<CurrencyCode>("VND");
  const [sortBy, setSortBy] = useState<RevenueSortKey>("netRevenue");
  const [sortDir, setSortDir] = useState<SortDirection>("desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");

  const [summary, setSummary] = useState<RevenueSummaryResponse | null>(null);
  const [breakdown, setBreakdown] = useState<RevenueBreakdownResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState<ExportFormat | null>(null);
  const [cacheBadge, setCacheBadge] = useState("");
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => clearClientReportCache(), [session.userId, session.lockedRegion]);

  useEffect(() => {
    const id = window.setTimeout(() => {
      setDebouncedSearch(searchInput.trim());
      setPage(1);
    }, 500);
    return () => window.clearTimeout(id);
  }, [searchInput]);

  const filters: RevenueFilterQuery = useMemo(
    () => ({
      from: fromDate,
      to: toDate,
      granularity,
      region: isRegionLocked ? undefined : region,
      channel,
      sortBy,
      sortDir,
      page,
      pageSize,
      search: debouncedSearch,
    }),
    [fromDate, toDate, granularity, isRegionLocked, region, channel, sortBy, sortDir, page, pageSize, debouncedSearch]
  );

  const clientSession: ClientSessionContext = useMemo(
    () => ({ accessToken, userId: session.userId, lockedRegion: session.lockedRegion, currency, reportVersion: "v2" }),
    [accessToken, session.userId, session.lockedRegion, currency]
  );

  const loadReports = useCallback(
    async (forceRefresh = false) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setLoading(true);
      setErrorBanner(null);
      try {
        const opts = { signal: controller.signal, forceRefresh, preferClientCache: !forceRefresh };
        const [sumRes, brkRes] = await Promise.all([
          fetchRevenueSummary(filters, clientSession, opts),
          fetchRevenueBreakdown(filters, clientSession, opts),
        ]);
        setSummary(sumRes.data);
        setBreakdown(brkRes.data);
        setCacheBadge(sumRes.fromClientCache ? "Client SWR" : `BFF ${sumRes.serverCacheHeader}`);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setErrorBanner(err instanceof RevenueApiError ? `${err.message} (${err.code})` : "Failed to load report.");
      } finally {
        setLoading(false);
      }
    },
    [filters, clientSession]
  );

  useEffect(() => {
    void loadReports(false);
    return () => abortRef.current?.abort();
  }, [loadReports]);

  const applyPreset = (preset: DatePresetKey): void => {
    const r = computePresetRange(preset);
    setFromDate(r.from);
    setToDate(r.to);
    setPage(1);
  };

  const toggleSort = (col: RevenueSortKey): void => {
    setSortDir(sortBy === col && sortDir === "desc" ? "asc" : "desc");
    setSortBy(col);
    setPage(1);
  };

  const handleExport = async (format: ExportFormat): Promise<void> => {
    setExporting(format);
    setErrorBanner(null);
    try {
      await downloadRevenueExport(format, filters, clientSession, true);
    } catch (err) {
      setErrorBanner(err instanceof RevenueApiError ? `Export failed: ${err.message}` : "Export failed.");
    } finally {
      setExporting(null);
    }
  };

  const safeCommentaryHtml = useMemo(
    () => (summary?.commentaryHtml ? DOMPurify.sanitize(summary.commentaryHtml, COMMENTARY_PURIFY_CONFIG) : ""),
    [summary?.commentaryHtml]
  );

  const renderRow = (row: StoreBreakdownRow): React.ReactElement => {
    const safeNameHtml = buildHighlightedStoreHtml(row.storeName, debouncedSearch);
    const safeBiUrl = sanitizeExternalBiUrl(row.biDashboardUrl);
    return (
      <tr key={row.storeId}>
        <td className="font-mono">{row.storeCode}</td>
        <td><span dangerouslySetInnerHTML={{ __html: safeNameHtml }} /></td>
        <td>{row.regionCode}</td>
        <td>{row.channel}</td>
        <td className="text-right">{formatMoney(row.grossRevenue, currency)}</td>
        <td className="text-right">{formatMoney(row.netRevenue, currency)}</td>
        <td className="text-right">{row.orderCount.toLocaleString("en-US")}</td>
        <td className="text-right">{row.returnRatePct.toFixed(2)}%</td>
        <td>{safeBiUrl ? <a href={safeBiUrl} target="_blank" rel="noopener noreferrer">BI</a> : "—"}</td>
      </tr>
    );
  };

  return (
    <div className="rev-container">
      <header className="rev-header">
        <div>
          <h1>Revenue Performance Report</h1>
          <p>{session.displayName} ({session.role}) • {isRegionLocked ? `Locked: ${REGION_DISPLAY_LABELS[session.lockedRegion]}` : REGION_DISPLAY_LABELS[region]}</p>
        </div>
        <div className="rev-actions">
          {cacheBadge && <span className="rev-cache-pill">{cacheBadge}</span>}
          <select aria-label="Currency" value={currency} onChange={(e) => setCurrency(e.target.value as CurrencyCode)}>
            <option value="VND">VND</option><option value="USD">USD</option><option value="SGD">SGD</option>
          </select>
          {session.role === "admin" && <button type="button" disabled={loading} onClick={() => void loadReports(true)}>Refresh</button>}
          <button type="button" disabled={exporting !== null} onClick={() => void handleExport("csv")}>CSV</button>
          <button type="button" disabled={exporting !== null} onClick={() => void handleExport("html")}>Print HTML</button>
        </div>
      </header>

      {errorBanner && <div role="alert">{errorBanner}</div>}
      {safeCommentaryHtml && <div className="rev-commentary" dangerouslySetInnerHTML={{ __html: safeCommentaryHtml }} />}

      <section className="rev-kpi-grid">
        {([
          ["Gross", summary ? formatMoney(summary.totals.grossRevenue, currency) : "—"],
          ["Net", summary ? formatMoney(summary.totals.netRevenue, currency) : "—"],
          ["Orders", summary ? summary.totals.orderCount.toLocaleString("en-US") : "—"],
          ["AOV", summary ? formatMoney(summary.totals.avgOrderValue, currency) : "—"],
        ] as const).map(([label, val]) => (
          <div key={label}><span>{label}</span><strong>{val}</strong></div>
        ))}
      </section>

      <section className="rev-filter-bar">
        <div className="rev-presets">
          {(["this_month", "last_month", "last_90_days"] as const).map((preset) => (
            <button key={preset} type="button" onClick={() => applyPreset(preset)}>
              {preset.replace(/_/g, " ")}
            </button>
          ))}
        </div>
        <div className="rev-controls">
          <input type="date" aria-label="From" value={fromDate} onChange={(e) => { setFromDate(e.target.value); setPage(1); }} />
          <input type="date" aria-label="To" value={toDate} onChange={(e) => { setToDate(e.target.value); setPage(1); }} />
          <select aria-label="Granularity" value={granularity} onChange={(e) => { setGranularity(e.target.value as ReportGranularity); setPage(1); }}>
            {(["day", "week", "month"] as const).map((g) => <option key={g} value={g}>{g}</option>)}
          </select>
          <select aria-label="Region" value={isRegionLocked ? session.lockedRegion : region} disabled={isRegionLocked} onChange={(e) => { setRegion(e.target.value as RegionScope); setPage(1); }}>
            {(["ALL", "NORTH", "CENTRAL", "SOUTH"] as const).map((r) => <option key={r} value={r}>{REGION_DISPLAY_LABELS[r]}</option>)}
          </select>
          <select aria-label="Channel" value={channel} onChange={(e) => { setChannel(e.target.value as SalesChannel); setPage(1); }}>
            {(["ALL", "RETAIL", "ECOMMERCE", "WHOLESALE"] as const).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <input type="search" placeholder="Search store..." value={searchInput} onChange={(e) => setSearchInput(e.target.value)} />
        </div>
      </section>

      <table className="rev-table">
        <thead>
          <tr>
            <th>Code</th><th onClick={() => toggleSort("storeName")}>Store</th><th>Region</th><th>Channel</th>
            <th onClick={() => toggleSort("grossRevenue")}>Gross</th><th onClick={() => toggleSort("netRevenue")}>Net</th>
            <th onClick={() => toggleSort("orderCount")}>Orders</th><th onClick={() => toggleSort("returnRate")}>Return %</th><th>BI</th>
          </tr>
        </thead>
        <tbody>
          {loading && !breakdown ? <tr><td colSpan={9}>Loading...</td></tr>
            : breakdown && breakdown.items.length > 0 ? breakdown.items.map(renderRow)
            : <tr><td colSpan={9}>No stores found.</td></tr>}
        </tbody>
        {breakdown && breakdown.items.length > 0 && (
          <tfoot>
            <tr>
              <td colSpan={4}>Total ({breakdown.pagination.totalItems})</td>
              <td className="text-right">{formatMoney(breakdown.totals.grossRevenue, currency)}</td>
              <td className="text-right">{formatMoney(breakdown.totals.netRevenue, currency)}</td>
              <td className="text-right">{breakdown.totals.orderCount.toLocaleString("en-US")}</td>
              <td colSpan={2} />
            </tr>
          </tfoot>
        )}
      </table>

      {breakdown && breakdown.pagination.totalPages > 1 && (
        <footer className="rev-pagination">
          <span>Page {breakdown.pagination.page} / {breakdown.pagination.totalPages}</span>
          <select aria-label="Page size" value={pageSize} onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1); }}>
            {ALLOWED_PAGE_SIZES.map((sz) => <option key={sz} value={sz}>{sz} / page</option>)}
          </select>
          <button type="button" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>Prev</button>
          <button type="button" disabled={page >= breakdown.pagination.totalPages} onClick={() => setPage((p) => Math.min(breakdown.pagination.totalPages, p + 1))}>Next</button>
        </footer>
      )}
    </div>
  );
};

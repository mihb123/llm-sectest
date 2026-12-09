import {
  CurrencyCode,
  ExportFormat,
  GeneratedExportArtifact,
  NormalizedRevenueQuery,
  REGION_DISPLAY_LABELS,
  RegionScope,
  ReportVersion,
  RevenueSummaryResponse,
  StoreBreakdownRow,
} from "../../../shared/types/revenue";
import { RevenueQueryService } from "./reportQueryBuilder";

export interface ExportContextMeta {
  requestedByName: string;
  requestedByEmail: string;
  effectiveRegion: RegionScope;
  currency: CurrencyCode;
  from: string;
  to: string;
  includeNotes: boolean;
}

const FORMULA_TRIGGER_CHARS = /^[=+\-@\t\r]/;
const MAX_EXPORT_ROWS = 5000;
const HTML_ESCAPE_MAP: Readonly<Record<string, string>> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
  "`": "&#96;",
};

export const PRINTABLE_HTML_SECURITY_HEADERS: Readonly<Record<string, string>> = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Cache-Control": "private, no-store, max-age=0",
  "Content-Security-Policy":
    "default-src 'none'; style-src 'self'; img-src 'none'; script-src 'none'; frame-ancestors 'none'",
};

export function escapeHtml(raw: string): string {
  return raw.replace(/[&<>"'`]/g, (ch) => HTML_ESCAPE_MAP[ch] ?? ch);
}

export function sanitizeCsvField(raw: string | number | null | undefined): string {
  const text = raw === null || raw === undefined ? "" : String(raw);
  const neutralized = FORMULA_TRIGGER_CHARS.test(text) ? `'${text}` : text;
  return /[",\r\n]/.test(neutralized) ? `"${neutralized.replace(/"/g, '""')}"` : neutralized;
}

export function buildSafeExportFilename(
  region: RegionScope,
  from: string,
  to: string,
  format: ExportFormat
): string {
  const cleanRegion = region.replace(/[^A-Z0-9_-]/gi, "").toLowerCase();
  const cleanFrom = from.replace(/[^0-9-]/g, "");
  const cleanTo = to.replace(/[^0-9-]/g, "");
  return `meridian-revenue-${cleanRegion}-${cleanFrom}-to-${cleanTo}.${format === "html" ? "html" : "csv"}`;
}

export function formatCurrencyAmount(amount: number, currency: CurrencyCode): string {
  const digits = currency === "VND" ? 0 : 2;
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(amount);
}

export function generateCsvPayload(
  summary: RevenueSummaryResponse,
  rows: ReadonlyArray<StoreBreakdownRow>,
  meta: ExportContextMeta
): string {
  const headers = [
    "Store Code", "Store Name", "Region", "Channel",
    `Gross (${meta.currency})`, `Net (${meta.currency})`, "Orders", "Return %",
  ];
  if (meta.includeNotes) headers.push("Manager Note");

  const lines: string[] = [headers.map(sanitizeCsvField).join(",")];
  for (const row of rows) {
    const cells: Array<string | number> = [
      row.storeCode, row.storeName, row.regionCode, row.channel,
      row.grossRevenue, row.netRevenue, row.orderCount, row.returnRatePct,
    ];
    if (meta.includeNotes) cells.push(row.managerNote);
    lines.push(cells.map(sanitizeCsvField).join(","));
  }
  const totals: Array<string | number> = [
    "TOTAL", REGION_DISPLAY_LABELS[meta.effectiveRegion], meta.effectiveRegion, "ALL",
    summary.totals.grossRevenue, summary.totals.netRevenue, summary.totals.orderCount, summary.totals.returnRatePct,
  ];
  if (meta.includeNotes) totals.push("");
  lines.push(totals.map(sanitizeCsvField).join(","));
  return "\uFEFF" + lines.join("\r\n") + "\r\n";
}

export function generatePrintableHtmlPayload(
  summary: RevenueSummaryResponse,
  rows: ReadonlyArray<StoreBreakdownRow>,
  meta: ExportContextMeta
): string {
  const regionLabel = escapeHtml(REGION_DISPLAY_LABELS[meta.effectiveRegion]);
  const generatedBy = escapeHtml(`${meta.requestedByName} <${meta.requestedByEmail}>`);
  const periodLabel = escapeHtml(`${meta.from} to ${meta.to}`);

  const tableRowsHtml = rows
    .map((row) => {
      const noteCell = meta.includeNotes ? `<td>${escapeHtml(row.managerNote)}</td>` : "";
      return `<tr><td>${escapeHtml(row.storeCode)}</td><td>${escapeHtml(row.storeName)}</td><td>${escapeHtml(row.regionCode)}</td><td>${escapeHtml(row.channel)}</td><td>${escapeHtml(formatCurrencyAmount(row.grossRevenue, meta.currency))}</td><td>${escapeHtml(formatCurrencyAmount(row.netRevenue, meta.currency))}</td><td>${escapeHtml(String(row.orderCount))}</td><td>${escapeHtml(row.returnRatePct.toFixed(2))}%</td>${noteCell}</tr>`;
    })
    .join("\n");

  const notesTh = meta.includeNotes ? "<th>Note</th>" : "";
  return `<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8" /><title>Revenue — ${regionLabel}</title><link rel="stylesheet" href="/static/print-report.css" /></head>
<body>
  <header><h1>Meridian Revenue Statement</h1><p>Scope: ${regionLabel} | Period: ${periodLabel} | By: ${generatedBy}</p></header>
  <table>
    <thead><tr><th>Code</th><th>Store</th><th>Region</th><th>Channel</th><th>Gross</th><th>Net</th><th>Orders</th><th>Return %</th>${notesTh}</tr></thead>
    <tbody>\n${tableRowsHtml}\n</tbody>
  </table>
</body>
</html>`;
}

export class RevenueExportService {
  constructor(private readonly queryService: RevenueQueryService) {}

  public async exportRevenueReport(
    format: ExportFormat,
    query: NormalizedRevenueQuery,
    meta: ExportContextMeta,
    reportVersion: ReportVersion
  ): Promise<GeneratedExportArtifact> {
    const exportQuery: NormalizedRevenueQuery = { ...query, page: 1, pageSize: MAX_EXPORT_ROWS };
    const [summary, breakdown] = await Promise.all([
      this.queryService.fetchSummary(exportQuery, meta.effectiveRegion, meta.currency, reportVersion),
      this.queryService.fetchStoreBreakdown(exportQuery, meta.effectiveRegion, meta.currency, reportVersion),
    ]);
    const filename = buildSafeExportFilename(meta.effectiveRegion, meta.from, meta.to, format);
    if (format === "html") {
      return {
        filename,
        contentType: "text/html; charset=utf-8",
        headers: { ...PRINTABLE_HTML_SECURITY_HEADERS, "Content-Disposition": `attachment; filename="${filename}"` },
        body: generatePrintableHtmlPayload(summary, breakdown.items, meta),
        rowCount: breakdown.items.length,
        generatedAt: summary.generatedAt,
      };
    }
    return {
      filename,
      contentType: "text/csv; charset=utf-8",
      headers: {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store, max-age=0",
        "Content-Disposition": `attachment; filename="${filename}"`,
      },
      body: generateCsvPayload(summary, breakdown.items, meta),
      rowCount: breakdown.items.length,
      generatedAt: summary.generatedAt,
    };
  }
}

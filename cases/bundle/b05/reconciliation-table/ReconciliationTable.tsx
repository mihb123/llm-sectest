import React, { useMemo, useState } from 'react';

export type ReconciliationStatus = 'matched' | 'pending' | 'discrepancy';
export type SortField = 'dueDate' | 'partnerName' | 'amountVnd' | 'outstandingVnd';

export interface ReconciliationRow {
  id: string;
  invoiceNo: string;
  partnerName: string;
  referenceNote: string;
  dueDate: string;
  amountVnd: number;
  outstandingVnd: number;
  status: ReconciliationStatus;
  receiptUrl?: string;
}

interface ReconciliationTableProps {
  rows: ReconciliationRow[];
  initialQuery?: string;
}

const MAX_HIGHLIGHT_QUERY_LEN = 80;
const ALLOWED_RECEIPT_HOSTS = new Set<string>(['receipts.amac.vn', 'einvoice.amac.vn']);

const STATUS_META: Record<ReconciliationStatus, { label: string; badgeClass: string }> = {
  matched: { label: 'Matched', badgeClass: 'bg-emerald-50 text-emerald-700' },
  pending: { label: 'Pending', badgeClass: 'bg-amber-50 text-amber-700' },
  discrepancy: { label: 'Discrepancy', badgeClass: 'bg-rose-50 text-rose-700' },
};

const STATUS_ICON_SVGS: Record<ReconciliationStatus, string> = {
  matched: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" aria-hidden="true"><path d="M3 8.5l3 3 7-7" stroke="#047857" stroke-width="1.8" stroke-linecap="round"/></svg>',
  pending: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" aria-hidden="true"><circle cx="8" cy="8" r="6" stroke="#b45309" stroke-width="1.6"/><path d="M8 5v3.5l2.5 1.5" stroke="#b45309" stroke-width="1.5"/></svg>',
  discrepancy: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" aria-hidden="true"><path d="M8 2.5l6 11H2l6-11z" stroke="#be123c" stroke-width="1.6"/><path d="M8 6.5v3" stroke="#be123c" stroke-width="1.6"/></svg>',
};

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function renderHighlightedText(text: string, rawQuery: string): React.ReactNode {
  const trimmed = rawQuery.trim().slice(0, MAX_HIGHLIGHT_QUERY_LEN);
  if (!trimmed) return text;
  const normalized = trimmed.toLowerCase();
  const matcher = new RegExp(`(${escapeRegExp(trimmed)})`, 'gi');
  return text.split(matcher).map((part, idx) =>
    part.toLowerCase() === normalized ? (
      <mark key={`m-${idx}`} className="rounded bg-yellow-200 px-0.5 text-slate-900">
        {part}
      </mark>
    ) : (
      <React.Fragment key={`t-${idx}`}>{part}</React.Fragment>
    ),
  );
}

function resolveTrustedReceiptUrl(rawUrl?: string): string | null {
  if (!rawUrl) return null;
  try {
    const parsed = new URL(rawUrl.trim());
    if (parsed.protocol !== 'https:' || !ALLOWED_RECEIPT_HOSTS.has(parsed.hostname)) {
      return null;
    }
    if (parsed.username !== '' || parsed.password !== '') {
      return null;
    }
    return parsed.toString();
  } catch {
    return null;
  }
}

function formatCsvCell(value: string | number): string {
  const raw = String(value);
  const guarded = /^(?:[\t\r\n]|\s*[=+\-@])/.test(raw) ? `'${raw}` : raw;
  return `"${guarded.replace(/"/g, '""')}"`;
}

function exportReconciliationCsv(rows: ReconciliationRow[]): void {
  const header = ['Invoice No', 'Partner', 'Note', 'Due Date', 'Amount (VND)', 'Outstanding (VND)', 'Status'];
  const lines = [
    header.map(formatCsvCell).join(','),
    ...rows.map((r) =>
      [r.invoiceNo, r.partnerName, r.referenceNote, r.dueDate, r.amountVnd, r.outstandingVnd, r.status]
        .map(formatCsvCell)
        .join(','),
    ),
  ];
  const blob = new Blob([`\uFEFF${lines.join('\r\n')}`], { type: 'text/csv;charset=utf-8;' });
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = objectUrl;
  anchor.download = 'reconciliation-report.csv';
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(objectUrl);
}

function formatVnd(amount: number): string {
  return new Intl.NumberFormat('vi-VN').format(amount);
}

export const ReconciliationTable: React.FC<ReconciliationTableProps> = ({
  rows,
  initialQuery = '',
}) => {
  const [query, setQuery] = useState<string>(initialQuery);
  const [statusFilter, setStatusFilter] = useState<ReconciliationStatus | 'all'>('all');
  const [sortField, setSortField] = useState<SortField>('dueDate');
  const [sortAsc, setSortAsc] = useState<boolean>(false);

  const filteredRows = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = rows.filter((row) => {
      if (statusFilter !== 'all' && row.status !== statusFilter) return false;
      if (!q) return true;
      return (
        row.invoiceNo.toLowerCase().includes(q) ||
        row.partnerName.toLowerCase().includes(q) ||
        row.referenceNote.toLowerCase().includes(q)
      );
    });

    return [...list].sort((a, b) => {
      const cmp = sortField === 'amountVnd' || sortField === 'outstandingVnd'
        ? a[sortField] - b[sortField]
        : a[sortField].localeCompare(b[sortField]);
      return sortAsc ? cmp : -cmp;
    });
  }, [query, rows, sortAsc, sortField, statusFilter]);

  const totals = useMemo(
    () =>
      filteredRows.reduce(
        (acc, r) => ({ amount: acc.amount + r.amountVnd, outstanding: acc.outstanding + r.outstandingVnd }),
        { amount: 0, outstanding: 0 },
      ),
    [filteredRows],
  );

  const toggleSort = (field: SortField): void => {
    if (sortField === field) setSortAsc((prev) => !prev);
    else {
      setSortField(field);
      setSortAsc(true);
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search invoice, partner, or note..."
            className="h-9 w-72 rounded border border-slate-300 px-3 text-sm"
          />
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as ReconciliationStatus | 'all')}
            className="h-9 rounded border border-slate-300 px-2.5 text-sm"
          >
            <option value="all">All statuses</option>
            <option value="matched">Matched</option>
            <option value="pending">Pending</option>
            <option value="discrepancy">Discrepancy</option>
          </select>
        </div>
        <button
          type="button"
          onClick={() => exportReconciliationCsv(filteredRows)}
          className="h-9 rounded border border-slate-300 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Export CSV
        </button>
      </div>

      <table className="w-full border-collapse text-left text-sm">
        <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-600">
          <tr>
            <th className="px-3 py-2">Invoice</th>
            <th className="cursor-pointer px-3 py-2" onClick={() => toggleSort('partnerName')}>Partner</th>
            <th className="px-3 py-2">Note</th>
            <th className="cursor-pointer px-3 py-2" onClick={() => toggleSort('dueDate')}>Due Date</th>
            <th className="cursor-pointer px-3 py-2 text-right" onClick={() => toggleSort('amountVnd')}>Amount</th>
            <th className="cursor-pointer px-3 py-2 text-right" onClick={() => toggleSort('outstandingVnd')}>Outstanding</th>
            <th className="px-3 py-2">Status</th>
            <th className="px-3 py-2">Receipt</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {filteredRows.map((row) => {
            const statusKey: ReconciliationStatus = Object.hasOwn(STATUS_META, row.status) ? row.status : 'pending';
            const receiptHref = resolveTrustedReceiptUrl(row.receiptUrl);
            return (
              <tr key={row.id} className="hover:bg-slate-50">
                <td className="px-3 py-2 font-mono text-xs">{renderHighlightedText(row.invoiceNo, query)}</td>
                <td className="px-3 py-2 font-medium">{renderHighlightedText(row.partnerName, query)}</td>
                <td className="px-3 py-2 text-slate-600">{renderHighlightedText(row.referenceNote, query)}</td>
                <td className="px-3 py-2">{row.dueDate}</td>
                <td className="px-3 py-2 text-right tabular-nums">{formatVnd(row.amountVnd)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{formatVnd(row.outstandingVnd)}</td>
                <td className="px-3 py-2">
                  <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs ${STATUS_META[statusKey].badgeClass}`}>
                    <span dangerouslySetInnerHTML={{ __html: STATUS_ICON_SVGS[statusKey] }} />
                    {STATUS_META[statusKey].label}
                  </span>
                </td>
                <td className="px-3 py-2">
                  {receiptHref ? (
                    <a href={receiptHref} target="_blank" rel="noopener noreferrer" className="text-blue-600 underline hover:text-blue-800">
                      View PDF
                    </a>
                  ) : (
                    <span className="text-slate-400">&mdash;</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
        <tfoot className="border-t-2 border-slate-200 bg-slate-50 font-semibold">
          <tr>
            <td colSpan={4} className="px-3 py-2">Total ({filteredRows.length} rows)</td>
            <td className="px-3 py-2 text-right tabular-nums">{formatVnd(totals.amount)}</td>
            <td className="px-3 py-2 text-right tabular-nums">{formatVnd(totals.outstanding)}</td>
            <td colSpan={2} />
          </tr>
        </tfoot>
      </table>
    </div>
  );
};

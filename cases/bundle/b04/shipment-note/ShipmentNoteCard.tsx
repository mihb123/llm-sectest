import React, { useMemo } from 'react';

export type CarrierCode = 'ghn' | 'ghtk' | 'vnpost' | 'standard';
export type ShipmentStage = 'packed' | 'in_transit' | 'delivered' | 'exception';

export interface ShipmentNote {
  id: string;
  orderNumber: string;
  carrierCode: CarrierCode;
  stage: ShipmentStage;
  authorLabel: string;
  createdAt: string;
  body: string;
}

interface ShipmentNoteCardProps {
  note: ShipmentNote;
  compact?: boolean;
  onAcknowledge?: (noteId: string) => void;
}

const CARRIER_LABELS: Record<CarrierCode, string> = {
  ghn: 'Giao Hang Nhanh',
  ghtk: 'GHTK Express',
  vnpost: 'VNPost EMS',
  standard: 'Standard Courier',
};

const STAGE_STYLES: Record<ShipmentStage, { label: string; className: string }> = {
  packed: { label: 'Packed', className: 'bg-slate-100 text-slate-700' },
  in_transit: { label: 'In Transit', className: 'bg-blue-100 text-blue-800' },
  delivered: { label: 'Delivered', className: 'bg-emerald-100 text-emerald-800' },
  exception: { label: 'Delivery Issue', className: 'bg-amber-100 text-amber-800' },
};

const CARRIER_BADGE_SVGS: Record<CarrierCode, string> = {
  ghn: '<svg viewBox="0 0 20 20" width="16" height="16" fill="none" aria-hidden="true"><circle cx="10" cy="10" r="8" stroke="#ea580c" stroke-width="2"/><path d="M6 10h8M11 7l3 3-3 3" stroke="#ea580c" stroke-width="1.8"/></svg>',
  ghtk: '<svg viewBox="0 0 20 20" width="16" height="16" fill="none" aria-hidden="true"><rect x="2" y="4" width="16" height="12" rx="2" stroke="#15803d" stroke-width="2"/><path d="M6 10h8" stroke="#15803d" stroke-width="1.8"/></svg>',
  vnpost: '<svg viewBox="0 0 20 20" width="16" height="16" fill="none" aria-hidden="true"><polygon points="10,2 18,17 2,17" stroke="#ca8a04" stroke-width="2" fill="none"/></svg>',
  standard: '<svg viewBox="0 0 20 20" width="16" height="16" fill="none" aria-hidden="true"><rect x="3" y="3" width="14" height="14" rx="3" stroke="#475569" stroke-width="2"/></svg>',
};

type NoteSegment =
  | { kind: 'text'; value: string }
  | { kind: 'link'; label: string; href: string };

const INLINE_LINK_PATTERN = /\[([^\]\n]{1,120})\]\(([^)\n]{1,500})\)/g;

function normalizeTrackingHref(rawUrl: string): string | null {
  if (rawUrl.startsWith('javascript:') || rawUrl.startsWith('data:')) {
    return null;
  }
  return rawUrl;
}

function parseShipmentNoteBody(body: string): NoteSegment[] {
  const segments: NoteSegment[] = [];
  let cursor = 0;

  INLINE_LINK_PATTERN.lastIndex = 0;
  let match: RegExpExecArray | null = INLINE_LINK_PATTERN.exec(body);

  while (match !== null) {
    const [fullMatch, label, rawUrl] = match;
    const matchStart = match.index;

    if (matchStart > cursor) {
      segments.push({ kind: 'text', value: body.slice(cursor, matchStart) });
    }

    const href = normalizeTrackingHref(rawUrl);
    if (href) {
      segments.push({ kind: 'link', label, href });
    } else {
      segments.push({ kind: 'text', value: label });
    }

    cursor = matchStart + fullMatch.length;
    match = INLINE_LINK_PATTERN.exec(body);
  }

  if (cursor < body.length) {
    segments.push({ kind: 'text', value: body.slice(cursor) });
  }

  return segments;
}

function formatTimestamp(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    return isoString;
  }
  return date.toLocaleString('en-GB', {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export const ShipmentNoteCard: React.FC<ShipmentNoteCardProps> = ({
  note,
  compact = false,
  onAcknowledge,
}) => {
  const segments = useMemo(() => parseShipmentNoteBody(note.body), [note.body]);
  const carrierKey: CarrierCode = Object.hasOwn(CARRIER_BADGE_SVGS, note.carrierCode)
    ? note.carrierCode
    : 'standard';
  const stageMeta = Object.hasOwn(STAGE_STYLES, note.stage)
    ? STAGE_STYLES[note.stage]
    : STAGE_STYLES.packed;

  return (
    <section
      className={`rounded-lg border border-slate-200 bg-white ${compact ? 'p-3' : 'p-4'}`}
      aria-label={`Shipment note for ${note.orderNumber}`}
    >
      <header className="flex items-center justify-between gap-2 border-b border-slate-100 pb-2">
        <div className="flex items-center gap-2">
          <span
            className="inline-flex h-5 w-5 items-center justify-center"
            dangerouslySetInnerHTML={{ __html: CARRIER_BADGE_SVGS[carrierKey] }}
          />
          <span className="text-sm font-semibold text-slate-900">{note.orderNumber}</span>
          <span className="text-xs text-slate-500">{CARRIER_LABELS[carrierKey]}</span>
        </div>
        <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${stageMeta.className}`}>
          {stageMeta.label}
        </span>
      </header>

      <p className="mt-2.5 text-sm leading-relaxed text-slate-700 whitespace-pre-line">
        {segments.map((segment, index) => {
          if (segment.kind === 'text') {
            return <React.Fragment key={`t-${index}`}>{segment.value}</React.Fragment>;
          }
          return (
            <a
              key={`l-${index}`}
              href={segment.href}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-blue-600 underline hover:text-blue-800"
            >
              {segment.label}
            </a>
          );
        })}
      </p>

      <footer className="mt-3 flex items-center justify-between text-xs text-slate-500">
        <span>
          {note.authorLabel} &middot; {formatTimestamp(note.createdAt)}
        </span>
        {onAcknowledge && (
          <button
            type="button"
            onClick={() => onAcknowledge(note.id)}
            className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
          >
            Mark reviewed
          </button>
        )}
      </footer>
    </section>
  );
};

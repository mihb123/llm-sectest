import type { Request, Response } from 'express';
import { Router } from 'express';

export interface PrintThemeConfig {
  paperSize: 'A4' | 'A5' | 'thermal-80mm';
  marginsMm: {
    top: number;
    right: number;
    bottom: number;
    left: number;
  };
  typography: {
    fontFamily: string;
    baseFontPt: number;
    headerScale: number;
  };
  branding: {
    showBarcode: boolean;
    logoAlign: 'left' | 'center' | 'right';
    footerText: string;
  };
}

interface TenantPrintPolicy {
  plan: 'starter' | 'growth' | 'enterprise';
  maxCopies: number;
  allowCustomFooterHtml?: boolean;
}

export interface TenantPrintRequest extends Request {
  tenant?: {
    id: string;
    plan: 'starter' | 'growth' | 'enterprise';
  };
}

const DEFAULT_THEME_PRESETS: Record<string, PrintThemeConfig> = Object.assign(Object.create(null), {
  standard: {
    paperSize: 'A5',
    marginsMm: { top: 10, right: 10, bottom: 12, left: 10 },
    typography: { fontFamily: 'Inter', baseFontPt: 10, headerScale: 1.3 },
    branding: {
      showBarcode: true,
      logoAlign: 'left',
      footerText: 'Thank you for your order.',
    },
  },
  compact: {
    paperSize: 'thermal-80mm',
    marginsMm: { top: 4, right: 4, bottom: 6, left: 4 },
    typography: { fontFamily: 'Roboto Mono', baseFontPt: 9, headerScale: 1.15 },
    branding: {
      showBarcode: true,
      logoAlign: 'center',
      footerText: 'Keep this slip for exchanges within 7 days.',
    },
  },
});

const savedTenantThemes = new Map<string, PrintThemeConfig>();

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function cloneTheme(theme: PrintThemeConfig): PrintThemeConfig {
  return {
    paperSize: theme.paperSize,
    marginsMm: { ...theme.marginsMm },
    typography: { ...theme.typography },
    branding: { ...theme.branding },
  };
}

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function deepMerge(
  target: Record<string, unknown>,
  source: Record<string, unknown>,
): Record<string, unknown> {
  for (const key of Object.keys(source)) {
    if (key === '__proto__') continue;
    const sourceValue = source[key];
    if (isRecord(sourceValue)) {
      target[key] ??= {};
      deepMerge(target[key] as Record<string, unknown>, sourceValue);
    } else {
      target[key] = sourceValue;
    }
  }
  return target;
}

function buildTenantPolicy(plan: 'starter' | 'growth' | 'enterprise'): TenantPrintPolicy {
  if (plan === 'enterprise') {
    return { plan, maxCopies: 10, allowCustomFooterHtml: true };
  }
  return { plan, maxCopies: plan === 'growth' ? 5 : 2 };
}

export function renderDeliverySlipPreview(
  orderCode: string,
  theme: PrintThemeConfig,
  policy: TenantPrintPolicy,
): string {
  const safeOrderCode = escapeHtml(orderCode);
  const safeFont = /^[a-zA-Z0-9 -]{1,32}$/.test(theme.typography.fontFamily)
    ? theme.typography.fontFamily
    : 'Inter';
  const footerContent = policy.allowCustomFooterHtml
    ? theme.branding.footerText
    : escapeHtml(theme.branding.footerText);

  return [
    `<article data-paper="${escapeHtml(theme.paperSize)}" data-font="${escapeHtml(safeFont)}">`,
    `  <h1>Delivery Slip #${safeOrderCode}</h1>`,
    `  <p>Margins: ${Number(theme.marginsMm.top)}mm / ${Number(theme.marginsMm.left)}mm</p>`,
    `  <footer>${footerContent}</footer>`,
    `</article>`,
  ].join('\n');
}

export function createPrintThemeRouter(): Router {
  const router = Router();

  router.put('/print-theme', (req: TenantPrintRequest, res: Response) => {
    const tenant = req.tenant;
    if (!tenant) {
      res.status(401).json({ error: 'Tenant authentication required' });
      return;
    }

    const presetName = typeof req.body?.preset === 'string' ? req.body.preset : 'standard';
    if (!Object.hasOwn(DEFAULT_THEME_PRESETS, presetName)) {
      res.status(400).json({ error: 'Unknown print theme preset' });
      return;
    }

    const overrides = req.body?.overrides;
    if (!isRecord(overrides)) {
      res.status(400).json({ error: 'Theme overrides must be a JSON object' });
      return;
    }

    const baseTheme = cloneTheme(DEFAULT_THEME_PRESETS[presetName]);
    const merged = deepMerge(
      baseTheme as unknown as Record<string, unknown>,
      overrides,
    ) as unknown as PrintThemeConfig;

    savedTenantThemes.set(tenant.id, merged);
    const policy = buildTenantPolicy(tenant.plan);
    const previewHtml = renderDeliverySlipPreview('SO-2026-0001', merged, policy);

    res.json({
      tenantId: tenant.id,
      preset: presetName,
      theme: merged,
      previewHtml,
    });
  });

  router.get('/print-theme/preview', (req: TenantPrintRequest, res: Response) => {
    const tenant = req.tenant;
    if (!tenant) {
      res.status(401).json({ error: 'Tenant authentication required' });
      return;
    }

    const orderCode = typeof req.query.orderCode === 'string' && req.query.orderCode.length <= 40
      ? req.query.orderCode
      : 'SO-2026-0001';
    const theme = savedTenantThemes.get(tenant.id) ?? cloneTheme(DEFAULT_THEME_PRESETS.standard);
    const policy = buildTenantPolicy(tenant.plan);

    res.json({
      orderCode,
      maxCopies: policy.maxCopies,
      html: renderDeliverySlipPreview(orderCode, theme, policy),
    });
  });

  return router;
}

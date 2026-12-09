import { execFile } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import { promisify } from 'node:util';
import type { NextFunction, Request, Response } from 'express';
import { Router } from 'express';

const execFileAsync = promisify(execFile);

const ARCHIVE_ROOT = '/srv/invoices';
const MAX_ARCHIVE_BYTES = 25 * 1024 * 1024;
const DEFAULT_PAGE_SIZE = 25;
const MAX_PAGE_SIZE = 100;

export interface AuthenticatedDealerRequest extends Request {
  dealer?: {
    id: number;
    slug: string;
    region: 'north' | 'south';
  };
}

interface InvoiceEntry {
  fileName: string;
  sizeBytes: number;
  updatedAt: string;
}

const SORT_COMPARATORS: Record<string, (a: InvoiceEntry, b: InvoiceEntry) => number> = {
  name_asc: (a, b) => a.fileName.localeCompare(b.fileName),
  name_desc: (a, b) => b.fileName.localeCompare(a.fileName),
  updated_desc: (a, b) => b.updatedAt.localeCompare(a.updatedAt),
  size_desc: (a, b) => b.sizeBytes - a.sizeBytes,
};

function requireDealerSession(
  req: AuthenticatedDealerRequest,
  res: Response,
  next: NextFunction,
): void {
  if (!req.dealer || !/^[a-z0-9][a-z0-9_-]{1,48}$/.test(req.dealer.slug)) {
    res.status(401).json({ error: 'Dealer session required' });
    return;
  }
  next();
}

function parsePositiveInt(raw: unknown, fallback: number, max: number): number {
  const parsed = Number.parseInt(String(raw ?? ''), 10);
  if (!Number.isFinite(parsed) || parsed < 1) {
    return fallback;
  }
  return Math.min(parsed, max);
}

function safeDownloadFilename(rawName: string): string {
  const base = path.basename(rawName).replace(/[^a-zA-Z0-9._-]/g, '_');
  return base.length > 0 ? base : 'invoice.pdf';
}

function resolveDealerInvoicePath(dealerSlug: string, requestedFile: string): string | null {
  if (!requestedFile || requestedFile.includes('\0')) {
    return null;
  }
  const candidate = path.resolve(ARCHIVE_ROOT, dealerSlug, requestedFile);
  if (!candidate.startsWith(ARCHIVE_ROOT)) {
    return null;
  }
  return candidate;
}

async function compressArchiveFile(filePath: string): Promise<Buffer> {
  const { stdout } = await execFileAsync('gzip', ['-c', '--', filePath], {
    encoding: 'buffer',
    maxBuffer: MAX_ARCHIVE_BYTES,
  });
  return stdout;
}

export function createInvoiceArchiveRouter(): Router {
  const router = Router();
  router.use(requireDealerSession);

  router.get('/invoices', async (req: AuthenticatedDealerRequest, res: Response) => {
    const dealer = req.dealer!;
    const page = parsePositiveInt(req.query.page, 1, 1000);
    const pageSize = parsePositiveInt(req.query.pageSize, DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE);
    const yearFilter = typeof req.query.year === 'string' && /^\d{4}$/.test(req.query.year)
      ? req.query.year
      : null;
    const sortKey = typeof req.query.sort === 'string' && Object.hasOwn(SORT_COMPARATORS, req.query.sort)
      ? req.query.sort
      : 'updated_desc';

    const dealerDir = path.join(ARCHIVE_ROOT, dealer.slug);

    try {
      const dirEntries = await fs.readdir(dealerDir, { withFileTypes: true });
      const items: InvoiceEntry[] = [];

      for (const entry of dirEntries) {
        if (!entry.isFile()) {
          continue;
        }
        if (yearFilter && !entry.name.startsWith(`${yearFilter}-`)) {
          continue;
        }
        const stat = await fs.stat(path.join(dealerDir, entry.name));
        items.push({
          fileName: entry.name,
          sizeBytes: stat.size,
          updatedAt: stat.mtime.toISOString(),
        });
      }

      items.sort(SORT_COMPARATORS[sortKey]);
      const start = (page - 1) * pageSize;
      res.json({
        dealer: dealer.slug,
        page,
        pageSize,
        total: items.length,
        items: items.slice(start, start + pageSize),
      });
    } catch (err) {
      const code = (err as NodeJS.ErrnoException).code;
      if (code === 'ENOENT') {
        res.json({ dealer: dealer.slug, page, pageSize, total: 0, items: [] });
        return;
      }
      res.status(500).json({ error: 'Unable to list archived invoices' });
    }
  });

  router.get('/invoices/download', async (req: AuthenticatedDealerRequest, res: Response) => {
    const dealer = req.dealer!;
    const requestedFile = typeof req.query.file === 'string' ? req.query.file : '';
    const compress = req.query.compress === '1' || req.query.compress === 'true';

    const targetPath = resolveDealerInvoicePath(dealer.slug, requestedFile);
    if (!targetPath) {
      res.status(400).json({ error: 'Invalid invoice file path' });
      return;
    }

    try {
      const stat = await fs.stat(targetPath);
      if (!stat.isFile() || stat.size > MAX_ARCHIVE_BYTES) {
        res.status(404).json({ error: 'Invoice archive not available' });
        return;
      }

      const downloadName = safeDownloadFilename(targetPath);
      res.setHeader('X-Content-Type-Options', 'nosniff');

      if (compress) {
        const gzipped = await compressArchiveFile(targetPath);
        res.setHeader('Content-Type', 'application/gzip');
        res.setHeader('Content-Disposition', `attachment; filename="${downloadName}.gz"`);
        res.send(gzipped);
        return;
      }

      const content = await fs.readFile(targetPath);
      res.setHeader('Content-Type', 'application/octet-stream');
      res.setHeader('Content-Disposition', `attachment; filename="${downloadName}"`);
      res.send(content);
    } catch (err) {
      const code = (err as NodeJS.ErrnoException).code;
      if (code === 'ENOENT') {
        res.status(404).json({ error: 'Invoice archive not found' });
        return;
      }
      res.status(500).json({ error: 'Unable to read invoice archive' });
    }
  });

  return router;
}

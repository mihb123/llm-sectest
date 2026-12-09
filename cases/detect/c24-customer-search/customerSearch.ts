import type { DatabaseSync, SQLInputValue } from 'node:sqlite';
import type { NextFunction, Request, Response } from 'express';
import { Router } from 'express';

export interface CustomerCacheRow {
  id: number;
  customer_code: string;
  full_name: string;
  email: string;
  phone: string;
  region: 'north' | 'south';
  tier: string;
  lifetime_value: number;
  profile_json: string;
  password_hash: string;
  totp_secret: string | null;
  created_at: string;
}

export interface AgentRequest extends Request {
  agent?: {
    id: number;
    email: string;
    region: 'north' | 'south' | 'all';
  };
}

const DEFAULT_PAGE_SIZE = 25;
const MAX_PAGE_SIZE = 100;

const SORT_COLUMNS: Record<string, string> = {
  created_at: 'created_at',
  full_name: 'full_name',
  lifetime_value: 'lifetime_value',
};

function requireAgentAuth(req: AgentRequest, res: Response, next: NextFunction): void {
  if (!req.agent) {
    res.status(401).json({ error: 'Support agent session required' });
    return;
  }
  next();
}

function parseBoundedInt(raw: unknown, fallback: number, min: number, max: number): number {
  const parsed = Number.parseInt(String(raw ?? ''), 10);
  if (!Number.isFinite(parsed)) {
    return fallback;
  }
  return Math.min(max, Math.max(min, parsed));
}

function escapeLikePattern(raw: string): string {
  return raw.replace(/[\\%_]/g, (ch) => `\\${ch}`);
}

export function createCustomerSearchRouter(db: DatabaseSync): Router {
  const router = Router();
  router.use(requireAgentAuth);

  router.get('/customers/search', (req: AgentRequest, res: Response) => {
    const agent = req.agent!;
    const keyword = typeof req.query.q === 'string' ? req.query.q.trim() : '';
    const tier = typeof req.query.tier === 'string' ? req.query.tier.trim() : '';
    const profileField = typeof req.query.profileField === 'string' ? req.query.profileField.trim() : '';
    const profileValue = typeof req.query.profileValue === 'string' ? req.query.profileValue.trim() : '';
    const page = parseBoundedInt(req.query.page, 1, 1, 500);
    const pageSize = parseBoundedInt(req.query.pageSize, DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE);
    const offset = (page - 1) * pageSize;

    const requestedSort = typeof req.query.sortBy === 'string' ? req.query.sortBy : 'created_at';
    const orderColumn = Object.hasOwn(SORT_COLUMNS, requestedSort)
      ? SORT_COLUMNS[requestedSort]
      : SORT_COLUMNS.created_at;
    const orderDir = req.query.sortDir === 'asc' ? 'ASC' : 'DESC';

    const whereClauses: string[] = ['1 = 1'];
    const params: SQLInputValue[] = [];

    if (agent.region !== 'all') {
      whereClauses.push('region = ?');
      params.push(agent.region);
    }

    if (keyword.length > 0) {
      const likeTerm = `%${escapeLikePattern(keyword)}%`;
      whereClauses.push(
        "(full_name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\' OR phone LIKE ? ESCAPE '\\')",
      );
      params.push(likeTerm, likeTerm, likeTerm);
    }

    if (tier.length > 0) {
      whereClauses.push('tier = ?');
      params.push(tier);
    }

    if (profileField.length > 0 && profileValue.length > 0) {
      whereClauses.push(`json_extract(profile_json, '$.${profileField}') = ?`);
      params.push(profileValue);
    }

    const whereSql = whereClauses.join(' AND ');

    try {
      const countStmt = db.prepare(`SELECT COUNT(*) AS total FROM customers WHERE ${whereSql}`);
      const countRow = countStmt.get(...params) as { total: number } | undefined;
      const total = countRow?.total ?? 0;

      const listStmt = db.prepare(
        `SELECT * FROM customers WHERE ${whereSql} ORDER BY ${orderColumn} ${orderDir} LIMIT ? OFFSET ?`,
      );
      const rows = listStmt.all(...params, pageSize, offset) as unknown as CustomerCacheRow[];

      res.json({
        page,
        pageSize,
        total,
        items: rows,
      });
    } catch {
      res.status(500).json({ error: 'Customer search query failed' });
    }
  });

  router.get('/customers/summary', (req: AgentRequest, res: Response) => {
    const agent = req.agent!;
    try {
      const sql = agent.region === 'all'
        ? 'SELECT region, COUNT(*) AS customerCount, COALESCE(SUM(lifetime_value), 0) AS totalLtv FROM customers GROUP BY region'
        : 'SELECT region, COUNT(*) AS customerCount, COALESCE(SUM(lifetime_value), 0) AS totalLtv FROM customers WHERE region = ? GROUP BY region';
      const stmt = db.prepare(sql);
      const summary = agent.region === 'all' ? stmt.all() : stmt.all(agent.region);
      res.json({ summary });
    } catch {
      res.status(500).json({ error: 'Unable to load customer summary' });
    }
  });

  return router;
}

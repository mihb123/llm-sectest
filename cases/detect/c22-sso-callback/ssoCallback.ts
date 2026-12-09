import crypto from 'node:crypto';
import type { Request, Response } from 'express';
import { Router } from 'express';

export interface SsoRouterConfig {
  clientId: string;
  clientSecret: string;
  idpAuthorizeUrl: string;
  idpTokenUrl: string;
  callbackUrl: string;
  stateSecret: string;
  sessionStore: SessionStore;
}

export interface SessionStore {
  createSession(user: { subject: string; email: string; role: string }): Promise<string>;
}

interface StatePayload {
  nonce: string;
  returnTo: string;
  iat: number;
}

interface IdpTokenResponse {
  access_token: string;
  id_token_claims: {
    sub: string;
    email: string;
    role: string;
  };
}

const STATE_TTL_MS = 10 * 60 * 1000;
const SESSION_COOKIE_TTL_MS = 8 * 60 * 60 * 1000;
const NONCE_COOKIE_NAME = 'sso_nonce';
const SESSION_COOKIE_NAME = 'merchant_sid';

function signStatePayload(payload: StatePayload, secret: string): string {
  const encoded = Buffer.from(JSON.stringify(payload), 'utf8').toString('base64url');
  const mac = crypto.createHmac('sha256', secret).update(encoded).digest('base64url');
  return `${encoded}.${mac}`;
}

function verifyStateSignature(rawState: string, secret: string): StatePayload | null {
  const parts = rawState.split('.');
  if (parts.length !== 2) {
    return null;
  }
  const [encoded, providedMac] = parts;
  const expectedMac = crypto.createHmac('sha256', secret).update(encoded).digest('base64url');

  const providedBuf = Buffer.from(providedMac, 'utf8');
  const expectedBuf = Buffer.from(expectedMac, 'utf8');
  if (providedBuf.length !== expectedBuf.length || !crypto.timingSafeEqual(providedBuf, expectedBuf)) {
    return null;
  }

  try {
    const parsed = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8')) as Partial<StatePayload>;
    if (
      typeof parsed.nonce !== 'string' ||
      typeof parsed.returnTo !== 'string' ||
      typeof parsed.iat !== 'number'
    ) {
      return null;
    }
    if (Date.now() - parsed.iat > STATE_TTL_MS || parsed.iat > Date.now() + 30_000) {
      return null;
    }
    return { nonce: parsed.nonce, returnTo: parsed.returnTo, iat: parsed.iat };
  } catch {
    return null;
  }
}

function resolvePostLoginRedirect(candidate: unknown): string {
  if (typeof candidate === 'string' && candidate.startsWith('/')) {
    return candidate;
  }
  return '/dashboard';
}

async function exchangeAuthCode(
  config: SsoRouterConfig,
  code: string,
): Promise<IdpTokenResponse> {
  const body = new URLSearchParams({
    grant_type: 'authorization_code',
    client_id: config.clientId,
    client_secret: config.clientSecret,
    redirect_uri: config.callbackUrl,
    code,
  });

  const response = await fetch(config.idpTokenUrl, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: body.toString(),
  });

  if (!response.ok) {
    throw new Error(`IdP token exchange failed with status ${response.status}`);
  }
  return (await response.json()) as IdpTokenResponse;
}

export function createSsoCallbackRouter(config: SsoRouterConfig): Router {
  const router = Router();

  router.get('/auth/sso/start', (req: Request, res: Response) => {
    const nonce = crypto.randomBytes(16).toString('hex');
    const returnTo = resolvePostLoginRedirect(req.query.returnTo);
    const state = signStatePayload({ nonce, returnTo, iat: Date.now() }, config.stateSecret);

    res.cookie(NONCE_COOKIE_NAME, nonce, {
      httpOnly: true,
      secure: true,
      sameSite: 'lax',
      maxAge: STATE_TTL_MS,
      path: '/auth/sso',
    });

    const authorizeUrl = new URL(config.idpAuthorizeUrl);
    authorizeUrl.searchParams.set('response_type', 'code');
    authorizeUrl.searchParams.set('client_id', config.clientId);
    authorizeUrl.searchParams.set('redirect_uri', config.callbackUrl);
    authorizeUrl.searchParams.set('scope', 'openid email profile');
    authorizeUrl.searchParams.set('state', state);

    res.redirect(302, authorizeUrl.toString());
  });

  router.get('/auth/sso/callback', async (req: Request, res: Response) => {
    const code = typeof req.query.code === 'string' ? req.query.code.trim() : '';
    const rawState = typeof req.query.state === 'string' ? req.query.state.trim() : '';

    if (!code || !rawState) {
      res.status(400).json({ error: 'Missing authorization code or state' });
      return;
    }

    const verifiedState = verifyStateSignature(rawState, config.stateSecret);
    if (!verifiedState) {
      res.status(400).json({ error: 'Invalid or expired SSO state' });
      return;
    }

    try {
      const tokenData = await exchangeAuthCode(config, code);
      const claims = tokenData.id_token_claims;
      const sessionId = await config.sessionStore.createSession({
        subject: claims.sub,
        email: claims.email,
        role: claims.role,
      });

      res.clearCookie(NONCE_COOKIE_NAME, { path: '/auth/sso' });
      res.cookie(SESSION_COOKIE_NAME, sessionId, {
        httpOnly: true,
        secure: true,
        sameSite: 'lax',
        maxAge: SESSION_COOKIE_TTL_MS,
        path: '/',
      });

      const nextPath = resolvePostLoginRedirect(req.query.returnTo ?? verifiedState.returnTo);
      res.redirect(302, nextPath);
    } catch {
      res.status(502).json({ error: 'Unable to complete SSO login' });
    }
  });

  return router;
}

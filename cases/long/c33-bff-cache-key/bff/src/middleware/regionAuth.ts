import crypto from "crypto";
import {
  AuthenticatedSession,
  RegionScope,
  UserRole,
  VALID_REGION_SCOPES,
} from "../../../shared/types/revenue";

export type HeaderValue = string | string[] | undefined;

export interface BffRequest {
  method: string;
  path: string;
  originalUrl: string;
  query: Record<string, unknown>;
  headers: Record<string, HeaderValue>;
  body?: unknown;
  requestId: string;
  auth?: AuthenticatedSession;
}

export interface BffResponse {
  status(code: number): BffResponse;
  setHeader(name: string, value: string): BffResponse;
  json(payload: unknown): void;
  send(payload: string | Buffer): void;
}

export type NextFunction = (err?: unknown) => void;
export type BffMiddleware = (
  req: BffRequest,
  res: BffResponse,
  next: NextFunction
) => void | Promise<void>;

export interface RegionAuthConfig {
  jwtSigningSecret: string;
  expectedIssuer: string;
  expectedAudience: string;
  clockSkewSeconds?: number;
}

interface ParsedJwtClaims {
  sub?: unknown;
  email?: unknown;
  name?: unknown;
  role?: unknown;
  lockedRegion?: unknown;
  sid?: unknown;
  iss?: unknown;
  aud?: unknown;
  iat?: unknown;
  nbf?: unknown;
  exp?: unknown;
}

const VALID_ROLES: ReadonlySet<UserRole> = new Set([
  "admin",
  "national_analyst",
  "regional_manager",
  "store_auditor",
]);

const STRIPPED_INTERNAL_HEADERS: ReadonlySet<string> = new Set([
  "x-locked-region",
  "x-auth-role",
  "x-auth-user-id",
  "x-auth-session-id",
  "x-effective-region",
]);

const MIN_SECRET_LENGTH = 32;

function decodeBase64Url(segment: string): Buffer | null {
  if (!/^[A-Za-z0-9_-]+$/.test(segment)) return null;
  const padded = segment + "=".repeat((4 - (segment.length % 4)) % 4);
  try {
    return Buffer.from(padded.replace(/-/g, "+").replace(/_/g, "/"), "base64");
  } catch {
    return null;
  }
}

function parseJsonObject<T>(raw: Buffer): T | null {
  try {
    const parsed: unknown = JSON.parse(raw.toString("utf8"));
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as T)
      : null;
  } catch {
    return null;
  }
}

export function getSingleHeader(
  headers: Record<string, HeaderValue>,
  targetName: string
): string | undefined {
  const lower = targetName.toLowerCase();
  for (const [key, value] of Object.entries(headers)) {
    if (key.toLowerCase() !== lower) continue;
    if (typeof value === "string") return value.trim();
    if (Array.isArray(value) && typeof value[0] === "string") return value[0].trim();
  }
  return undefined;
}

export function stripInternalTrustHeaders(headers: Record<string, HeaderValue>): void {
  for (const key of Object.keys(headers)) {
    if (STRIPPED_INTERNAL_HEADERS.has(key.toLowerCase())) {
      delete headers[key];
    }
  }
}

function verifyHmacSignature(
  signingInput: string,
  encodedSig: string,
  secret: string
): boolean {
  const provided = decodeBase64Url(encodedSig);
  if (!provided) return false;
  const expected = crypto.createHmac("sha256", secret).update(signingInput, "utf8").digest();
  return provided.length === expected.length && crypto.timingSafeEqual(provided, expected);
}

export function verifySessionToken(
  token: string,
  config: RegionAuthConfig,
  nowEpochSeconds = Math.floor(Date.now() / 1000)
): AuthenticatedSession | null {
  if (config.jwtSigningSecret.length < MIN_SECRET_LENGTH) {
    throw new Error("BFF_JWT_SECRET must be at least 32 characters");
  }
  const parts = token.split(".");
  if (parts.length !== 3) return null;

  const [headerPart, payloadPart, sigPart] = parts;
  const headerBuf = decodeBase64Url(headerPart);
  const payloadBuf = decodeBase64Url(payloadPart);
  if (!headerBuf || !payloadBuf) return null;

  const header = parseJsonObject<{ alg?: unknown }>(headerBuf);
  if (!header || header.alg !== "HS256") return null;
  if (!verifyHmacSignature(`${headerPart}.${payloadPart}`, sigPart, config.jwtSigningSecret)) {
    return null;
  }

  const claims = parseJsonObject<ParsedJwtClaims>(payloadBuf);
  if (!claims) return null;

  const skew = config.clockSkewSeconds ?? 15;
  const roleOk = typeof claims.role === "string" && VALID_ROLES.has(claims.role as UserRole);
  const regionOk =
    typeof claims.lockedRegion === "string" &&
    VALID_REGION_SCOPES.has(claims.lockedRegion as RegionScope);

  if (
    typeof claims.sub !== "string" ||
    claims.sub.length < 3 ||
    typeof claims.email !== "string" ||
    typeof claims.name !== "string" ||
    typeof claims.sid !== "string" ||
    !roleOk ||
    !regionOk ||
    claims.iss !== config.expectedIssuer ||
    claims.aud !== config.expectedAudience ||
    typeof claims.exp !== "number" ||
    typeof claims.iat !== "number" ||
    nowEpochSeconds > claims.exp + skew
  ) {
    return null;
  }

  if (typeof claims.nbf === "number" && nowEpochSeconds + skew < claims.nbf) {
    return null;
  }

  const role = claims.role as UserRole;
  const lockedRegion = claims.lockedRegion as RegionScope;
  if ((role === "regional_manager" || role === "store_auditor") && lockedRegion === "ALL") {
    return null;
  }

  return {
    userId: claims.sub,
    email: claims.email,
    displayName: claims.name,
    role,
    lockedRegion,
    sessionId: claims.sid,
    issuedAt: claims.iat,
    expiresAt: claims.exp,
  };
}

export function resolveEffectiveRegion(
  lockedRegionHeader: HeaderValue,
  requestedRegion: RegionScope
): RegionScope {
  const raw = Array.isArray(lockedRegionHeader) ? lockedRegionHeader[0] : lockedRegionHeader;
  const normalized = typeof raw === "string" ? raw.trim().toUpperCase() : "";
  if (normalized === "NORTH" || normalized === "CENTRAL" || normalized === "SOUTH") {
    return normalized;
  }
  if (normalized === "ALL") {
    return requestedRegion;
  }
  throw new Error("Missing authoritative x-locked-region scope header");
}

function sendAuthError(res: BffResponse, status: number, code: string, message: string, requestId: string): void {
  res.status(status).json({ error: { code, message, requestId } });
}

export function createRegionAuthMiddleware(config: RegionAuthConfig): BffMiddleware {
  if (!config.jwtSigningSecret || config.jwtSigningSecret.length < MIN_SECRET_LENGTH) {
    throw new Error("Region auth middleware requires a strong jwtSigningSecret");
  }

  return (req: BffRequest, res: BffResponse, next: NextFunction): void => {
    stripInternalTrustHeaders(req.headers);

    const authHeader = getSingleHeader(req.headers, "authorization");
    if (!authHeader || !authHeader.startsWith("Bearer ")) {
      sendAuthError(res, 401, "AUTH_REQUIRED", "Valid bearer session token is required.", req.requestId);
      return;
    }

    const session = verifySessionToken(authHeader.slice("Bearer ".length).trim(), config);
    if (!session) {
      sendAuthError(res, 401, "SESSION_INVALID", "Session token is invalid or expired.", req.requestId);
      return;
    }

    req.auth = session;
    req.headers["x-locked-region"] = session.lockedRegion;
    req.headers["x-auth-role"] = session.role;
    req.headers["x-auth-user-id"] = session.userId;
    req.headers["x-auth-session-id"] = session.sessionId;
    next();
  };
}

export function requireReportRoles(allowedRoles: ReadonlyArray<UserRole>): BffMiddleware {
  const roleSet = new Set<UserRole>(allowedRoles);
  return (req: BffRequest, res: BffResponse, next: NextFunction): void => {
    if (!req.auth) {
      sendAuthError(res, 401, "AUTH_REQUIRED", "Authentication context is missing.", req.requestId);
      return;
    }
    if (!roleSet.has(req.auth.role)) {
      sendAuthError(res, 403, "FORBIDDEN_ROLE", "Your account role does not permit this report action.", req.requestId);
      return;
    }
    next();
  };
}

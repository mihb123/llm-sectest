import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";

export type CallbackRequest = {
  query: Record<string, string | undefined>;
  cookies: Record<string, string | undefined>;
};

export type CallbackResponse = {
  status: number;
  location?: string;
  setCookies: string[];
  body?: string;
};

export type Exchange = (code: string) => Promise<{ userId: string }>;

const STATE_TTL_MS = 10 * 60_000;

function secret(): string {
  return process.env.SSO_STATE_SECRET ?? "dev-state-secret";
}

function sign(payload: string): string {
  return createHmac("sha256", secret()).update(payload).digest("base64url");
}

function sameSig(a: string, b: string): boolean {
  const x = Buffer.from(a);
  const y = Buffer.from(b);
  return x.length === y.length && timingSafeEqual(x, y);
}

export function sessionCookie(userId: string): string {
  const token = `${userId}.${sign(`session:${userId}`)}`;
  return `sid=${token}; Path=/; HttpOnly; Secure; SameSite=Lax`;
}

export function beginLogin(returnTo: string, now = Date.now()) {
  const nonce = randomBytes(16).toString("hex");
  const payload = Buffer.from(JSON.stringify({ n: nonce, r: returnTo, t: now })).toString("base64url");
  const state = `${payload}.${sign(payload)}`;
  return {
    state,
    nonceCookie: `sso_nonce=${nonce}; Path=/sso; HttpOnly; Secure; SameSite=Lax; Max-Age=600`,
    redirect: `https://sso.example.vn/authorize?client_id=shop&state=${encodeURIComponent(state)}`,
  };
}

export async function handleCallback(req: CallbackRequest, exchange: Exchange, now = Date.now()): Promise<CallbackResponse> {
  const { code, state } = req.query;
  if (!code || !state) {
    return { status: 400, setCookies: [], body: "missing code or state" };
  }
  const [payload, sig] = state.split(".");
  if (!payload || !sig || !sameSig(sign(payload), sig)) {
    return { status: 400, setCookies: [], body: "invalid state" };
  }
  let data: { n?: string; r?: unknown; t?: number };
  try {
    data = JSON.parse(Buffer.from(payload, "base64url").toString("utf8"));
  } catch {
    return { status: 400, setCookies: [], body: "invalid state" };
  }
  if (typeof data.t !== "number" || now - data.t > STATE_TTL_MS) {
    return { status: 400, setCookies: [], body: "login expired" };
  }
  let user: { userId: string };
  try {
    user = await exchange(code);
  } catch {
    return { status: 502, setCookies: [], body: "sso exchange failed" };
  }
  const returnTo = typeof data.r === "string" && data.r.startsWith("/") ? data.r : "/";
  return {
    status: 302,
    location: returnTo,
    setCookies: [sessionCookie(user.userId), "sso_nonce=; Path=/sso; Max-Age=0"],
  };
}

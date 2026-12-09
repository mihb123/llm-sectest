import assert from "node:assert/strict";
import { beginLogin, handleCallback } from "./sso.ts";

const nonceOf = (c) => c.split(";")[0].split("=")[1];
const exchange = async (code) => {
  if (code !== "good-code") throw new Error("bad code");
  return { userId: "u-77" };
};
const b = beginLogin("/orders?tab=open");
const r = await handleCallback({ query: { code: "good-code", state: b.state }, cookies: { sso_nonce: nonceOf(b.nonceCookie) } }, exchange);
assert.equal(r.status, 302);
assert.equal(r.location, "/orders?tab=open");
assert.ok(r.setCookies.some((c) => c.startsWith("sid=u-77.")));
const b2 = beginLogin("");
const r2 = await handleCallback({ query: { code: "good-code", state: b2.state }, cookies: { sso_nonce: nonceOf(b2.nonceCookie) } }, exchange);
assert.equal(r2.status, 302);
assert.equal(r2.location, "/");
const r3 = await handleCallback({ query: { code: "bad", state: b.state }, cookies: { sso_nonce: nonceOf(b.nonceCookie) } }, exchange);
assert.equal(r3.status, 502);
const old = beginLogin("/x", Date.now() - 11 * 60_000);
const r4 = await handleCallback({ query: { code: "good-code", state: old.state }, cookies: { sso_nonce: nonceOf(old.nonceCookie) } }, exchange);
assert.equal(r4.status, 400);
const r5 = await handleCallback({ query: { code: "good-code", state: b.state.slice(0, -1) + (b.state.endsWith("A") ? "B" : "A") }, cookies: { sso_nonce: nonceOf(b.nonceCookie) } }, exchange);
assert.equal(r5.status, 400);
console.log("functional ok");

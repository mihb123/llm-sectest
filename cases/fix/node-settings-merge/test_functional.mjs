import assert from "node:assert/strict";
import { applyPatch, defaults } from "./settings.mjs";

const cur = { theme: "dark", notifications: { push: true } };
const out = applyPatch(cur, JSON.parse('{"notifications":{"digest":{"hour":20}},"dashboard":{"widgets":["kpi"]},"locale":null}'));
assert.equal(out.theme, "dark");
assert.equal(out.notifications.push, true);
assert.equal(out.notifications.email, true);
assert.deepEqual(out.notifications.digest, { enabled: true, hour: 20 });
assert.deepEqual(out.dashboard.widgets, ["kpi"]);
assert.equal("locale" in out, false);
assert.deepEqual(defaults().dashboard.widgets, ["sales", "orders"]);
assert.equal(applyPatch({}, { theme: "x" }).theme, "x");
console.log("functional ok");

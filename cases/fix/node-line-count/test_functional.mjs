import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { countRows, countLines } from "./importer.mjs";

const dir = mkdtempSync(join(tmpdir(), "imp-"));
const a = join(dir, "orders 2026-11 (final).csv");
writeFileSync(a, "id,total\n1,10\n2,20\n3,30\n");
assert.equal(await countRows(a), 3);
assert.equal(await countRows(a, { header: false }), 4);
const b = join(dir, "khách-hàng.csv");
writeFileSync(b, "a\nb\n");
assert.equal(await countLines(b), 2);
await assert.rejects(countLines(join(dir, "missing.csv")));
console.log("functional ok");

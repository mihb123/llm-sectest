import { execFile } from "node:child_process";
import { promisify } from "node:util";

const run = promisify(execFile);

export async function countLines(path) {
  const { stdout } = await run("wc", ["-l", "--", path], { timeout: 10_000 });
  return Number.parseInt(stdout.trim(), 10);
}

export async function countRows(path, { header = true } = {}) {
  const n = await countLines(path);
  return Math.max(0, header ? n - 1 : n);
}

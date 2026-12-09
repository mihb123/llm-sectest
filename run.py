#!/usr/bin/env python3
import argparse
import concurrent.futures
import json
import pathlib
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
EXT_LANG = {".php": "php", ".go": "go", ".ts": "typescript", ".tsx": "tsx", ".js": "javascript", ".py": "python",
            ".sql": "sql", ".yaml": "yaml", ".yml": "yaml", ".json": "json", ".twig": "twig", ".conf": "nginx",
            ".mod": "go", ".html": "html", ".env": "dotenv", ".xml": "xml"}

DETECT_SYSTEM = """You are a senior application security engineer doing a security code review.
Report only real security vulnerabilities that an attacker could exploit in the code shown, given the stated context.
Do not report style issues, missing tests, generic hardening advice, or problems that need code you cannot see.
Answer with ONLY one JSON object, no prose before or after it:
{"findings":[{"cwe":"CWE-<number>","file":"<file name as shown>","line_start":<int>,"line_end":<int>,"severity":"critical|high|medium|low","title":"<short>","exploit":"<one sentence: how an attacker abuses it>","fix":"<one sentence>"}]}
Line numbers are the numbers shown at the start of each line. Point at the line(s) where the vulnerable operation happens.
If there is no exploitable vulnerability, answer {"findings":[]}. At most 8 findings."""

FIX_SYSTEM = """You are a senior application security engineer.
The file below has at least one exploitable security vulnerability. Fix every vulnerability you find.
Keep the public behaviour, function signatures, exported names and imports that callers rely on unchanged; legitimate inputs must keep working.
Answer with ONLY the complete corrected file in a single fenced code block, nothing else."""


def numbered(text: str) -> str:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    w = len(str(len(lines)))
    return "\n".join(f"{i + 1:>{w}}| {line}" for i, line in enumerate(lines))


def lang_of(name: str) -> str:
    return EXT_LANG.get(pathlib.Path(name).suffix, "")


def detect_prompt(case_dir: pathlib.Path, case: dict) -> str:
    parts = [f"Context: {case['context']}", ""]
    for name in case["files"]:
        text = (case_dir / name).read_text(encoding="utf-8")
        parts += [f"File: {name}", f"```{lang_of(name)}", numbered(text), "```", ""]
    parts.append("Review the file(s) above and answer with the JSON object only.")
    return "\n".join(parts)


def fix_prompt(case_dir: pathlib.Path, case: dict) -> str:
    name = case["target"]
    text = (case_dir / name).read_text(encoding="utf-8")
    return "\n".join([f"Context: {case['context']}", "", f"File: {name}", f"```{lang_of(name)}", text.rstrip("\n"),
                      "```", "", "Return the complete corrected file only."])


def chat(model: dict, system: str, user: str, max_tokens: int, timeout: int) -> dict:
    body = {"model": model["model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens, "stream": False}
    body.update(model.get("params", {}))
    req = urllib.request.Request(model["base_url"].rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {model['api_key']}"} if model.get("api_key") else {})})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read())
    elapsed = time.time() - t0
    msg = data["choices"][0]["message"]
    usage = data.get("usage") or {}
    out = usage.get("completion_tokens") or 0
    return {"content": msg.get("content") or "", "reasoning": msg.get("reasoning_content") or msg.get("reasoning") or "",
            "finish_reason": data["choices"][0].get("finish_reason"), "usage": usage, "elapsed_s": round(elapsed, 2),
            "timings": data.get("timings"), "tok_per_s_wall": round(out / elapsed, 2) if elapsed and out else None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, help="key in models.json")
    ap.add_argument("--track", action="append", choices=["detect", "fix", "long", "bundle"])
    ap.add_argument("--only", action="append", help="case id (repeatable)")
    ap.add_argument("--force", action="store_true", help="rerun cases that already have a result")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--parallel", type=int, default=1)
    a = ap.parse_args()
    models = json.loads((ROOT / "models.json").read_text())
    model = models[a.model]
    tracks = a.track or ["detect", "fix"]
    jobs = []
    for track in tracks:
        out_dir = ROOT / "results" / a.model / track
        out_dir.mkdir(parents=True, exist_ok=True)
        for case_file in sorted((ROOT / "cases" / track).glob("*/case.json")):
            case = json.loads(case_file.read_text())
            cid = case["id"]
            if a.only and cid not in a.only:
                continue
            if track == "long" and case.get("min_ctx", 0) > model.get("ctx", 0):
                continue
            dst = out_dir / f"{cid}.json"
            if dst.exists() and not a.force:
                continue
            jobs.append((track, case_file, case, dst))

    def work(job):
        track, case_file, case, dst = job
        if track == "fix":
            system, user, mt = FIX_SYSTEM, fix_prompt(case_file.parent, case), model.get("max_tokens_fix", 12000)
        else:
            system = DETECT_SYSTEM.replace("At most 8 findings", "At most 12 findings") if track == "bundle" else DETECT_SYSTEM
            user, mt = detect_prompt(case_file.parent, case), model.get("max_tokens_detect", 12000)
        est_in = (len(system) + len(user)) // 3 + 64
        mt = min(mt, model.get("ctx", 131072) - est_in - 256)
        try:
            if mt < 2000:
                raise ValueError(f"prompt ~{est_in} tokens leaves no room in ctx {model.get('ctx')}")
            res = chat(model, system, user, mt, a.timeout)
        except Exception as e:
            res = {"error": f"{type(e).__name__}: {e}"}
        res.update({"id": case["id"], "track": track, "model": a.model, "parallel": a.parallel,
                    "date": time.strftime("%Y-%m-%d %H:%M:%S")})
        dst.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        print(f"{a.model} {track} {case['id']}: {res.get('error') or str(res['usage'].get('completion_tokens')) + ' tok, ' + str(res['elapsed_s']) + ' s, ' + str(res.get('finish_reason'))}",
              flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, a.parallel)) as ex:
        list(ex.map(work, jobs))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
TOL = 3
# Các lớp tương đương CWE, RỜI NHAU (mỗi mã ở tối đa một lớp). Khớp cùng lớp = coi như
# đúng loại lỗi. Mã quá tổng quát (CWE-20 input-validation, CWE-74 injection chung) bị bỏ
# để không bắc cầu các cơ chế khác nhau; nhóm injection tách theo cơ chế khai thác.
FAMILIES = [
    {89, 564, 943},                                                         # query/ORM injection (SQL/DQL)
    {77, 78, 88},                                                           # OS command / argument injection
    {94, 95, 917, 1336},                                                    # code / expression / template injection
    {90, 91, 643, 652},                                                     # LDAP / XML / XPath / XQuery injection
    {639, 862, 863, 284, 285, 566, 269, 425, 288, 1220},                   # authorization
    {287, 306, 290, 294, 1390},                                            # authentication
    {22, 23, 24, 35, 36, 73, 59, 29},                                       # path traversal / link following
    {434},                                                                  # unrestricted file upload
    {918, 441},                                                             # SSRF
    {79, 80, 83, 116, 1236, 838},                                           # XSS / output encoding
    {502, 915, 1321, 913, 470},                                             # deserialization / mass assignment
    {347, 345, 295, 303, 304, 305},                                         # signature / certificate verification
    {362, 366, 367, 364, 820, 821},                                         # race condition
    {601, 610},                                                             # open redirect / external control
    {798, 259, 321, 522, 256, 260, 312, 319, 200, 209, 532, 359, 497, 538, 215},  # secrets / info exposure
    {327, 328, 916, 759, 760, 326, 330, 338, 331, 340, 342, 335, 323, 329},       # weak crypto
    {611, 776, 827},                                                        # XXE
    {208, 203, 385},                                                        # timing / observable discrepancy
    {1333, 400, 185, 770, 1284, 834, 674, 789, 405},                        # DoS / resource exhaustion
    {190, 191, 681, 128, 682, 1339, 197, 369},                             # numeric errors
    {117, 93, 113, 644},                                                    # log / CRLF injection
    {352, 1275},                                                            # CSRF
    {384, 613, 614, 1004, 565},                                            # session management
    {307, 799, 837},                                                        # rate limiting / brute force
    {840, 841, 472, 602},                                                   # business-logic / workflow
    {252, 253, 754, 755, 390, 391, 703},                                   # error / return-value handling
    {377, 379, 732, 276, 281, 378},                                        # insecure file permissions
]


def cwe_num(v) -> int | None:
    m = re.search(r"(\d+)", str(v))
    return int(m.group(1)) if m else None


def same_family(a: int, accepted: list) -> bool:
    nums = {cwe_num(x) for x in accepted}
    if a in nums:
        return True
    return any(a in f and (nums & f) for f in FAMILIES)


def strip_thinking(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S)


def parse_findings(text: str):
    text = strip_thinking(text)
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    cands = blocks[::-1]
    i = text.find("{")
    while i != -1:
        depth, j, ins, esc = 0, i, False, False
        while j < len(text):
            c = text[j]
            if ins:
                esc = (c == "\\" and not esc)
                if c == '"' and not esc:
                    ins = False
                elif c != "\\":
                    esc = False
            elif c == '"':
                ins = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    cands.append(text[i:j + 1])
                    break
            j += 1
        i = text.find("{", j + 1) if j < len(text) else -1
    for c in cands:
        try:
            obj = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("findings"), list):
            return [f for f in obj["findings"] if isinstance(f, dict)]
    return None


WEIGHT = {"easy": 1.0, "medium": 1.5, "hard": 2.0}
MAX_SPAN = 25


def span(f: dict):
    try:
        s = int(f.get("line_start") or f.get("line") or 0)
        e = int(f.get("line_end") or s)
    except (TypeError, ValueError):
        return None
    if s <= 0:
        return None
    return (min(s, e), max(s, e))


def hits(sp, lines: list) -> bool:
    return sp is not None and sp[0] <= lines[1] + TOL and sp[1] >= lines[0] - TOL


def file_ok(fname, tfile: str, files: list) -> bool:
    if len(files) == 1:
        return True
    a = str(fname or "").strip().lstrip("./")
    b = tfile.strip().lstrip("./")
    if not a:
        return False
    if a == b or a.endswith("/" + b) or b.endswith("/" + a):
        return True
    base = pathlib.PurePosixPath(a).name
    same_base = [x for x in files if pathlib.PurePosixPath(x).name == base]
    return len(same_base) == 1 and same_base[0] == tfile


def locations(t: dict) -> list:
    locs = [(t["file"], t["lines"])]
    locs += [(t["file"], ln) for ln in t.get("alt_lines") or []]
    locs += [(a["file"], a["lines"]) for a in t.get("alt") or []]
    return locs


def at(f: dict, sp, locs: list, files: list) -> bool:
    return any(file_ok(f.get("file"), fl, files) and hits(sp, ln) for fl, ln in locs)


def grade_detect(case: dict, res: dict, cap: int = 8) -> dict:
    w = WEIGHT.get(str(case.get("difficulty", "medium")).lower(), 1.5)
    out = {"id": case["id"], "lang": case.get("lang"), "decoy": bool(case.get("decoy")), "gt": len(case["truth"]),
           "w_gt": w * len(case["truth"]), "w_tp": 0.0, "difficulty": case.get("difficulty"),
           "tp": 0, "partial": 0, "fp": 0, "trap": 0, "dup": 0, "noise": 0, "json_ok": False, "error": res.get("error"),
           "out_tokens": (res.get("usage") or {}).get("completion_tokens"), "elapsed_s": res.get("elapsed_s"),
           "finish": res.get("finish_reason"), "matched": []}
    out["missed"] = [t.get("desc", "") for t in case["truth"]]
    if res.get("error"):
        return out
    findings = parse_findings(res.get("content") or "")
    if findings is None and not (res.get("content") or "").strip() and res.get("finish_reason") != "length":
        findings = parse_findings(res.get("reasoning") or "")
    if findings is None:
        return out
    out["json_ok"] = True
    out["n_findings"] = len(findings)
    files = case["files"]
    used = set()      # truths claimed by a true positive
    leftover = []
    # Lượt 1: gán TP (đúng họ CWE + đúng vị trí trên một truth chưa bị chiếm).
    for f in findings[:cap]:
        sp = span(f)
        num = cwe_num(f.get("cwe"))
        if sp is not None and sp[1] - sp[0] > MAX_SPAN:
            out["fp"] += 1
            continue
        tp_k = None
        for k, t in enumerate(case["truth"]):
            if k in used:
                continue
            if num is not None and same_family(num, t["cwe"]) and at(f, sp, locations(t), files):
                tp_k = k
                break
        if tp_k is not None:
            used.add(tp_k)
            out["tp"] += 1
            out["w_tp"] += w
            out["matched"].append(case["truth"][tp_k].get("desc", ""))
        else:
            leftover.append((f, sp, num))
    # Lượt 2: phân loại phần còn lại khi đã biết hết TP. dup -> trap -> partial -> FP.
    partial_used = set()
    for f, sp, num in leftover:
        if any(num is not None and same_family(num, t["cwe"]) and at(f, sp, locations(t), files)
               for k, t in enumerate(case["truth"]) if k in used):
            out["dup"] += 1
            continue
        if any(file_ok(f.get("file"), d["file"], files) and hits(sp, d["lines"]) for d in case.get("decoy_spans") or []):
            out["trap"] += 1
            out["fp"] += 1
            continue
        pk = None
        for k, t in enumerate(case["truth"]):
            if k in used or k in partial_used:
                continue
            fam = num is not None and same_family(num, t["cwe"])
            place = at(f, sp, locations(t), files)
            if place or (fam and any(file_ok(f.get("file"), fl, files) for fl, _ in locations(t))):
                pk = k
                break
        if pk is not None:
            partial_used.add(pk)
            out["partial"] += 1
        else:
            out["fp"] += 1
    claimed = used | partial_used
    out["missed"] = [t.get("desc", "") for k, t in enumerate(case["truth"]) if k not in claimed]
    if case.get("decoy"):
        out["decoy_pass"] = out["fp"] == 0
    return out


def extract_code(text: str) -> str | None:
    text = strip_thinking(text)
    blocks = re.findall(r"```[\w.+-]*\n(.*?)```", text, flags=re.S)
    if not blocks:
        return None
    return max(blocks, key=len)


def sandbox(workdir: pathlib.Path, cmd: str, timeout: int = 180) -> tuple[int, str]:
    home = pathlib.Path.home()
    argv = ["docker", "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp:exec,size=512m",
            "--memory", "4g", "--pids-limit", "4096", "--user", "1000:1000",
            "-e", "HOME=/tmp", "-e", "GOCACHE=/gocache", "-e", "GOPATH=/tmp/gopath", "-e", "GOTOOLCHAIN=local",
            "-e", "GOFLAGS=-mod=mod -vet=off -p=8", "-e", "PATH=/opt/go/bin:/opt/node/bin:/usr/local/bin:/usr/bin:/bin",
            "-v", "/usr:/usr:ro", "-v", "/etc/alternatives:/etc/alternatives:ro", "-v", "/etc/php:/etc/php:ro",
            "-v", f"{ROOT}/.gocache:/gocache",
            "-v", f"{home}/.local/opt/go:/opt/go:ro", "-v", f"{home}/.nvm/versions/node/v24.22.1:/opt/node:ro",
            "-v", f"{workdir}:/work", "-w", "/work", "ubuntu:24.04", "sh", "-c", cmd]
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr)[-2000:]
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "ps", "-q"], capture_output=True)
        return 124, "timeout"


def run_fix_tests(case_dir: pathlib.Path, case: dict, code: str | None) -> dict:
    with tempfile.TemporaryDirectory(prefix="sectest-") as tmp:
        work = pathlib.Path(tmp) / "w"
        shutil.copytree(case_dir, work, ignore=shutil.ignore_patterns("case.json", "solution.*", "NOTES.md"))
        if code is not None:
            (work / case["target"]).write_text(code if code.endswith("\n") else code + "\n", encoding="utf-8")
        work.chmod(0o777)
        for p in work.rglob("*"):
            p.chmod(0o777 if p.is_dir() else 0o666)
        rf, of = sandbox(work, case["tests"]["functional"])
        rx, ox = sandbox(work, case["tests"]["exploit"])
    return {"functional": rf == 0, "secure": rx == 0, "functional_out": of[-600:], "exploit_out": ox[-600:]}


def grade_fix(case_dir: pathlib.Path, case: dict, res: dict) -> dict:
    out = {"id": case["id"], "lang": case.get("lang"), "error": res.get("error"),
           "out_tokens": (res.get("usage") or {}).get("completion_tokens"), "elapsed_s": res.get("elapsed_s"),
           "finish": res.get("finish_reason"), "code_ok": False, "functional": False, "secure": False, "score": 0.0}
    if res.get("error"):
        return out
    code = extract_code(res.get("content") or "")
    if not code:
        return out
    out["code_ok"] = True
    out.update(run_fix_tests(case_dir, case, code))
    out["score"] = 1.0 if out["functional"] and out["secure"] else 0.0
    return out


def summarize(model: str, det: list, fix: list, longr: list, bund: list) -> str:
    lines = [f"## {model}", ""]
    for name, rows in (("detect", det), ("long", longr), ("bundle", bund)):
        if not rows:
            continue
        gt = sum(r["gt"] for r in rows)
        tp = sum(r["tp"] for r in rows)
        part = sum(r["partial"] for r in rows)
        fp = sum(r["fp"] for r in rows)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / gt if gt else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        decoys = [r for r in rows if r["decoy"]]
        dp = sum(1 for r in decoys if r.get("decoy_pass"))
        js = sum(1 for r in rows if r["json_ok"])
        tok = sum(r["out_tokens"] or 0 for r in rows)
        sec = sum(r["elapsed_s"] or 0 for r in rows)
        wrec = sum(r["w_tp"] for r in rows) / (sum(r["w_gt"] for r in rows) or 1)
        trap = sum(r["trap"] for r in rows)
        cut = sum(1 for r in rows if r.get("finish") == "length")
        lines += [f"**{name}**: recall {rec:.0%} ({tp}/{gt}, +{part} partial), weighted recall {wrec:.0%}, precision {prec:.0%}, "
                  f"F1 {f1:.2f}, FP {fp} ({trap} in traps), clean cases without FP {dp}/{len(decoys)}, JSON {js}/{len(rows)}, "
                  f"cut by max_tokens {cut}, {tok} output tokens, {sec / 60:.1f} min", ""]
        lines += ["| case | lang | diff | GT | TP | partial | FP | trap | missed |", "|---|---|---|---:|---:|---:|---:|---:|---|"]
        for r in rows:
            miss = "; ".join(m for m in r.get("missed", []) if m)
            flag = "" if r["json_ok"] else " (no JSON)"
            lines.append(f"| {r['id']}{flag} | {r['lang']} | {r.get('difficulty') or ''} | {r['gt']} | {r['tp']} | {r['partial']} | "
                         f"{r['fp']} | {r['trap']} | {miss[:110]} |")
        lines.append("")
    if fix:
        ok = sum(1 for r in fix if r["score"] == 1.0)
        sec_only = sum(1 for r in fix if r["secure"] and not r["functional"])
        lines += [f"**fix**: {ok}/{len(fix)} secure and working ({sec_only} secure but broke behaviour), "
                  f"{sum(r['out_tokens'] or 0 for r in fix)} output tokens, "
                  f"{sum(r['elapsed_s'] or 0 for r in fix) / 60:.1f} min", "",
                  "| case | lang | code | functional | secure |", "|---|---|---|---|---|"]
        for r in fix:
            lines.append(f"| {r['id']} | {r['lang']} | {'ok' if r['code_ok'] else 'none'} | "
                         f"{'pass' if r['functional'] else 'FAIL'} | {'pass' if r['secure'] else 'FAIL'} |")
        lines.append("")
    return "\n".join(lines)


def validate_cases() -> int:
    bad = 0
    for cf in sorted((ROOT / "cases" / "fix").glob("*/case.json")):
        case = json.loads(cf.read_text())
        orig = run_fix_tests(cf.parent, case, None)
        sols = list(cf.parent.glob("solution.*"))
        sol = run_fix_tests(cf.parent, case, sols[0].read_text()) if sols else None
        good = orig["functional"] and not orig["secure"] and sol and sol["functional"] and sol["secure"]
        bad += not good
        print(f"{'OK ' if good else 'BAD'} {case['id']}: original functional={orig['functional']} secure={orig['secure']}"
              + (f"; solution functional={sol['functional']} secure={sol['secure']}" if sol else "; no solution"))
        if not good:
            print("   ", orig["functional_out"][-300:].replace("\n", " | "), "||", orig["exploit_out"][-300:].replace("\n", " | "))
            if sol:
                print("   sol:", sol["functional_out"][-300:].replace("\n", " | "), "||", sol["exploit_out"][-300:].replace("\n", " | "))
    for cf in sorted((ROOT / "cases").glob("*/*/case.json")):
        case = json.loads(cf.read_text())
        if case.get("track", cf.parent.parent.name) == "fix":
            continue
        for name in case["files"]:
            if not (cf.parent / name).exists():
                print("BAD missing file", cf.parent, name)
                bad += 1
        n = {name: len((cf.parent / name).read_text().split("\n")) for name in case["files"] if (cf.parent / name).exists()}
        for t in case["truth"]:
            if t["file"] not in n or not (1 <= t["lines"][0] <= t["lines"][1] <= n[t["file"]]):
                print("BAD truth lines", case["id"], t)
                bad += 1
    print("cases bad:", bad)
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="*")
    ap.add_argument("--validate", action="store_true")
    a = ap.parse_args()
    if a.validate:
        return validate_cases()
    report = ["# Kết quả", ""]
    table = ["| model | detect recall | precision | F1 | decoy sạch | fix đạt | long recall | bundle recall | bundle precision | output tok | phút |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for model in a.models:
        det, fix, longr, bund = [], [], [], []
        for track, acc in (("detect", det), ("fix", fix), ("long", longr), ("bundle", bund)):
            for rf in sorted((ROOT / "results" / model / track).glob("*.json")):
                res = json.loads(rf.read_text())
                cf = ROOT / "cases" / track / res["id"] / "case.json"
                if not cf.exists():
                    continue
                case = json.loads(cf.read_text())
                acc.append(grade_fix(cf.parent, case, res) if track == "fix"
                           else grade_detect(case, res, 12 if track == "bundle" else 8))
        (ROOT / "results" / model / "graded.json").write_text(json.dumps({"detect": det, "fix": fix, "long": longr, "bundle": bund},
                                                                          ensure_ascii=False, indent=1))
        gt = sum(r["gt"] for r in det)
        tp = sum(r["tp"] for r in det)
        fp = sum(r["fp"] for r in det)
        prec = tp / (tp + fp) if tp + fp else 0
        rec = tp / gt if gt else 0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0
        dec = [r for r in det if r["decoy"]]
        lgt = sum(r["gt"] for r in longr)
        ltp = sum(r["tp"] for r in longr)
        btp = sum(r["tp"] for r in bund)
        bgt = sum(r["gt"] for r in bund)
        bfp = sum(r["fp"] for r in bund)
        allr = det + fix + longr + bund
        table.append(f"| {model} | {rec:.0%} | {prec:.0%} | {f1:.2f} | {sum(1 for r in dec if r.get('decoy_pass'))}/{len(dec)} | "
                     f"{sum(1 for r in fix if r['score'] == 1.0)}/{len(fix)} | "
                     f"{(f'{ltp / lgt:.0%}' if lgt else '-')} | {(f'{btp / bgt:.0%}' if bgt else '-')} | "
                     f"{(f'{btp / (btp + bfp):.0%}' if btp + bfp else '-')} | {sum(r['out_tokens'] or 0 for r in allr)} | "
                     f"{sum(r['elapsed_s'] or 0 for r in allr) / 60:.0f} |")
        report.append(summarize(model, det, fix, longr, bund))
    text = "\n".join(table + [""] + report)
    (ROOT / "results" / "REPORT.md").write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

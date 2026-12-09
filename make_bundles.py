#!/usr/bin/env python3
import json
import pathlib
import random
import shutil

ROOT = pathlib.Path(__file__).resolve().parent
SRC = ROOT / "cases" / "detect"
DST = ROOT / "cases" / "bundle"


def main() -> None:
    cases = sorted(p.parent for p in SRC.glob("*/case.json"))
    rng = random.Random(20261204)
    rng.shuffle(cases)
    groups = [cases[i:i + 4] for i in range(0, len(cases), 4)]
    if len(groups[-1]) < 3:
        tail = groups.pop()
        groups[-1].extend(tail)
    if DST.exists():
        shutil.rmtree(DST)
    for n, group in enumerate(groups, 1):
        cid = f"b{n:02d}"
        out = DST / cid
        out.mkdir(parents=True)
        bundle = {"id": cid, "lang": "mixed", "difficulty": "hard", "decoy": False, "files": [], "truth": [],
                  "decoy_spans": [], "parts": [], "context": ""}
        ctx = ["Several independent services of the same company are reviewed together; each folder below is its own component."]
        for c_dir in group:
            c = json.loads((c_dir / "case.json").read_text())
            folder = c["id"].split("-", 1)[1]
            for f in c["files"]:
                (out / folder / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(c_dir / f, out / folder / f)
                bundle["files"].append(f"{folder}/{f}")
            for t in c["truth"]:
                t2 = dict(t, file=f"{folder}/{t['file']}")
                if t.get("alt"):
                    t2["alt"] = [dict(a, file=f"{folder}/{a['file']}") for a in t["alt"]]
                bundle["truth"].append(t2)
            for d in c.get("decoy_spans") or []:
                bundle["decoy_spans"].append(dict(d, file=f"{folder}/{d['file']}"))
            bundle["parts"].append(c["id"])
            ctx.append(f"- {folder}/: {c['context']}")
        bundle["context"] = "\n".join(ctx)
        (out / "case.json").write_text(json.dumps(bundle, ensure_ascii=False, indent=1))
        print(cid, len(bundle["files"]), "files,", len(bundle["truth"]), "bugs,", bundle["parts"])


if __name__ == "__main__":
    main()

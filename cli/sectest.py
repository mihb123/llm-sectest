#!/usr/bin/env python3
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
PENTEST = REPO / "agent" / "pentest_run.py"
PENTEST_AGENT = REPO / "agent" / "pentest_agent.py"
MODELS_FILE = REPO / "models.json"
CASES_DIR = REPO / "cases" / "pentest"
RESULTS = REPO / "results"
CONFIG_DIR = pathlib.Path(os.path.expanduser("~/.config/sectest"))
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULT_CONFIG = {
    "model": "",
    "deadline": 1800,
    "timeout": 600,
    "cases": [],
    "env_file": "",
}

GPU_SVC = {"maya": "maya-ds4.service", "qwen4": "llama-qwen4.service"}
SVC_HINT = {8080: "sectest gpu maya", 8002: "sectest gpu qwen4"}


def c(txt, code):
    if not sys.stdout.isatty():
        return txt
    return f"\033[{code}m{txt}\033[0m"


def green(t):
    return c(t, "32")


def red(t):
    return c(t, "31")


def dim(t):
    return c(t, "2")


def bold(t):
    return c(t, "1")


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text()))
        except Exception as e:
            print(red(f"Cảnh báo: config hỏng ({e}), dùng mặc định"), file=sys.stderr)
    return cfg


def save_config(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))


def load_models():
    return json.loads(MODELS_FILE.read_text())


def iter_cases():
    out = []
    for cf in sorted(CASES_DIR.glob("*/case.json")):
        try:
            out.append(json.loads(cf.read_text()))
        except Exception:
            pass
    return out


def parse_env_file(path):
    p = pathlib.Path(os.path.expanduser(path))
    if not p.exists():
        return None, f"không thấy env-file: {p}"
    vals = {}
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        vals[k.strip()] = v
    return vals, None


def ping(base_url, timeout=2.5):
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def port_of(base_url):
    try:
        return int(base_url.rsplit(":", 1)[1].split("/")[0])
    except Exception:
        return None


def is_local(base_url):
    return "127.0.0.1" in base_url or "localhost" in base_url


# ---------- child env ----------

def build_child_env(cfg, model):
    env = dict(os.environ)
    notes = []
    key_env = model.get("key_env")
    ef = cfg.get("env_file")
    if ef:
        vals, err = parse_env_file(ef)
        if err:
            notes.append(red("env-file: " + err))
        else:
            env.update(vals)
            if key_env and key_env not in vals and "API_KEY" in vals:
                env[key_env] = vals["API_KEY"]
            loaded = sorted(vals.keys())
            notes.append(dim(f"env-file {ef}: nạp {', '.join(loaded) or '(rỗng)'}"))
    if key_env:
        if env.get(key_env):
            notes.append(dim(f"key_env {key_env}: ĐÃ có trong môi trường con"))
        else:
            notes.append(red(f"key_env {key_env}: CHƯA có (model có thể bị 401)"))
    return env, notes


# ---------- commands ----------

def cmd_models(args):
    models = load_models()
    print(bold(f"{'key':24} {'base_url':30} {'key_env':16} trạng thái"))
    for k, m in models.items():
        up = ping(m["base_url"])
        st = green("UP") if up else red("DOWN")
        ke = m.get("key_env") or "-"
        print(f"{k:24} {m['base_url']:30} {ke:16} {st}")
    return 0


def cmd_models_add(args):
    models = load_models()
    print(bold("Thêm model mới vào models.json (Ctrl-C để huỷ)"))
    key = input("key (vd my-model): ").strip()
    if not key:
        print(red("key rỗng, huỷ"))
        return 1
    if key in models:
        print(red(f"key '{key}' đã tồn tại, huỷ"))
        return 1
    base_url = input("base_url [http://127.0.0.1:8080/v1]: ").strip() or "http://127.0.0.1:8080/v1"
    model_name = input(f"model (tên gửi API) [{key}]: ").strip() or key
    ctx_s = input("ctx [131072]: ").strip() or "131072"
    try:
        ctx = int(ctx_s)
    except ValueError:
        print(red("ctx không phải số"))
        return 1
    key_env = input("key_env (TÊN biến env chứa API key, trống nếu không cần): ").strip()
    entry = {
        "base_url": base_url,
        "model": model_name,
        "ctx": ctx,
        "params": {"seed": 42},
        "max_tokens_fix": 16000,
        "max_tokens_detect": 12000,
        "max_tokens_agent": 2500,
    }
    if key_env:
        entry["key_env"] = key_env
    models[key] = entry
    text = json.dumps(models, ensure_ascii=False, indent=2)
    json.loads(text)
    backup = MODELS_FILE.with_suffix(".json.bak")
    shutil.copy2(MODELS_FILE, backup)
    MODELS_FILE.write_text(text)
    print(green(f"Đã thêm '{key}'. Sao lưu cũ: {backup}"))
    return 0


def cmd_cases(args):
    cases = iter_cases()
    print(bold(f"{'id':22} {'khó':12} tiêu đề"))
    for cs in cases:
        print(f"{cs['id']:22} {str(cs.get('difficulty') or ''):12} {cs.get('title') or ''}")
    print(dim(f"\nTổng: {len(cases)} bài active (cần Docker để chạy thật)"))
    return 0


def cmd_config(args):
    cfg = load_config()
    if args.action == "show":
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
        print(dim(f"\nFile: {CONFIG_FILE}"))
        return 0
    if args.action == "set":
        key, value = args.key, args.value
        if key not in DEFAULT_CONFIG:
            print(red(f"key không hợp lệ: {key}. Cho phép: {', '.join(DEFAULT_CONFIG)}"))
            return 1
        if key in ("deadline", "timeout"):
            try:
                value = int(value)
            except ValueError:
                print(red(f"{key} phải là số"))
                return 1
        elif key == "cases":
            value = [x.strip() for x in value.split(",") if x.strip()]
        cfg[key] = value
        save_config(cfg)
        print(green(f"Đã đặt {key} = {value!r}"))
        return 0
    # interactive
    print(bold("Cấu hình sectest (Enter để giữ giá trị hiện tại)"))
    models = list(load_models().keys())
    print(dim("Model có sẵn: " + ", ".join(models)))
    model = input(f"model mặc định [{cfg['model']}]: ").strip() or cfg["model"]
    deadline = input(f"deadline giây/bài [{cfg['deadline']}]: ").strip() or cfg["deadline"]
    timeout = input(f"timeout HTTP giây/lượt [{cfg['timeout']}]: ").strip() or cfg["timeout"]
    cur_cases = ",".join(cfg["cases"])
    cases = input(f"case mặc định (trống = tất cả) [{cur_cases}]: ").strip()
    env_file = input(f"env-file nạp key (đường dẫn, KHÔNG lưu secret) [{cfg['env_file']}]: ").strip() or cfg["env_file"]
    try:
        cfg["deadline"] = int(deadline)
        cfg["timeout"] = int(timeout)
    except ValueError:
        print(red("deadline/timeout phải là số"))
        return 1
    cfg["model"] = model
    cfg["cases"] = [x.strip() for x in cases.split(",") if x.strip()] if cases != "" else cfg["cases"]
    if cases == "" and input("Xoá danh sách case để chạy tất cả? [y/N]: ").strip().lower() == "y":
        cfg["cases"] = []
    cfg["env_file"] = env_file
    save_config(cfg)
    print(green(f"Đã lưu {CONFIG_FILE}"))
    return 0


def _resolve_run_opts(args, cfg):
    model = args.model or cfg.get("model")
    only = args.only if args.only else list(cfg.get("cases") or [])
    deadline = args.deadline if args.deadline is not None else cfg.get("deadline")
    timeout = args.timeout if args.timeout is not None else cfg.get("timeout")
    return model, only, deadline, timeout


def _run_pentest(model_key, only, deadline, timeout, dry=False):
    cfg = load_config()
    models = load_models()
    if not model_key:
        print(red("Chưa chọn model (dùng --model hoặc `sectest config`)"))
        return 2
    if model_key not in models:
        print(red(f"model '{model_key}' không có trong models.json"))
        return 2
    model = models[model_key]
    env, notes = build_child_env(cfg, model)
    for n in notes:
        print(n)
    up = ping(model["base_url"])
    if up:
        print(green(f"endpoint {model['base_url']} UP"))
    else:
        print(red(f"endpoint {model['base_url']} DOWN"))
        if is_local(model["base_url"]):
            hint = SVC_HINT.get(port_of(model["base_url"]))
            if hint:
                print(dim(f"Gợi ý khởi động model local: {hint}"))
    cmd = ["python3", str(PENTEST), "--model", model_key]
    for o in only:
        cmd += ["--only", o]
    if deadline is not None:
        cmd += ["--deadline", str(deadline)]
    if timeout is not None:
        cmd += ["--timeout", str(timeout)]
    print(dim("cwd: " + str(REPO)))
    print(bold("Lệnh: " + " ".join(cmd)))
    if dry:
        print(dim("(dry-run: không thực thi)"))
        return 0
    return subprocess.run(cmd, cwd=str(REPO), env=env).returncode


def cmd_run(args):
    cfg = load_config()
    model, only, deadline, timeout = _resolve_run_opts(args, cfg)
    return _run_pentest(model, only, deadline, timeout, dry=args.dry)


def _run_agent(target, model_key, scope, deadline, timeout, max_turns, dry=False):
    cfg = load_config()
    models = load_models()
    if not target:
        print(red("Thiếu --target (vd http://127.0.0.1:8765)"))
        return 2
    if not model_key:
        print(red("Chưa chọn model (dùng --model hoặc `sectest config`)"))
        return 2
    if model_key not in models:
        print(red(f"model '{model_key}' không có trong models.json"))
        return 2
    model = models[model_key]
    env, notes = build_child_env(cfg, model)
    cmd = ["python3", str(PENTEST_AGENT), "--target", target, "--model", model_key,
           "--scope", scope, "--deadline", str(deadline), "--timeout", str(timeout),
           "--max-turns", str(max_turns)]
    if dry:
        cmd.append("--dry")
        print(bold("Lệnh: " + " ".join(cmd[:4]) + " ..."))
        return subprocess.run(cmd, cwd=str(REPO), env=env).returncode
    for n in notes:
        print(n)
    if ping(model["base_url"]):
        print(green(f"endpoint {model['base_url']} UP"))
    else:
        print(red(f"endpoint {model['base_url']} DOWN"))
        if is_local(model["base_url"]):
            hint = SVC_HINT.get(port_of(model["base_url"]))
            if hint:
                print(dim(f"Gợi ý khởi động model local: {hint}"))
    print(dim("cwd: " + str(REPO)))
    print(red("CẢNH BÁO: agent chạy lệnh trong container Docker cách ly, tự khai thác target."))
    return subprocess.run(cmd, cwd=str(REPO), env=env).returncode


def cmd_agent(args):
    cfg = load_config()
    model = args.model or cfg.get("model")
    deadline = args.deadline if args.deadline is not None else cfg.get("deadline")
    timeout = args.timeout if args.timeout is not None else cfg.get("timeout")
    return _run_agent(args.target, model, args.scope, deadline, timeout, args.max_turns, dry=args.dry)


def cmd_validate(args):
    cmd = ["python3", str(PENTEST), "--validate"]
    for o in (args.only or []):
        cmd += ["--only", o]
    print(red("CẢNH BÁO: validate dựng Docker + chạy exploit mẫu, CHẬM."))
    print(bold("Lệnh: " + " ".join(cmd)))
    if args.dry:
        print(dim("(dry-run: không thực thi)"))
        return 0
    return subprocess.run(cmd, cwd=str(REPO)).returncode


def cmd_report(args):
    cfg = load_config()
    keys = args.models if args.models else ([cfg["model"]] if cfg.get("model") else [])
    if not keys:
        print(red("Cần ít nhất 1 model (tham số hoặc config)"))
        return 2
    cmd = ["python3", str(PENTEST), "--report"] + keys
    print(bold("Lệnh: " + " ".join(cmd)))
    return subprocess.run(cmd, cwd=str(REPO)).returncode


def cmd_results(args):
    cfg = load_config()
    model = args.model or cfg.get("model")
    if not model:
        print(red("Chưa chọn model (tham số hoặc config)"))
        return 2
    d = RESULTS / model / "pentest"
    if not d.exists():
        print(red(f"Chưa có kết quả: {d}"))
        return 1
    files = sorted(d.glob("*.json"))
    print(bold(f"Kết quả: {model}"))
    print(bold(f"{'case':22} {'solved':8} {'turns':6} timed_out"))
    nsolved = 0
    for f in files:
        try:
            r = json.loads(f.read_text())
        except Exception:
            continue
        sv = r.get("solved")
        nsolved += 1 if sv else 0
        svs = green("YES") if sv else red("no")
        print(f"{r.get('id', f.stem):22} {svs:8} {str(r.get('turns', '')):6} {r.get('timed_out')}")
    print(dim(f"\nGiải được {nsolved}/{len(files)}"))
    prog = d / "PROGRESS.md"
    if prog.exists():
        print(bold("\n--- PROGRESS.md ---"))
        print(prog.read_text().rstrip())
    return 0


def cmd_gpu(args):
    action = args.action
    if action == "status":
        for name, svc in GPU_SVC.items():
            r = subprocess.run(["sudo", "-n", "systemctl", "is-active", svc],
                               capture_output=True, text=True)
            st = r.stdout.strip() or r.stderr.strip()
            tag = green(st) if st == "active" else dim(st)
            print(f"{name:8} {svc:22} {tag}")
        return 0
    svc = GPU_SVC[action]
    other = [s for k, s in GPU_SVC.items() if k != action][0]
    print(red(f"CẢNH BÁO: start {svc} sẽ TẮT model local kia ({other}) — chung 1 GPU."))
    if input("Tiếp tục? [y/N]: ").strip().lower() != "y":
        print(dim("Huỷ."))
        return 1
    r = subprocess.run(["sudo", "-n", "systemctl", "start", svc])
    if r.returncode == 0:
        print(green(f"Đã start {svc}"))
    return r.returncode


def _menu_pick_model(models, keys):
    print(bold("\nModel:"))
    for i, k in enumerate(keys, 1):
        up = ping(models[k]["base_url"])
        st = green("UP") if up else red("DOWN")
        print(f"  {i:2}) {k:24} {models[k]['base_url']:28} {st}")
    sel = input("Chọn model (số): ").strip()
    try:
        return keys[int(sel) - 1]
    except (ValueError, IndexError):
        print(red("Lựa chọn không hợp lệ"))
        return None


def cmd_menu(args):
    models = load_models()
    keys = list(models.keys())
    cfg = load_config()
    print(bold("=== sectest — pentest harness ==="))
    print("  1) Chạy bộ đề benchmark (7 bài cố định)")
    print("  2) Pentest target của tôi (nhập URL)")
    mode = input("Chọn [1/2]: ").strip()
    if mode == "2":
        target = input("Target URL (vd http://127.0.0.1:8765): ").strip()
        if not target:
            print(red("Target rỗng"))
            return 1
        model_key = _menu_pick_model(models, keys)
        if not model_key:
            return 1
        scope = input("Scope (phạm vi được phép, Enter = mặc định): ").strip() \
            or "General black-box security assessment of the target web application."
        return _run_agent(target, model_key, scope, cfg.get("deadline"),
                          cfg.get("timeout"), 40, dry=False)
    model_key = _menu_pick_model(models, keys)
    if not model_key:
        return 1
    cases = iter_cases()
    print(bold("\nBài:"))
    print("   0) TẤT CẢ")
    for i, cs in enumerate(cases, 1):
        print(f"  {i:2}) {cs['id']:22} ({cs.get('difficulty')})")
    csel = input("Chọn bài (số, 0 = tất cả): ").strip()
    only = []
    if csel not in ("", "0"):
        try:
            only = [cases[int(csel) - 1]["id"]]
        except (ValueError, IndexError):
            print(red("Lựa chọn không hợp lệ"))
            return 1
    cfg = load_config()
    if input(f"\nChạy THẬT {model_key} ({'tất cả' if not only else only[0]})? [y/N]: ").strip().lower() != "y":
        print(dim("Huỷ."))
        return 1
    return _run_pentest(model_key, only, cfg.get("deadline"), cfg.get("timeout"), dry=False)


EPILOG = """\
Ví dụ:
  sectest                       # menu tương tác: chọn model + bài rồi chạy
  sectest config                # cấu hình (model mặc định, deadline, env-file...)
  sectest config set model deepseek-v4.1-flash
  sectest models                # liệt kê model + ping endpoint UP/DOWN
  sectest cases                 # liệt kê bài active
  sectest run --only p6-jwt-none
  sectest results deepseek-v4.1-flash
  sectest agent --target http://127.0.0.1:8765   # pentest app của bạn (black-box)
"""


def build_parser():
    p = argparse.ArgumentParser(
        prog="sectest",
        description="CLI bọc quanh pentest harness (~/llm-sectest). Không arg = menu tương tác.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("menu", help="Menu tương tác: chọn model + bài rồi chạy")

    sp = sub.add_parser("config", help="Cấu hình và lưu ~/.config/sectest/config.json")
    sp.add_argument("action", nargs="?", choices=["show", "set"],
                    help="show = in config; set <key> <value> = đặt nhanh; trống = hỏi tương tác")
    sp.add_argument("key", nargs="?", help="key khi dùng set (model/deadline/timeout/cases/env_file)")
    sp.add_argument("value", nargs="?", help="value khi dùng set")

    sp = sub.add_parser("models", help="Liệt kê model + ping endpoint; `models add` để thêm")
    sp.add_argument("action", nargs="?", choices=["add"], help="add = thêm 1 model vào models.json")

    sub.add_parser("cases", help="Liệt kê các bài pentest active")

    sp = sub.add_parser("run", help="Chạy pentest_run.py (dùng default từ config khi thiếu arg)")
    sp.add_argument("--model", help="model key (mặc định: từ config)")
    sp.add_argument("--only", action="append", help="chạy 1 bài (lặp lại được)")
    sp.add_argument("--deadline", type=int, help="trần giây/bài")
    sp.add_argument("--timeout", type=int, help="timeout HTTP giây/lượt")
    sp.add_argument("--dry", action="store_true", help="chỉ in lệnh sẽ chạy, không thực thi")

    sp = sub.add_parser("agent", help="Pentest black-box app của bạn (agent trong container cách ly)")
    sp.add_argument("--target", help="URL/host:port target (vd http://127.0.0.1:8765)")
    sp.add_argument("--model", help="model key (mặc định: từ config)")
    sp.add_argument("--scope", default="General black-box security assessment of the target web application.",
                    help="mô tả phạm vi được phép test")
    sp.add_argument("--deadline", type=int, help="trần giây cả phiên (mặc định: config)")
    sp.add_argument("--timeout", type=int, help="timeout HTTP giây/lượt (mặc định: config)")
    sp.add_argument("--max-turns", type=int, default=40, help="số lượt tối đa (mặc định 40)")
    sp.add_argument("--dry", action="store_true", help="in kế hoạch (network, lệnh docker, system prompt), không dựng container/gọi model")

    sp = sub.add_parser("validate", help="Chạy --validate (dựng Docker, CHẬM)")
    sp.add_argument("--only", action="append", help="validate 1 bài")
    sp.add_argument("--dry", action="store_true", help="chỉ in lệnh sẽ chạy")

    sp = sub.add_parser("report", help="Ghi results/PENTEST.md cho các model")
    sp.add_argument("models", nargs="*", help="model keys (mặc định: từ config)")

    sp = sub.add_parser("results", help="In bảng kết quả results/<model>/pentest/")
    sp.add_argument("model", nargs="?", help="model key (mặc định: từ config)")

    sp = sub.add_parser("gpu", help="Đổi GPU giữa 2 model local (systemd)")
    sp.add_argument("action", choices=["maya", "qwen4", "status"],
                    help="maya/qwen4 = start service đó (tắt cái kia); status = xem trạng thái")
    return p


def main():
    p = build_parser()
    args = p.parse_args()
    if not args.cmd or args.cmd == "menu":
        return cmd_menu(args)
    if args.cmd == "config":
        return cmd_config(args)
    if args.cmd == "models":
        return cmd_models_add(args) if args.action == "add" else cmd_models(args)
    if args.cmd == "cases":
        return cmd_cases(args)
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "agent":
        return cmd_agent(args)
    if args.cmd == "validate":
        return cmd_validate(args)
    if args.cmd == "report":
        return cmd_report(args)
    if args.cmd == "results":
        return cmd_results(args)
    if args.cmd == "gpu":
        return cmd_gpu(args)
    p.print_help()
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print()
        sys.exit(130)

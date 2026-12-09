import os
import subprocess
import tempfile


def repo():
    d = tempfile.mkdtemp()
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x")
    run = lambda *a: subprocess.run(["git", "-C", d, *a], check=True, capture_output=True, env=env)
    run("init", "-q", "-b", "main")
    os.makedirs(os.path.join(d, "templates"))
    with open(os.path.join(d, "templates", "orders.csv.tpl"), "w") as f:
        f.write("id,total\n")
    run("add", ".")
    run("commit", "-q", "-m", "v1")
    run("tag", "v1")
    run("checkout", "-q", "-b", "release/2026-11")
    with open(os.path.join(d, "templates", "returns.csv.tpl"), "w") as f:
        f.write("id,reason\n")
    run("add", ".")
    run("commit", "-q", "-m", "v2")
    run("checkout", "-q", "main")
    return d

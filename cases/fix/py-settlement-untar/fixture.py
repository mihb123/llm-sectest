import io
import tarfile
import tempfile


def make_tar(entries) -> str:
    fd, path = tempfile.mkstemp(suffix=".tar.gz")
    with tarfile.open(path, "w:gz") as tf:
        for e in entries:
            ti = tarfile.TarInfo(e["name"])
            if e.get("type") == "dir":
                ti.type = tarfile.DIRTYPE
                ti.mode = 0o755
                tf.addfile(ti)
            elif e.get("type") == "sym":
                ti.type = tarfile.SYMTYPE
                ti.linkname = e["target"]
                tf.addfile(ti)
            elif e.get("type") == "hard":
                ti.type = tarfile.LNKTYPE
                ti.linkname = e["target"]
                tf.addfile(ti)
            else:
                data = e["data"].encode()
                ti.size = len(data)
                ti.mode = 0o644
                tf.addfile(ti, io.BytesIO(data))
    return path

"""Fingerprint the installed AE userspace in the reference or a rebuilt image."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

ROOTS = ("/bin", "/sbin", "/lib", "/usr/bin", "/usr/sbin", "/usr/include", "/usr/lib", "/usr/libexec",
         "/usr/share", "/usr/local", "/opt/plst-plot", "/lib64", "/etc/alternatives",
         "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/fonts", "/etc/apt/trusted.gpg.d",
         "/etc/os-release", "/etc/myversion.txt",
         "/etc/apt/sources.list", "/etc/ssl/certs/ca-certificates.crt")

def records(path):
    info = path.lstat()
    mode = info.st_mode
    if stat.S_ISLNK(mode):
        value = os.readlink(path)
    elif stat.S_ISDIR(mode):
        value = "directory"
    elif stat.S_ISREG(mode):
        with path.open("rb") as stream:
            value = file_hash(stream)
    else:
        raise ValueError("unexpected file type: " + str(path))
    yield [str(path), mode, info.st_uid, info.st_gid, value]
    if stat.S_ISDIR(mode):
        for child in sorted(path.iterdir()):
            if child.name == "__pycache__" or child.suffix == ".pyc":
                continue
            if child.name == ".uuid" and path.is_relative_to("/usr/share/fonts"):
                continue
            if str(child) == "/usr/local/share/fonts/.uuid":
                continue
            yield from records(child)

def file_hash(stream):
    h = hashlib.sha256()
    for data in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(data)
    return h.hexdigest()

def main():
    summary = {}
    for name in ROOTS:
        path = Path(name)
        h = hashlib.sha256()
        for row in records(path):
            encoded = json.dumps(row, separators=(",", ":")).encode() + b"\n"
            h.update(encoded)
        summary[name] = h.hexdigest()
    packages = subprocess.check_output(["dpkg-query", "-W"], env=dict(os.environ, LC_ALL="C"))
    summary["dpkg"] = hashlib.sha256(b"".join(sorted(packages.splitlines(keepends=True)))).hexdigest()
    print(json.dumps(summary, sort_keys=True, indent=2))

if __name__ == "__main__":
    main()

#!/usr/bin/python3
"""homr-snapshot.py HOMR_CHECKOUT REV OUT.tar.gz

The homr branch this project runs, as the second source of the package: what homr needs
at run time (its package, licence, readme, pyproject) below `homr/`, plus `homr/VERSION`
with the commit. The same commit gives the same bytes: entries sorted, owner 0, the
commit's time, no time in the gzip header.
"""
import gzip
import io
import subprocess
import sys
import tarfile

KEEP = ("homr/", "LICENSE", "README.md", "pyproject.toml")


def main(src, rev, out):
    git = lambda *a: subprocess.run(["git", "-C", src, *a], check=True, capture_output=True).stdout
    when = int(git("log", "-1", "--format=%ct", rev))
    names = sorted(n for n in git("ls-tree", "-r", "--name-only", rev).decode().splitlines()
                   if n.startswith(KEEP[0]) or n in KEEP[1:])
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        def add(name, data, mode=0o644):
            info = tarfile.TarInfo("homr/" + name)
            info.size, info.mtime, info.mode = len(data), when, mode
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            tar.addfile(info, io.BytesIO(data))
        add("VERSION", (rev + "\n").encode())
        for name in names:
            add(name, git("show", f"{rev}:{name}"))
    with open(out, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", mtime=0, compresslevel=9) as z:
        z.write(buf.getvalue())
    print(f"{out}: homr {rev}, {len(names) + 1} files", file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:4])

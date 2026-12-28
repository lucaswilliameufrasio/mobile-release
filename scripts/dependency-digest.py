"""Hash installation output before caching, then verify it on each fresh runner."""
import hashlib
import os
from pathlib import Path
import stat
import sys


def tree_hash(roots):
    total = hashlib.sha256()
    for root in sorted(roots):
        if not root.is_dir() or root.is_symlink():
            raise ValueError("Missing dependency directory")
        for path in sorted(root.rglob("*")):
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                value = hashlib.sha256(os.fsencode(os.readlink(path))).digest()
            elif stat.S_ISREG(mode):
                with path.open("rb") as stream:
                    checksum = hashlib.sha256()
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        checksum.update(block)
                    value = checksum.digest()
            elif stat.S_ISDIR(mode):
                continue
            else:
                raise ValueError("Unsupported dependency file type")
            total.update(os.fsencode(path) + b"\0")
            total.update((stat.S_IFMT(mode) | (mode & 0o111)).to_bytes(4, "big"))
            total.update(value)
    return total.hexdigest()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Specify relative dependency directories")
    print(tree_hash(map(Path, sys.argv[1:])))

"""Stage the server source and configuration embedded in the desktop app."""

import hashlib
import shutil
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
for file in (
    "Dockerfile",
    ".dockerignore",
    "compose.yaml",
    "compose.quickstart.yaml",
    "pyproject.toml",
    "uv.lock",
    "alembic.ini",
    "logging.json",
    "infra/Caddyfile",
    "infra/Caddyfile.quickstart",
    "infra/haproxy.cfg",
):
    target = out / file
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / file, target)
for directory in ("src", "migrations"):
    shutil.copytree(
        root / directory,
        out / directory,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
digest = hashlib.sha256()
for file in sorted(out.rglob("*")):
    if file.is_file() and file != out / "version":
        digest.update(file.relative_to(out).as_posix().encode())
        digest.update(b"\0")
        digest.update(hashlib.sha256(file.read_bytes()).digest())
(out / "version").write_text(digest.hexdigest(), encoding="ascii")

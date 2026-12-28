"""Check release artifacts without installing from an external package index."""

import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

(wheel,) = Path("dist").glob("*.whl")
(source,) = Path("dist").glob("*.tar.gz")
with tarfile.open(source) as archive:
    names = archive.getnames()
with zipfile.ZipFile(wheel) as archive:
    names.extend(archive.namelist())
    assert archive.testzip() is None
    assert "homemon/py.typed" in archive.namelist()
    assert any(
        name.endswith(".dist-info/entry_points.txt") for name in archive.namelist()
    )
for name in names:
    path = Path(name)
    if {
        ".env",
        ".secrets",
        "backups",
        "vault.yml",
        "inventory.yml",
        ".git",
        ".venv",
    } & set(path.parts) or path.suffix in {".db", ".dump", ".key", ".pem"}:
        raise SystemExit(f"Unexpected private file in release: {name}")
with tempfile.TemporaryDirectory() as directory:
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--target",
            directory,
            str(wheel),
        ],
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from homemon.cli import main
from homemon.tui.app import Dashboard
from homemon.agent.collectors import LinuxCollector
for module in ('homemon.cli','homemon.tui.app','homemon.agent.collectors'):
    assert Path(sys.modules[module].__file__).is_relative_to(sys.argv[1])
sys.argv=['homemon','--help']
main()
""",
            directory,
        ],
        check=True,
        cwd=directory,
    )

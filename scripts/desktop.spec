import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from PyInstaller.config import CONF

root = Path(SPECPATH).parent
migrations = root / "migrations"
packed_packages = (
    "alembic", "anyio", "click", "cryptography", "fastapi", "httpcore", "httpx",
    "pydantic", "pydantic_settings", "sqlalchemy", "starlette", "uvicorn",
)
a = Analysis(
    [str(root / "src/homemon/agent/desktop.py")],
    datas=[
        (str(migrations / "env.py"), "host-stack/migrations"),
        (str(migrations / "versions/*.py"), "host-stack/migrations/versions"),
        (str(root / "src/homemon/web/static"), "homemon/web/static"),
    ],
    hiddenimports=[
        "uvicorn.loops.asyncio", "uvicorn.protocols.http.h11_impl",
        "uvicorn.lifespan.on", "uvicorn.lifespan.off",
        "sqlalchemy.dialects.sqlite.pysqlite",
    ],
    runtime_hooks=[str(root / "scripts/desktop-runtime.py")],
    module_collection_mode={name: "pyc" for name in packed_packages},
    excludes=[
        "psycopg", "psycopg_binary", "psycopg_c",
        "rich", "pygments", "textual", "setuptools", "pkg_resources",
        "readline", "curses", "_curses", "_curses_panel",
    ],
    optimize=2,
)
if sys.platform == "win32":
    # Use the installed Microsoft redistributable and Windows' own UCRT.
    a.binaries = [
        entry for entry in a.binaries
        if Path(entry[0]).name.lower() != "ucrtbase.dll"
        and not Path(entry[0]).name.lower().startswith(("api-ms-win-", "vcruntime"))
    ]

if sys.platform.startswith("linux"):
    # Keep the desktop's font stack and its transitive libraries together.
    system_font_libraries = (
        "libfontconfig.so", "libfreetype.so", "libexpat.so",
        "libpng16.so", "libbrotli", "libz.so", "libgcc_s.so",
    )
    a.binaries = [
        entry for entry in a.binaries
        if not entry[0].startswith(system_font_libraries)
    ]
    # The Linux build links Ubuntu's Tcl/Tk libraries. Keep their scripts
    # together with those libraries, since patch releases check exact versions.
    tcl, tk = Path("/usr/share/tcltk/tcl8.6"), Path("/usr/share/tcltk/tk8.6")
    if tcl.is_dir() and tk.is_dir():
        a.datas = [
            entry for entry in a.datas
            if not entry[0].startswith(("_tcl_data/", "_tk_data/"))
        ]
        a.datas += Tree(str(tcl), prefix="_tcl_data")
        a.datas += Tree(str(tk), prefix="_tk_data")


# Keep Python's bootstrap files accessible to the bootloader. Compress the
# larger application libraries together rather than compressing each alone.
packed_directories = tuple(f"{name}/" for name in packed_packages) + (
    "pydantic_core/", "_tcl_data/", "_tk_data/",
)
packed_libraries = ("libtcl", "libtk", "tcl86", "tk86", "libcrypto-", "libssl-", "sqlite3.dll")
packed_extensions = ("_sqlite3.", "_cffi_backend.")


def solid_entry(entry):
    name, _, kind = entry
    name = name.replace("\\", "/")
    return kind != "SYMLINK" and (
        name.startswith(packed_directories)
        or ("/" not in name and name.startswith(packed_libraries))
        or name.rsplit("/", 1)[-1].startswith(packed_extensions)
    )


work = Path(CONF["workpath"])
if os.environ.get("HOMEMON_DESKTOP_NOTICES") == "1":
    entries = (*a.pure, *a.binaries, *a.datas)
    manifest = work / "desktop-notice-inputs.json"
    manifest.write_text(json.dumps({
        "files": [source for _, source, _ in entries],
        "modules": sorted(
            {name.partition(".")[0] for name, _, _ in a.pure}
            | {
                name.replace("\\", "/").split("/", 1)[0].partition(".")[0]
                for name, _, _ in a.binaries + a.datas
            }
        ),
        "binaries": [source for _, source, kind in a.binaries if kind != "SYMLINK"],
    }), encoding="utf-8")
    subprocess.run([
        sys.executable, str(root / "scripts/desktop-notices.py"),
        str(manifest), CONF["distpath"],
    ], check=True)

payload = work / "desktop-payload.tar.xz"
packed = sorted(entry for entry in a.binaries + a.datas if solid_entry(entry))
with TemporaryDirectory(dir=work) as temporary, tarfile.open(payload, "w:xz", preset=9) as archive:
    for name, source, kind in packed:
        if sys.platform.startswith("linux") and kind in {"BINARY", "EXTENSION"}:
            target = Path(temporary) / "library.so"
            shutil.copyfile(source, target)
            subprocess.run(["strip", "--strip-unneeded", str(target)], check=True)
            source = target
        member = tarfile.TarInfo(name.replace("\\", "/"))
        member.size = Path(source).stat().st_size
        with open(source, "rb") as stream:
            archive.addfile(member, stream)

a.binaries = [entry for entry in a.binaries if not solid_entry(entry)]
a.datas = [entry for entry in a.datas if not solid_entry(entry)]
a.datas += [(payload.name, str(payload), "DATA")]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [], name="HomeMon",
    console=False, strip=sys.platform.startswith("linux"),
)

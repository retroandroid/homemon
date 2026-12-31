import sys
from pathlib import Path

root = Path(SPECPATH).parent
migrations = root / "migrations"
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
    excludes=[
        "psycopg", "psycopg_binary", "psycopg_c",
        "rich", "pygments", "textual", "setuptools", "pkg_resources",
    ],
    optimize=2,
)
if sys.platform.startswith("linux"):
    # Keep the desktop's font stack and its transitive libraries together.
    system_font_libraries = (
        "libfontconfig.so", "libfreetype.so", "libexpat.so",
        "libpng16.so", "libbrotli", "libz.so",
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
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [], name="HomeMon",
    # Leave native files in one stream for the outer XZ or 7z compressor.
    console=False, cdict={}, strip=sys.platform.startswith("linux"),
)

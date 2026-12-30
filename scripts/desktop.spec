import sys
from pathlib import Path

root = Path(SPECPATH).parent
a = Analysis(
    [str(root / "src/homemon/agent/desktop.py")],
    datas=[
        (str(root / "host-stack"), "host-stack"),
        (str(root / "src/homemon/web/static"), "homemon/web/static"),
    ],
    hiddenimports=[
        "uvicorn.loops.asyncio", "uvicorn.protocols.http.h11_impl",
        "uvicorn.lifespan.on", "uvicorn.lifespan.off",
        "sqlalchemy.dialects.sqlite.pysqlite",
    ],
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
    a.datas = [
        entry for entry in a.datas
        if not entry[0].startswith(("_tcl_data/", "_tk_data/"))
    ]
    a.datas += Tree("/usr/share/tcltk/tcl8.6", prefix="_tcl_data")
    a.datas += Tree("/usr/share/tcltk/tk8.6", prefix="_tk_data")
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="HomeMon", console=False)

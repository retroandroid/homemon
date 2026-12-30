import sys
from pathlib import Path

root = Path(SPECPATH).parent
a = Analysis(
    [str(root / "src/homemon/agent/desktop.py")],
    datas=[(str(root / "host-stack"), "host-stack")],
)
if sys.platform.startswith("linux"):
    # Use the desktop's font stack and its matching configuration.
    a.binaries = [
        entry for entry in a.binaries
        if not entry[0].startswith(("libfontconfig.so", "libfreetype.so"))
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

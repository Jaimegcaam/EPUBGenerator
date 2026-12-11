# PyInstaller recipe: `pyinstaller packaging/EPUBGenerator.spec` (run from the project folder).
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

root = Path(SPECPATH).parent
datas = [(str(root / "static"), "static"), (str(root / "sites_config.json"), "."), (str(root / "catalog.json"), ".")]
binaries, hiddenimports = [], ["lxml.etree", "lxml._elementpath"]

for package in ("playwright", "playwright_stealth", "ebooklib", "certifi"):
    d, b, h = collect_all(package)
    datas += d; binaries += b; hiddenimports += h
hiddenimports += collect_submodules("keyring.backends")

a = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="EPUBGenerator",
    console=False,
    icon=str(root / "packaging" / ("icon.ico" if sys.platform == "win32" else "icon.png")),
)
coll = COLLECT(exe, a.binaries, a.datas, name="EPUBGenerator")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="EPUBGenerator.app",
        icon=str(root / "packaging" / "icon.png"),
        bundle_identifier="com.epubgenerator.app",
        info_plist={"CFBundleDisplayName": "EPUBGenerator", "NSHighResolutionCapable": True},
    )

# PyInstaller spec for the engine that ships inside Clutch.app.
from PyInstaller.utils.hooks import collect_data_files

datas = []
for package in ("patchright", "browserforge", "apify_fingerprint_datapoints", "tld"):
    datas += collect_data_files(package)

a = Analysis(
    ["entry.py"],
    datas=datas,
    # Scrapling and MCP resolve these lazily, by name.
    hiddenimports=[
        "scrapling.fetchers.requests",
        "scrapling.fetchers.stealth_chrome",
        "markdownify",
        "playwright_blocker._domains",
        "uvicorn.lifespan.on",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
    ],
    # Stock Playwright is only a type import in browserforge. Leaving it out saves about 150 MB.
    excludes=["playwright", "IPython", "jedi", "matplotlib_inline", "tkinter", "pytest", "PyInstaller"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="clutch-engine", console=True, target_arch="arm64", upx=False)
COLLECT(exe, a.binaries, a.datas, name="clutch-engine", upx=False)

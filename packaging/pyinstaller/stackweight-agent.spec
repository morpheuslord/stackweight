# PyInstaller build of the standalone stackweight-agent executable.
#
# Build from the repository root, in an environment that has stackweight and PyInstaller
# installed (see .github/workflows/agent-build.yml):
#
#     pyinstaller --clean --noconfirm --distpath dist packaging/pyinstaller/stackweight-agent.spec
#
# One file, console application. The catalog, benchmarks and ParsedStack schema ship as data
# files inside the stackweight package; parser grammars ship with lark and python-hcl2.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = []
for package in ("stackweight", "hcl2", "lark"):
    datas += collect_data_files(package, excludes=["**/tests/**", "**/__pycache__/**"])

hiddenimports = collect_submodules("stackweight", filter=lambda name: ".tests" not in name)
hiddenimports += collect_submodules("hcl2")

excludes = [
    "pytest",
    "_pytest",
    "hypothesis",
    "respx",
    "tkinter",
    "unittest",
    "pydoc_data",
    "stackweight_server",
]

a = Analysis(
    ["stackweight_agent.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="stackweight-agent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

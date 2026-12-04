import os
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
RELEASE_ROOT = Path(os.environ["FREEMAN_RELEASE_ROOT"]).resolve() if "FREEMAN_RELEASE_ROOT" in os.environ else None
RUNTIME = (RELEASE_ROOT or APP_DIR) / ".phase02"
EXE_NAME = "Freeman Mark Cleaner.exe"
DEVELOPMENT_VERSION = "0.22"
APP_VERSION = (APP_DIR / "version.txt").read_text(encoding="ascii").strip() if RELEASE_ROOT else DEVELOPMENT_VERSION
APP_DISPLAY_VERSION = f"{APP_VERSION} beta" if APP_VERSION == DEVELOPMENT_VERSION else APP_VERSION


def interpreter(name):
    base = RUNTIME / name
    for path in (base / "pythonw.exe", base / "Scripts" / "pythonw.exe"):
        if path.is_file():
            return path
    raise FileNotFoundError(f"缺少 {base} 中的 Python 运行环境。")

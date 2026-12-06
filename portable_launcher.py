import ctypes
import os
from pathlib import Path
import subprocess
import sys
import traceback


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from release_paths import APP_DIR, RELEASE_ROOT, interpreter


def launch_python(python, action):
    subprocess.Popen([
        str(python), "-E", "-B", "-c",
        "import sys; sys.path.insert(0,sys.argv[1]); import portable_launcher; sys.argv=sys.argv[1:]; portable_launcher.run()",
        str(APP_DIR), action,
    ], cwd=RELEASE_ROOT or APP_DIR, creationflags=subprocess.CREATE_NO_WINDOW)


def launch_runtime(runtime, action):
    launch_python(interpreter(runtime), action)


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "auto"
    if action == "auto" and (Path(os.environ["SystemRoot"]) / "System32/nvcuda.dll").is_file():
        try:
            launch_runtime("venv-cuda", "cuda")
            return
        except OSError:
            pass

    sys.path.insert(0, str(APP_DIR))
    try:
        from app import main as run_app
    except (ImportError, OSError):
        if RELEASE_ROOT is None or action == "ui":
            raise
        launch_python(RELEASE_ROOT / "ui-runtime" / "pythonw.exe", "ui")
        return
    run_app(warm_processors=action == "cuda")


def run():
    try:
        main()
    except Exception:
        log = (RELEASE_ROOT or APP_DIR) / "startup-error.log"
        message = "启动失败。请确认已完整解压便携包。"
        try:
            log.write_text(traceback.format_exc(), encoding="utf-8")
            message += f"\n\n错误详情已写入\n{log}"
        except OSError:
            message += "\n\n" + traceback.format_exc().strip().splitlines()[-1]
        ctypes.windll.user32.MessageBoxW(None, message, "Freeman Mark Cleaner", 0x10)


if __name__ == "__main__":
    run()

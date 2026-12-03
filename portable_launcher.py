import ctypes
from pathlib import Path
import subprocess
import sys
import traceback


ROOT = Path(__file__).resolve().parent


def has_nvidia_device():
    try:
        driver = ctypes.WinDLL("nvcuda.dll", winmode=0x800)
        count = ctypes.c_int()
        return driver.cuInit(0) == 0 and driver.cuDeviceGetCount(ctypes.byref(count)) == 0 and count.value > 0
    except OSError:
        return False


def launch_runtime(runtime, action):
    interpreter = ROOT / ".phase02" / runtime / "pythonw.exe"
    subprocess.Popen([str(interpreter), "-B", str(Path(__file__).resolve()), action], cwd=ROOT)


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "auto"
    if action == "auto" and has_nvidia_device():
        try:
            launch_runtime("venv-cuda", "cuda")
            return
        except OSError:
            pass

    if action == "cuda":
        try:
            import torch
            usable = torch.cuda.is_available()
        except (ImportError, OSError, RuntimeError):
            usable = False
        if not usable:
            launch_runtime("venv", "xpu")
            return

    sys.path.insert(0, str(ROOT))
    from app import main as run_app
    run_app()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log = ROOT / "startup-error.log"
        message = "启动失败。请确认已完整解压便携包。"
        try:
            log.write_text(traceback.format_exc(), encoding="utf-8")
            message += f"\n\n错误详情已写入\n{log}"
        except OSError:
            message += "\n\n" + traceback.format_exc().strip().splitlines()[-1]
        ctypes.windll.user32.MessageBoxW(None, message, "Freeman Mark Cleaner", 0x10)

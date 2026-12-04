import base64
import ctypes as ct
from dataclasses import dataclass
import hashlib
import json
import msvcrt
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
from zipfile import ZipFile

from release_paths import APP_DIR, APP_VERSION, EXE_NAME, RELEASE_ROOT


MAX_PACKAGE = 128 * 1024**2
MAX_MANIFEST = 128 * 1024
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){1,2}")
NAME = re.compile(r"[a-zA-Z0-9_.-]+")


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    size: int
    digest: str
    notes: str
    envelope: bytes


class DownloadCancelled(Exception):
    pass


def version_key(version):
    if not isinstance(version, str) or not VERSION.fullmatch(version) or len(version) > 24:
        raise ValueError("版本号无效。")
    values = tuple(map(int, version.split(".")))
    return values + (0,) * (3 - len(values))


def https(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("更新地址必须使用 HTTPS。")
    return url


class HTTPSRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return super().redirect_request(request, fp, code, msg, headers, https(newurl))


def open_update(url):
    return build_opener(HTTPSRedirect()).open(https(url), timeout=12)


def verified_update(envelope, root):
    wrapper = json.loads(envelope)
    payload = base64.b64decode(wrapper["payload"], validate=True)
    signature = base64.b64decode(wrapper["signature"], validate=True)
    with tempfile.TemporaryDirectory(prefix="freeman-signature-") as temp:
        data, sig = Path(temp) / "manifest", Path(temp) / "signature"
        data.write_bytes(payload)
        sig.write_bytes(signature)
        launcher = root / EXE_NAME
        result = subprocess.run([str(launcher), "--verify-update", str(data), str(sig)], timeout=20,
                                creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        if result.returncode != 0:
            raise ValueError("更新签名验证失败。")
    entry = json.loads(payload)
    if entry["format"] != 1 or entry["application"] != "Freeman Mark Cleaner":
        raise ValueError("更新清单不适用于此软件。")
    version_key(entry["version"])
    size, digest = entry["size"], entry["sha256"]
    if type(size) is not int or not 0 < size <= MAX_PACKAGE or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("更新包的大小或校验值无效。")
    if not isinstance(entry["notes"], str):
        raise ValueError("更新说明格式无效。")
    return Update(entry["version"], https(entry["url"]), size, digest, entry["notes"], envelope)


def check_update():
    if RELEASE_ROOT is None:
        raise ValueError("此功能用于 EXE 发布版。")
    config = json.loads((RELEASE_ROOT / "update-settings.json").read_text(encoding="utf-8"))
    url = config.get("manifest_url")
    if not url:
        raise ValueError("发布版尚未配置更新地址。")
    with open_update(url) as response:
        https(response.geturl())
        envelope = response.read(MAX_MANIFEST + 1)
    if len(envelope) > MAX_MANIFEST:
        raise ValueError("更新清单超过允许的大小。")
    update = verified_update(envelope, RELEASE_ROOT)
    return update if version_key(update.version) > version_key(APP_VERSION) else None


def download(update, progress, cancel):
    pending = RELEASE_ROOT / ".updates"
    pending.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="download-", dir=pending))
    total = 0
    digest = hashlib.sha256()
    done = False
    try:
        progress(0, update.size)
        with open_update(update.url) as response, (work / "program.zip").open("wb") as out:
            https(response.geturl())
            while not cancel.is_set():
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > update.size:
                    raise ValueError("下载大小超过签名清单标记的大小。")
                out.write(chunk)
                digest.update(chunk)
                progress(total, update.size)
        if cancel.is_set():
            raise DownloadCancelled()
        if total != update.size or digest.hexdigest() != update.digest:
            raise ValueError("更新包完整性校验失败。")
        (work / "manifest.json").write_bytes(update.envelope)
        done = True
        return work
    finally:
        if not done:
            shutil.rmtree(work, ignore_errors=True)


def start_install(work):
    subprocess.Popen([
        sys.executable, "-E", "-B", "-c",
        "import sys; sys.path.insert(0,sys.argv[1]); import updates; updates.run_install(sys.argv[2],int(sys.argv[3]))",
        str(APP_DIR), str(work), str(os.getpid()),
    ], cwd=RELEASE_ROOT, creationflags=subprocess.CREATE_NO_WINDOW)


def extract_package(package, target, version):
    seen = set()
    with ZipFile(package) as archive:
        entries = archive.infolist()
        if len(entries) > 300 or sum(e.file_size for e in entries) > MAX_PACKAGE * 2:
            raise ValueError("解压后的更新包超过允许的大小。")
        for entry in entries:
            path = PurePosixPath(entry.filename)
            parts = path.parts
            allowed = (len(parts) == 1 and (path.suffix == ".pyd" or path.name == "version.txt")
                       or len(parts) == 2 and parts[0] == "assets" and path.suffix in {".png", ".ico"})
            if (not allowed or entry.filename != path.as_posix() or entry.is_dir()
                    or any(not NAME.fullmatch(part) or part in {".", ".."} or part.endswith(".")
                           or part.split(".")[0].lower() in {"con", "aux", "nul", "prn"}
                           or re.fullmatch(r"(?:com|lpt)[1-9]", part.split(".")[0], re.I) for part in parts)
                    or entry.filename.casefold() in seen or not parts):
                raise ValueError("更新包包含无效的文件路径。")
            seen.add(entry.filename.casefold())
            output = target.joinpath(*parts)
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as incoming, output.open("xb") as out:
                shutil.copyfileobj(incoming, out)
    if ((target / "version.txt").read_text(encoding="ascii").strip() != version
            or not any(target.glob("portable_launcher*.pyd"))):
        raise ValueError("更新包缺少程序模块或版本不匹配。")


def wait_for_app_exit(pid):
    api = ct.windll.kernel32
    api.OpenProcess.restype = ct.c_void_p
    api.WaitForSingleObject.argtypes = (ct.c_void_p, ct.c_uint)
    api.CloseHandle.argtypes = (ct.c_void_p,)
    handle = api.OpenProcess(0x100000, False, pid)
    if not handle:
        if api.GetLastError() == 87:  # old process has already exited
            return
        raise ct.WinError()
    try:
        if api.WaitForSingleObject(handle, 30000) != 0:
            raise RuntimeError("等待原程序退出超时。")
    finally:
        api.CloseHandle(handle)


def write_version(version):
    marker = RELEASE_ROOT / "current-version.txt"
    staging = marker.with_suffix(".pending")
    staging.write_text(version + "\n", encoding="ascii")
    os.replace(staging, marker)


def launch(ready=None):
    env = os.environ.copy()
    env.pop("FREEMAN_UPDATE_READY", None)
    if ready is not None:
        env["FREEMAN_UPDATE_READY"] = str(ready)
    return subprocess.Popen([str(RELEASE_ROOT / EXE_NAME)], cwd=RELEASE_ROOT, env=env,
                            creationflags=subprocess.CREATE_NO_WINDOW)


def apply_install(work, pid):
    update = verified_update((work / "manifest.json").read_bytes(), RELEASE_ROOT)
    package = work / "program.zip"
    with package.open("rb") as stream:
        if package.stat().st_size != update.size or hashlib.file_digest(stream, "sha256").hexdigest() != update.digest:
            raise ValueError("安装前的更新包校验失败。")
    current = (RELEASE_ROOT / "current-version.txt").read_text(encoding="ascii").strip()
    if current != APP_VERSION or version_key(update.version) <= version_key(current):
        raise ValueError("当前版本已经变化，请重新检查更新。")

    stage = work / "program"
    stage.mkdir()
    extract_package(package, stage, update.version)
    target = RELEASE_ROOT / "versions" / update.version
    wait_for_app_exit(pid)
    stage.rename(target)
    try:
        write_version(update.version)
        ready = work / "ready"
        process = launch(ready)
        deadline = time.monotonic() + 50
        while time.monotonic() < deadline:
            if ready.is_file():
                return
            if process.poll() not in (None, 0):
                break
            time.sleep(0.2)
        raise RuntimeError("新版未能确认启动，已恢复上一版本。")
    except Exception:
        write_version(current)
        shutil.rmtree(target, ignore_errors=True)
        raise


def run_install(folder, pid):
    work = Path(folder).resolve()
    if RELEASE_ROOT is None or work.parent != (RELEASE_ROOT / ".updates").resolve() or not work.name.startswith("download-"):
        return
    try:
        with (work.parent / "install.lock").open("a+b") as lock:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            apply_install(work, pid)
    except Exception as error:
        ct.windll.user32.MessageBoxW(None, str(error), "软件更新失败", 0x10)
        try:
            wait_for_app_exit(pid)
            launch()
        except (OSError, RuntimeError):
            pass
    finally:
        shutil.rmtree(work, ignore_errors=True)

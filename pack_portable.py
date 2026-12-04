import argparse
import fnmatch
import hashlib
import os
from pathlib import Path
import shutil
import sys
from zipfile import ZIP_DEFLATED, ZipFile

from release_paths import APP_DISPLAY_VERSION


ROOT = Path(__file__).resolve().parent
NAME = f"Freeman-Mark-Cleaner-{APP_DISPLAY_VERSION.replace(' ', '-')}-Windows-x64"
APP_FILES = ("app.py", "ui.py", "timeline.py", "thumbnails.py", "playback.py", "video.py",
             "portable_launcher.py", "release_paths.py", "lama_runtime.py", "updates.py", "update_ui.py",
             "Start-Freeman.cmd", "README.md")
APP_ASSETS = ("freeman-mark-cleaner-3d.ico", "freeman-mark-cleaner-3d.png", "export-confetti-3d.png",
              "main-window-0.2.png")
PYTHON_FILES = ("python.exe", "pythonw.exe", "python3.dll", "python314.dll",
                "LICENSE.txt")
MSVC_FILES = ("concrt140.dll", "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll",
              "msvcp140_atomic_wait.dll", "msvcp140_codecvt_ids.dll", "vcomp140.dll",
              "vcruntime140.dll", "vcruntime140_1.dll", "vcruntime140_threads.dll")


def copy_runtime(source, destination):
    config = dict(line.split(" = ", 1) for line in (source / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
                  if " = " in line)
    if config["version"] != ".".join(map(str, sys.version_info[:3])):
        raise RuntimeError(f"Python version mismatch in {source}")
    base = Path(config["home"])
    print(f"Copying {source.name}", flush=True)
    destination.mkdir()
    for name in PYTHON_FILES:
        shutil.copy2(base / name, destination / name)
    system = Path(os.environ["SystemRoot"]) / "System32"
    for name in MSVC_FILES:
        shutil.copy2(system / name, destination / name)
    for name in ("DLLs", "Lib", "tcl"):
        shutil.copytree(base / name, destination / name,
                        ignore=shutil.ignore_patterns("__pycache__", "site-packages") if name == "Lib" else None)
    unneeded = ("__pycache__", "*.whl", "pip", "pip-*.dist-info", "openvino", "openvino.libs", "openvino-*.dist-info",
                "openvino_telemetry", "openvino_telemetry-*.dist-info")

    def ignore_packages(directory, names):
        if Path(directory) == source / "Lib" / "site-packages":
            return [name for name in names if any(fnmatch.fnmatchcase(name, pattern) for pattern in unneeded)]
        return ["__pycache__"] if "__pycache__" in names else []

    shutil.copytree(source / "Lib" / "site-packages", destination / "Lib" / "site-packages", ignore=ignore_packages)
    if (source / "Library").is_dir():
        shutil.copytree(source / "Library", destination / "Library")
    (destination / "python314._pth").write_text("DLLs\nLib\nLib/site-packages\n", encoding="ascii")


def assemble(package):
    package.mkdir(parents=True)
    for name in APP_FILES:
        shutil.copy2(ROOT / name, package / name)
    assets = package / "assets"
    assets.mkdir()
    for name in APP_ASSETS:
        shutil.copy2(ROOT / "assets" / name, assets / name)

    source = ROOT / ".phase02"
    runtime = package / source.name
    runtime.mkdir()
    for name in ("venv", "venv-cuda"):
        copy_runtime(source / name, runtime / name)

    ffmpeg = next((source / "ffmpeg").glob("*/bin/ffmpeg.exe")).parent.parent
    ffmpeg_dst = runtime / "ffmpeg" / ffmpeg.name
    (ffmpeg_dst / "bin").mkdir(parents=True)
    for name in ("bin/ffmpeg.exe", "bin/ffprobe.exe", "LICENSE", "README.txt"):
        shutil.copy2(ffmpeg / name, ffmpeg_dst / name)

    probe = source / "lama-probe"
    probe_dst = runtime / "lama-probe"
    weights = Path("assets/big-lama/models/best.ckpt")
    (probe_dst / weights.parent).mkdir(parents=True)
    shutil.copy2(probe / weights, probe_dst / weights)
    shutil.copy2(probe / "benchmark.py", probe_dst / "benchmark.py")
    upstream = probe / "assets" / "upstream"
    upstream_dst = probe_dst / "assets" / "upstream"
    shutil.copytree(upstream / "saicinpainting", upstream_dst / "saicinpainting",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(upstream / "LICENSE", upstream_dst / "LICENSE")


def archive(package):
    destination = package.with_name(f"{package.name}.zip")
    if not (package / "Start-Freeman.cmd").is_file():
        raise FileNotFoundError(f"Portable package was not assembled: {package}")
    if destination.exists():
        raise FileExistsError(destination)
    partial = destination.with_name(destination.name + ".part")
    print(f"Compressing {destination.name}", flush=True)
    with ZipFile(partial, "x", compression=ZIP_DEFLATED, compresslevel=1, allowZip64=True) as output:
        for path in sorted(package.rglob("*")):
            if path.is_file() and path.name not in {"freeman-processor.txt", "startup-error.log"}:
                output.write(path, path.relative_to(package.parent).as_posix())
    with partial.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    partial.replace(destination)
    destination.with_suffix(".zip.sha256").write_text(f"{digest}  {destination.name}\n", encoding="ascii")
    print(f"{destination}\n{digest}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Assemble and archive the Windows x64 portable distribution.")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--archive-only", action="store_true")
    options = parser.parse_args()
    package = options.output.resolve() / NAME
    if not options.archive_only:
        assemble(package)
    else:
        archive(package)


if __name__ == "__main__":
    main()

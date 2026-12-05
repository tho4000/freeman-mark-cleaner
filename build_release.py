import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

from release_paths import APP_DISPLAY_VERSION, APP_VERSION, EXE_NAME


ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / ".phase02/release-build-tools"
CSC = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
ASSETS = ("freeman-mark-cleaner-3d.ico", "freeman-mark-cleaner-3d.png", "export-confetti-3d.png")
MODULES = ("app", "ui", "timeline", "thumbnails", "playback", "video", "lama_runtime", "portable_launcher",
           "release_paths", "updates", "update_ui")


def run(args, **kwargs):
    subprocess.run([str(a) for a in args], check=True, **kwargs)


def build_modules(package, temporary):
    clang = next(iter(sorted(TOOLS.glob("llvm-mingw-*/bin/clang.exe"))), None)
    if clang is None:
        raise FileNotFoundError("缺少项目内的 LLVM-MinGW 编译器，请参考 README。")
    base = Path(sys.base_prefix)
    include = base / "include"
    python_lib = base / "libs" / f"python{sys.version_info.major}{sys.version_info.minor}.lib"

    def build(name):
        generated = temporary / f"{name}.c"
        source = temporary / f"{name}.py"
        shutil.copy2(ROOT / source.name, source)
        run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0,sys.argv.pop(1)); "
             "from Cython.Compiler.Main import setuptools_main; setuptools_main()", TOOLS,
             "-3", "-X", "annotation_typing=False", "-o", generated, source.name], cwd=temporary)
        output = package / (name + sysconfig.get_config_var("EXT_SUFFIX"))
        run([clang, "--target=x86_64-w64-mingw32", "-shared", "-O2", "-s", "-DPy_NO_LINK_LIB",
             "-I", include, generated, python_lib, "-o", output], cwd=temporary)
        print(f"Compiled {output.name}", flush=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(build, MODULES))


def build_launcher(destination, public_key, temporary, release_version):
    xml = ElementTree.parse(public_key).getroot()
    if xml.tag != "RSAKeyValue" or {child.tag for child in xml} != {"Modulus", "Exponent"}:
        raise ValueError("启动器只接受 RSA 公钥，不能使用签名私钥。")
    if len(base64.b64decode(xml.findtext("Modulus"), validate=True)) < 256:
        raise ValueError("请使用至少 2048 位的 RSA 公钥。")
    info = temporary / "AssemblyInfo.cs"
    build_version = ".".join((release_version.split(".") + ["0", "0"])[:4])
    info.write_text(f'''using System.Reflection;
[assembly: AssemblyTitle("Freeman Mark Cleaner")]
[assembly: AssemblyProduct("Freeman Mark Cleaner")]
[assembly: AssemblyVersion("{build_version}")]
''', encoding="utf-8")
    run([CSC, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/reference:System.Windows.Forms.dll",
         f"/out:{destination}", f"/win32icon:{ROOT / 'assets' / ASSETS[0]}",
         f"/resource:{public_key},Freeman.UpdateKey.xml", ROOT / "release/Launcher.cs", info])


def build_ui_runtime(destination):
    from importlib.metadata import distribution

    base = Path(sys.base_prefix)
    python = f"python{sys.version_info.major}{sys.version_info.minor}"
    destination.mkdir()
    for filename in ("pythonw.exe", "python3.dll", f"{python}.dll", "vcruntime140.dll",
                     "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copy2(base / filename, destination)
    shutil.copytree(base / "DLLs", destination / "DLLs",
                    ignore=shutil.ignore_patterns("_test*.pyd", "*.ico", "*.cat"))
    shutil.copytree(base / "Lib", destination / "Lib", ignore=shutil.ignore_patterns(
        "__pycache__", "site-packages", "test", "ensurepip", "idlelib", "turtledemo"))
    shutil.copytree(base / "tcl", destination / "tcl",
                    ignore=shutil.ignore_patterns("*.lib", "nmake"))
    (destination / f"{python}._pth").write_text("Lib\nDLLs\nLib/site-packages\n", encoding="ascii")
    site_packages = destination / "Lib/site-packages"
    pillow = distribution("Pillow")
    for entry in pillow.files:
        if entry.parts[0] == "PIL" or entry.parts[0].lower().startswith("pillow"):
            if entry.suffix != ".pyc":
                target = site_packages / entry
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(pillow.locate_file(entry), target)


def build(output, version, public_key, feed):
    output.mkdir(parents=True, exist_ok=True)
    label = APP_DISPLAY_VERSION.replace(" ", "-") if version == APP_VERSION else version
    name = f"Freeman-Mark-Cleaner-{label}-Windows-x64"
    root = output / name
    update = output / f"Freeman-Mark-Cleaner-{label}-update.zip"
    release = output / f"{name}.zip"
    if any(path.exists() for path in (root, update, release)):
        raise FileExistsError(f"发布输出已存在：{name}")
    with TemporaryDirectory(prefix="freeman-build-") as work:
        temporary = Path(work)
        staging = temporary / name
        program = staging / "versions" / version
        assets = program / "assets"
        assets.mkdir(parents=True)
        for asset in ASSETS:
            shutil.copy2(ROOT / "assets" / asset, assets / asset)
        (program / "version.txt").write_text(version + "\n", encoding="ascii")
        build_modules(program, temporary)
        build_launcher(staging / EXE_NAME, public_key, temporary, version)
        build_ui_runtime(staging / "ui-runtime")
        (staging / "current-version.txt").write_text(version + "\n", encoding="ascii")
        (staging / "update-settings.json").write_text(json.dumps({"manifest_url": feed}, indent=2)+"\n",
                                                     encoding="utf-8")
        shutil.copy2(ROOT / "release/使用说明.txt", staging)
        for source, artifact in ((program, update), (staging, release)):
            temporary_zip = temporary / artifact.name
            with ZipFile(temporary_zip, "x", ZIP_DEFLATED, compresslevel=6) as archive:
                for path in sorted(source.rglob("*")):
                    if path.is_file():
                        archive.write(path, path.relative_to(source).as_posix())
            shutil.move(temporary_zip, artifact)
        shutil.move(staging, root)
    print(root, update, release, sep="\n", flush=True)


def url(value):
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise argparse.ArgumentTypeError("发布地址须使用 HTTPS。")
    return value


def version(value):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,2}", value) or len(value) > 24:
        raise argparse.ArgumentTypeError("版本号格式应为 0.21 或 0.21.1。")
    return value


def sign(package, output, key, release_version, address, notes):
    with ZipFile(package) as archive:
        if archive.read("version.txt").decode("ascii").strip() != release_version:
            raise ValueError("包内版本号与签名发布版本不一致。")
    with package.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    fields = {"format": 1, "application": "Freeman Mark Cleaner", "version": release_version,
              "url": address, "size": package.stat().st_size, "sha256": digest, "notes": notes}
    data = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with TemporaryDirectory() as temp:
        payload, signature = Path(temp) / "manifest", Path(temp) / "signature"
        payload.write_bytes(data)
        run_signer("sign", key, payload, signature)
        result = {"payload": base64.b64encode(data).decode("ascii"),
                  "signature": base64.b64encode(signature.read_bytes()).decode("ascii")}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")


def run_signer(*args):
    with TemporaryDirectory() as temp:
        exe = Path(temp) / "SignUpdate.exe"
        run([CSC, "/nologo", "/reference:System.Security.dll", f"/out:{exe}", ROOT / "release/SignUpdate.cs"])
        run([exe, *args])


def main():
    parser = argparse.ArgumentParser(description="Build or sign a lightweight Freeman Windows EXE release.")
    commands = parser.add_subparsers(dest="command", required=True)
    assemble = commands.add_parser("build")
    assemble.add_argument("--output", type=Path, default=ROOT / "dist/exe")
    assemble.add_argument("--public-key", type=Path, required=True)
    assemble.add_argument("--feed", type=url)
    assemble.add_argument("--version", type=version, default=APP_VERSION)
    signing = commands.add_parser("sign")
    signing.add_argument("--package", type=Path, required=True)
    signing.add_argument("--output", type=Path, required=True)
    signing.add_argument("--key", type=Path, required=True)
    signing.add_argument("--version", type=version, default=APP_VERSION)
    signing.add_argument("--url", type=url, required=True)
    signing.add_argument("--notes", required=True)
    keys = commands.add_parser("create-key")
    keys.add_argument("--key", type=Path, required=True)
    keys.add_argument("--public-key", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build":
        build(args.output.resolve(), args.version, args.public_key.resolve(), args.feed)
    elif args.command == "sign":
        sign(args.package.resolve(), args.output.resolve(), args.key.resolve(), args.version, args.url, args.notes)
    else:
        run_signer("create", args.key.resolve(), args.public_key.resolve())


if __name__ == "__main__":
    main()

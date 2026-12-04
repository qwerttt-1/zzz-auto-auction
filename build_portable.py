"""Build an offline Windows x64 package from the current CPython installation."""
from importlib.metadata import distribution
from pathlib import Path
import platform
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
NAME = "绝区零自动竞拍"
PREFIX = Path(sys.base_prefix)


def build():
    if sys.platform != "win32" or platform.machine().lower() != "amd64" or sys.version_info[:2] != (3, 13):
        raise SystemExit("请用 Windows x64 CPython 3.13 构建")
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as work:
        archive = Path(work) / (NAME + "-win-x64.zip")
        with ZipFile(archive, "w", ZIP_DEFLATED, compresslevel=5) as z:
            def add(path, relative):
                z.write(path, f"{NAME}/{relative}")

            for file in ("auction.py", "overlay.py", "settlement.py", "启动拍卖.cmd", "README.md"):
                add(ROOT / file, file)
            for path in sorted((ROOT / "templates").glob("*.png")):
                add(path, "templates/" + path.name)
            for file in ("python.exe", "python3.dll", "python313.dll", "LICENSE.txt",
                         "vcruntime140.dll", "vcruntime140_1.dll"):
                add(PREFIX / file, "runtime/" + file)
            # Isolate imports from system Python, PYTHONPATH and user site-packages.
            z.writestr(f"{NAME}/runtime/python313._pth",
                       "python313.zip\nDLLs\npackages\n..\n")
            stdlib = Path(work) / "python313.zip"
            with ZipFile(stdlib, "w") as lib:
                for path in sorted((PREFIX / "Lib").rglob("*.py")):
                    rel = path.relative_to(PREFIX / "Lib")
                    if rel.parts[0].removesuffix(".py") in sys.stdlib_module_names:
                        lib.write(path, rel.as_posix())
            add(stdlib, "runtime/python313.zip")
            for path in sorted((PREFIX / "DLLs").iterdir()):
                if path.suffix.lower() in {".pyd", ".dll"} and not path.name.startswith("_test"):
                    add(path, "runtime/DLLs/" + path.name)
            for name, roots in (("numpy", {"numpy", "numpy.libs"}), ("scipy", {"scipy", "scipy.libs"}),
                                ("Pillow", {"PIL", "pillow.libs"})):
                dist = distribution(name)
                for rel in dist.files or ():
                    if (rel.parts[0] in roots or rel.parts[0].endswith(".dist-info")) and rel.suffix != ".pyc":
                        add(dist.locate_file(rel), "runtime/packages/" + rel.as_posix())
        target = output / archive.name
        archive.replace(target)
    print(target)


if __name__ == "__main__":
    build()

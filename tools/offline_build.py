"""离线构建并校验 Python 模块，不执行应用入口，不操作安装目录或发布渠道。"""
from io import BytesIO
from pathlib import Path
import py_compile
import tabnanny
from tempfile import TemporaryDirectory
import tokenize
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ("main.py", "main_debug.py", "web_main.py", "web_main_debug.py")
PACKAGES = ("src", "apmap/bsm")
REQUIRED = (*ENTRY, "src/config.py", "src/tasks/KiboRouteTask.py", "src/ui/HomeTab.py", "apmap/app.py")


def sources(root):
    yield from map(Path, (*ENTRY, "apmap/app.py"))
    for folder in (*PACKAGES, "tests", "tools"):
        for file in sorted((root / folder).rglob("*.py")):
            yield file.relative_to(root)


def check_source(file):
    raw = file.read_bytes()
    try:
        tabnanny.process_tokens(tokenize.tokenize(BytesIO(raw).readline))
    except tabnanny.NannyNag as error:
        raise ValueError(f"{file} 第 {error.get_lineno()} 行缩进不一致") from error
    compile(raw, str(file), "exec")


def build(root=ROOT):
    entries = (root / "deploy.txt").read_text(encoding="utf8").splitlines()
    if any(Path(name).parts[0] not in entries for name in REQUIRED):
        raise ValueError("部署清单缺少应用入口")
    if not all((root / name).is_file() for name in REQUIRED):
        raise ValueError("缺少必要的源码")
    seen = set()
    modules = set()
    with TemporaryDirectory() as temp:
        bundle = Path(temp) / "offline.zip"
        with ZipFile(bundle, "w") as package:
            for path in sources(root):
                key = path.as_posix().casefold()
                if key in seen or not (root / path).resolve().is_relative_to(root.resolve()):
                    raise ValueError(f"文件名重复或越界 {path}")
                seen.add(key)
                check_source(root / path)
                if path.parts[0] in ("tools", "tests"):
                    continue
                name = path.with_suffix(".pyc").as_posix()
                output = Path(temp) / name
                output.parent.mkdir(parents=True, exist_ok=True)
                py_compile.compile(str(root / path), str(output), path.as_posix(), doraise=True,
                                   invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
                package.write(output, name)
                modules.add(name)
        with ZipFile(bundle) as archive:
            if archive.testzip() or set(archive.namelist()) != modules:
                raise ValueError("离线字节码归档不完整")
    return len(seen), len(modules)


if __name__ == "__main__":
    files, count = build()
    print(f"语法和缩进检查 {files} 个文件，离线构建并核验 {count} 个模块。")

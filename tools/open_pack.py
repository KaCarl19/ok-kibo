"""解开「帮助 → 打包」打出来的那张图（p_help.pack）：图后面接着一个 zip。

.venv/Scripts/python.exe -X utf8 tools/open_pack.py 图片 目标文件夹

图是别人发来的，里面的东西不能信：名字带盘符、从根开始、往上一层走的不解；解开以后太大的，整个不解。
"""
from pathlib import Path
import sys
import zipfile

MOST = 1 << 30                          # 解开以后一共最多这么大。一天的日志到不了


class TooBig(ValueError):
    """里面的东西解开会太大，一个都没解。"""


def _outside(name: str) -> bool:
    name = name.replace("\\", "/")
    return name.startswith("/") or ":" in name or any(part and not part.strip(" .") for part in name.split("/"))


def unpack(path: Path, to: Path) -> tuple[int, list[str], list[tuple[str, Exception]]]:
    """返回 (解出几个文件, 名字不对没解的, 想解没解出来的和为什么)。"""
    refused, failed, done = [], [], 0
    with zipfile.ZipFile(path) as pack:
        size = sum(one.file_size for one in pack.infolist())      # 写小了骗不过去：zipfile 最多只解出写着的那么多
        if size > MOST:
            raise TooBig(f"{size / (1 << 30):.1f} GB")
        for one in pack.infolist():
            if _outside(one.filename):
                refused.append(one.filename)
                continue
            try:
                pack.extract(one, to)
            except Exception as error:                            # 坏法太多，一个坏了不耽误别的
                failed.append((one.filename, error))
                continue
            done += not one.is_dir()
    return done, refused, failed


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    path, to = map(Path, sys.argv[1:])
    try:
        done, refused, failed = unpack(path, to)
    except zipfile.BadZipFile:
        print("这张图后面没有东西：多半是截图，或者发的时候没勾「原图」。请对方重新发一次。")
        return 1
    except TooBig as error:
        print(f"没解：解开以后有 {error}，日志不会有这么大，可能是有人故意塞的。")
        return 1
    except OSError as error:
        print(f"打不开这张图：{error}")
        return 1
    print(f"解出 {done} 个文件，在 {to.resolve()}")
    for name in refused:
        print(f"没解，名字想写到别处去：{name!r}")
    for name, error in failed:
        print(f"有一个没解出来：{name!r}，{error}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

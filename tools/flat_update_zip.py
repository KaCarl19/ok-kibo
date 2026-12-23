"""把正式版的更新包改成老便携包认得的样子，打包机上用。只动 pyappify_dist 里的更新包和它的 update.json，不联网。

便携包里的更新程序（pyappify 1.0.24）要文件直接放在压缩包最外层；打包工具从 2026-12-09 起在外面多套了 ok-kibo/data/apps/ok-kibo/ 这一层，
1.0.8 的便携包下载完 340 MB 才说「The update package has no pyappify-package.json」，升不上去。这里把那一层去掉，大小和校验值跟着改。
哪天软件里的 pyappify 升到 1.0.28 以后（它反过来只认套了一层的），老用户和新用户要的就不是同一种包了，那时要重新想。
"""
import hashlib
import json
from pathlib import Path
import sys
import zipfile


def flatten(index_file, app="ok-kibo"):
    index_file, top = Path(index_file), f"{app}/data/apps/{app}/"
    index = json.loads(index_file.read_text(encoding="utf-8"))
    full = index_file.with_name(index["full"]["file"])
    flat, kept = full.with_name(full.name + ".flat"), set()
    with zipfile.ZipFile(full) as old, zipfile.ZipFile(flat, "w") as new:
        for item in old.infolist():
            if item.is_dir() or not item.filename.startswith(top):          # 外面的 ok-kibo.cmd 不归更新管
                continue
            name = item.filename[len(top):]
            if name == "app.json":                                          # 记着装的是哪一套设置，是用户那份的；包里有它，更新程序整个不收
                continue
            kept.add(name)
            new.writestr(zipfile.ZipInfo(name, item.date_time), old.read(item), item.compress_type, 9)
        listed = set(json.loads(old.read(top + "pyappify-package.json"))["files"])
    if not listed or listed - kept:
        raise ValueError(f"更新包里少了文件：{sorted(listed - kept)[:5]}")
    flat.replace(full)
    with full.open("rb") as data:
        index["full"].update(size=full.stat().st_size, sha256=hashlib.file_digest(data, "sha256").hexdigest())
    index_file.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    for path in sys.argv[1:]:
        flatten(path)
        print("改好了", path)

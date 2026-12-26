"""便携版只下改过的部分：照前几个公开版本各做一份增量更新包，记进 update.json 的 deltas。打包机上用，排在 flat_update_zip.py 后面。

软件里的更新程序本来就认增量包（pyappify.package_update）：有从自己这一版来的就先下它，对不上（用户改过、少了文件）再下整包。以前没人做，每次都下 400 MB。
旧版只要它的清单 pyappify-package.json（每个文件多大、校验值多少），从公开的整包里只取那一小段，不整个下。
哪个旧版取不到、做不成就跳过它：没有增量包，大家照旧下整包，不能因此拦住发布。

用法：python tools/delta_update_zip.py pyappify_dist/ok-kibo-win32-China-update.json …
"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import urllib.parse
import urllib.request
import zipfile

REPO, MOST = "KaCarl19/ok-kibo", 3
PACKAGE, CHANGES = "pyappify-package.json", "changes.json"


def make(index_file, old: dict):
    """old 是旧版的清单。做出从它升上来的那一份，记进 index_file，返回做好的文件；省不下一半的不做，返回 None。"""
    index_file = Path(index_file)
    index = json.loads(index_file.read_text(encoding="utf-8"))
    full, before, was = index_file.with_name(index["full"]["file"]), old["version"], old["files"]
    if not was or before == index["version"]:
        raise ValueError("旧版的清单不对")
    delta = full.with_name(full.name.replace(f"-full-{index['version']}", f"-update-{index['version']}-from-{before}"))
    if delta == full:
        raise ValueError(f"认不得整包的名字：{full.name}")
    part = delta.with_name(delta.name + ".part")
    try:
        with zipfile.ZipFile(full) as whole, zipfile.ZipFile(part, "w") as new:
            now = json.loads(whole.read(PACKAGE).decode("utf-8-sig"))["files"]
            changes = {"added": sorted(now.keys() - was.keys()), "modified": sorted(name for name in now.keys() & was.keys() if now[name]["sha256"] != was[name]["sha256"]),
                       "deleted": sorted(was.keys() - now.keys()), "added_dir": [], "deleted_dir": []}
            new.writestr(CHANGES, json.dumps(changes, ensure_ascii=False), zipfile.ZIP_DEFLATED)
            for name in dict.fromkeys((*changes["added"], *changes["modified"], PACKAGE)):
                item = whole.getinfo(name)
                new.writestr(zipfile.ZipInfo(name, item.date_time), whole.read(item), item.compress_type, 9)
        if part.stat().st_size > full.stat().st_size / 2:
            return None
        part.replace(delta)
    finally:
        part.unlink(missing_ok=True)
    with delta.open("rb") as data:
        entry = {"from": before, "file": delta.name, "size": delta.stat().st_size, "sha256": hashlib.file_digest(data, "sha256").hexdigest()}
    index["deltas"] = [*(one for one in index.get("deltas") or [] if one["from"] != before), entry]
    index_file.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return delta


class Remote(io.RawIOBase):
    """网上的一个文件，看哪一段取哪一段。zipfile 拿它当本地文件读：先看末尾的目录，再取要的那一个。"""

    def __init__(self, url, size, get):
        self.url, self.size, self.get, self.at = url, size, get, 0

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.at

    def seek(self, offset, whence=0):
        self.at = offset + (0, self.at, self.size)[whence]
        return self.at

    def readinto(self, room):
        end = min(self.at + len(room), self.size)
        if end <= self.at:
            return 0
        data = self.get(self.url, {"Range": f"bytes={self.at}-{end - 1}"})
        if len(data) != end - self.at:                  # 不认这种取法的，会把 400 MB 整个给过来
            raise OSError("没有只给那一段")
        room[:len(data)] = data
        self.at = end
        return len(data)


def fetch(url, headers=None, most=64 << 20):
    request = urllib.request.Request(url, headers={"User-Agent": "ok-kibo", **(headers or {})})
    with urllib.request.urlopen(request, timeout=60) as reply:
        return reply.read(most)


def released(version, get=fetch):
    """version 以前最近几个公开的正式版，新的在前。"""
    key = lambda tag: tuple(map(int, tag[1:].split(".")))
    token = os.environ.get("GH_TOKEN")
    rows = json.loads(get(f"https://api.github.com/repos/{REPO}/releases?per_page=30", {"Authorization": f"Bearer {token}"} if token else {}))
    tags = [row["tag_name"] for row in rows if not row["draft"] and not row["prerelease"] and re.fullmatch(r"v\d+\.\d+\.\d+", row["tag_name"])]
    return sorted((tag for tag in tags if key(tag) < key(version)), key=key, reverse=True)[:MOST]


def old_manifest(version, index_name, get=fetch):
    """公开的那一版的清单。"""
    base = f"https://github.com/{REPO}/releases/download/{version}/"
    full = json.loads(get(base + index_name, {}))["full"]
    with zipfile.ZipFile(io.BufferedReader(Remote(base + urllib.parse.quote(full["file"]), full["size"], get), 1 << 20)) as whole:
        name = min((name for name in whole.namelist() if name.rpartition("/")[2] == PACKAGE), key=len)      # 1.0.8 以前外面多套了一层
        return json.loads(whole.read(name).decode("utf-8-sig"))


def main(paths, get=fetch):
    for path in map(Path, paths):
        try:
            olds = released(json.loads(path.read_text(encoding="utf-8"))["version"], get)
        except Exception as error:
            print("没问到公开过哪几版，这次只有整包：", path.name, type(error).__name__, error)
            continue
        for version in olds:
            try:
                made = make(path, old_manifest(version, path.name, get))
                print(f"从 {version} 升：", f"{made.name} {made.stat().st_size / (1 << 20):.1f} MB" if made else "改得太多，不做")
            except Exception as error:
                print(f"从 {version} 升的没做成，它照旧下整包：", type(error).__name__, error)


if __name__ == "__main__":
    main(sys.argv[1:])

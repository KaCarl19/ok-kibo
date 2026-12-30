"""把正式版的更新包改成老便携包认得的样子，打包机上用。只动 pyappify_dist 里的更新包和它的 update.json，不联网。

便携包里的更新程序（pyappify 1.0.24）要文件直接放在压缩包最外层；打包工具从 2026-12-09 起在外面多套了 ok-kibo/data/apps/ok-kibo/ 这一层，
1.0.8 的便携包下载完 340 MB 才说「The update package has no pyappify-package.json」，升不上去。这里把那一层去掉，大小和校验值跟着改。
哪天软件里的 pyappify 升到 1.0.28 以后（它反过来只认套了一层的），老用户和新用户要的就不是同一种包了，那时要重新想。

给了 --repo（打包机上那一份更新库），再把这一版的 git 记录写进清单 pyappify-package.json 的 git 里：装安装版的靠它用同一个包更新，见 src/kibo/mirror_git.py。
记录里没有文件本身，文件都在包的 working 里。写以前先核对：包里的每个文件都要和更新库里的逐字节一样。
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile


def git_record(repo, version, read):
    """这一版的标签、提交、所有文件夹，照 git 里存的原样。read(路径) 给出包里那个文件，和更新库对不上的抛 ValueError。"""
    def git(*what, feed=None):
        return subprocess.run(["git", "-C", str(repo), *what], input=feed, check=True, capture_output=True).stdout

    tag, commit = (git("rev-parse", f"refs/tags/{version}{more}").decode().strip() for more in ("", "^{commit}"))
    rows = [(line.split(b"\t")[0].split(), line.split(b"\t", 1)[1].decode("utf-8")) for line in git("ls-tree", "-r", "-t", "-z", commit).split(b"\0") if line]
    for (mode, kind, name), path in rows:
        if kind == b"tree":
            continue
        if mode not in (b"100644", b"100755"):
            raise ValueError(f"更新库里有认不得的东西：{path}")
        data = read(path)
        if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != name.decode():
            raise ValueError(f"包里的和更新库里的不一样：{path}")
    names = dict.fromkeys((tag, commit, git("rev-parse", f"{commit}^{{tree}}").decode().strip(), *(name.decode() for (_mode, kind, name), _path in rows if kind == b"tree")))
    replies, objects = git("cat-file", "--batch", feed="\n".join(names).encode() + b"\n"), []
    for name in names:
        head, _, replies = replies.partition(b"\n")
        got, kind, size = head.split()
        if got.decode() != name:
            raise ValueError(f"更新库里少了 {name}")
        objects.append([kind.decode(), base64.b64encode(replies[:int(size)]).decode()])
        replies = replies[int(size) + 1:]
    return {"tag": tag, "commit": commit, "objects": objects}


def flatten(index_file, app="ok-kibo", repo=None):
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
            data = old.read(item)
            if repo and name == "pyappify-package.json":
                listed = json.loads(data.decode("utf-8-sig"))
                listed["git"] = git_record(repo, index["version"], lambda path: old.read(f"{top}working/{path}"))
                data = json.dumps(listed, ensure_ascii=False).encode("utf-8")
            new.writestr(zipfile.ZipInfo(name, item.date_time), data, item.compress_type, 9)
        listed = set(json.loads(old.read(top + "pyappify-package.json"))["files"])
    if not listed or listed - kept:
        raise ValueError(f"更新包里少了文件：{sorted(listed - kept)[:5]}")
    flat.replace(full)
    with full.open("rb") as data:
        index["full"].update(size=full.stat().st_size, sha256=hashlib.file_digest(data, "sha256").hexdigest())
    index_file.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", help="打包机上那一份更新库")
    parser.add_argument("index", nargs="+")
    asked = parser.parse_args()
    for path in asked.index:
        flatten(path, repo=asked.repo)
        print("改好了", path)

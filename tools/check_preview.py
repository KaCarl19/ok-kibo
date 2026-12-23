"""只读检查本地保存的 gh release view 元数据和 China/Global 最新索引。测试版放两个文件：安装程序和便携包。"""
import argparse
import json
from pathlib import Path
import re


def check(preview, latest, indexes, expected, stable):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", stable):
        raise ValueError("正式版基线格式错误")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-(alpha|beta)\.[1-9][0-9]*", expected):
        raise ValueError("测试版标签格式错误")
    if (preview.get("tagName") != expected or preview.get("isLatest") is not False
            or preview.get("isPrerelease") is not True or preview.get("isDraft") is not True):
        raise ValueError("测试版必须为非 Latest 预发布草稿")
    if (latest.get("tagName") != stable or latest.get("isLatest") is not True
            or latest.get("isPrerelease") is not False or latest.get("isDraft") is not False):
        raise ValueError("正式版 Latest 已改变")
    names = [a["name"] for a in preview["assets"]]
    profiles = ("China", "Global")
    if sorted(names) != [f"ok-kibo-portable-{expected[1:]}.7z", f"ok-kibo-setup-{expected[1:]}.exe"]:
        raise ValueError("测试版应该正好两个文件：对应版本的安装程序和便携包")
    stable_files = {a["name"] for a in latest["assets"]}
    for profile in profiles:
        index = indexes[profile]
        if index.get("version") not in (stable, stable[1:]):
            raise ValueError(f"{profile} 回退索引版本与正式版不符")
        full = index["full"]["file"]
        if full not in stable_files or not full.startswith(f"ok-kibo-win32-{profile}-full-"):
            raise ValueError(f"{profile} 全量包与正式版资产不符")
        for delta in index.get("deltas") or []:
            if delta["file"] not in stable_files or not delta["file"].startswith(f"ok-kibo-win32-{profile}-"):
                raise ValueError(f"{profile} 增量包与正式版资产不符")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("expected", "stable", "preview", "latest", "china", "global_index"):
        parser.add_argument(field)
    args = parser.parse_args()

    def read(path):
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))

    check(read(args.preview), read(args.latest),
          {"China": read(args.china), "Global": read(args.global_index)}, args.expected, args.stable)
    print("离线元数据检查通过，仍需验证包内容和实机表现")


if __name__ == "__main__":
    main()

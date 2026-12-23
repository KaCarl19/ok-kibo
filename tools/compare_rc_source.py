"""离线核对已封包候选、工作区与基线。输出补丁仅用于复核，不改索引。"""
import argparse
import difflib
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def git(*args, cwd=ROOT, data=None):
    return subprocess.check_output(["git", *args], cwd=cwd, input=data,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def normalized(name, raw):
    return raw.replace(b"\r\n", b"\n") if name.endswith((".py", ".html", ".js", ".md", ".json")) else raw


def restore_version(base, packaged, version):
    line = b'version = "dev"\n'
    if base.splitlines(True).count(line) != 1:
        raise ValueError("基线版本行不唯一")
    expected = b"".join(f'version = "{version}"\n'.encode() if s == line else s
                        for s in base.splitlines(True))
    if expected != packaged:
        raise ValueError("配置包含版本号之外的变化")
    return base


def patch_for(name, before, after):
    if before == after or not after.endswith(b"\n") or (before and not before.endswith(b"\n")):
        raise ValueError(f"无变化或不支持的行尾 {name}")
    return b"".join(difflib.diff_bytes(
        difflib.unified_diff, before.splitlines(True), after.splitlines(True),
        fromfile=("a/"+name).encode() if before else b"/dev/null",
        tofile=("b/"+name).encode()))


def audit(folder, manifest):
    base = manifest["base"]
    version = manifest["version"]
    if not re.fullmatch(r"[0-9a-f]{40}", base) or not re.fullmatch(r"[0-9.]+-rc\.[0-9]+", version):
        raise ValueError("基线或候选版号无效")
    if any(not re.fullmatch(r"tests/test_[a-zA-Z0-9_]+\.py", n) for n in manifest["tests"]):
        raise ValueError("测试文件路径无效")
    prefix = "ok-kibo-" + version
    deploy = git("show", base+":deploy.txt")
    if (ROOT/"deploy.txt").read_text(encoding="utf8") != deploy.decode():
        raise ValueError("部署清单已变化")
    roots = deploy.decode().splitlines()
    names = set(git("ls-tree", "-r", "--name-only", "-z", base, "--", *roots).decode().split("\0")) - {""}
    current = set(git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *roots).decode().split("\0")) - {""}
    if names != current or any(n.startswith(("apmap/data/", "apmap/logs/", "apmap/samples/", "apmap/config.json")) for n in names):
        raise ValueError("部署范围变化或含本机数据")
    changed = set(git("diff", "--name-only", "-z", base, "--", *roots).decode().split("\0")) - {""}
    if changed != set(manifest["included"]) | set(manifest["experimental"]):
        raise ValueError("工作区改动范围变化")
    before, after = {}, {}
    with (folder/(prefix+".zip")).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != manifest["sha256"]:
            raise ValueError("候选归档不匹配")
        with zipfile.ZipFile(stream) as z:
            for n in sorted(names):
                work = normalized(n, (ROOT/n).read_bytes())
                candidate = normalized(n, z.read(prefix+"/"+n))
                if n == "src/config.py":
                    candidate = restore_version(normalized(n, git("show", base+":"+n)), candidate, version)
                if n in manifest["experimental"]:
                    if hashlib.sha256(work).hexdigest() != manifest["experimental"][n]:
                        raise ValueError(f"采样代码之外出现未审查差异 {n}")
                elif work != candidate:
                    raise ValueError(f"工作区和候选包不一致 {n}")
                if n in changed:
                    old = normalized(n, git("show", base+":"+n))
                    if n in manifest["included"]:
                        before[n], after[n] = old, candidate
                    elif old != candidate:
                        raise ValueError(f"候选包混入实验内容 {n}")
    tracked = set(git("ls-tree", "-r", "--name-only", base, "--", "tests").decode().splitlines())
    for n in manifest["tests"]:
        before[n] = normalized(n, git("show", base+":"+n)) if n in tracked else b""
        after[n] = normalized(n, (folder/"source"/n).read_bytes())
        if after[n] != normalized(n, (ROOT/n).read_bytes()):
            raise ValueError(f"配套测试变化 {n}")
    patch = b"".join(patch_for(n, before[n], after[n]) for n in sorted(after))
    with tempfile.TemporaryDirectory() as tmp:
        for n, raw in before.items():
            path = Path(tmp)/n
            path.parent.mkdir(parents=True, exist_ok=True)
            if raw:
                path.write_bytes(raw)
        git("apply", "--no-index", "--whitespace=nowarn", "-", cwd=tmp, data=patch)
        if any(normalized(n, (Path(tmp)/n).read_bytes()) != target for n, target in after.items()):
            raise ValueError("补丁复原结果不一致")
    return len(names), patch


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    path = parser.parse_args().manifest.resolve()
    count, patch = audit(path.parent, json.loads(path.read_text(encoding="utf-8-sig")))
    path.with_suffix(".patch").write_bytes(patch)
    print("已核对部署文件", count, "补丁字节数", len(patch))

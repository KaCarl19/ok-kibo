"""下载缺少的素素地图数据和图标。"""
import argparse
import gzip
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo.susu import MAP_FILE, SITE, icon_file, icon_url, load


def fetch(url, path, validate):
    req = Request(url, headers={"User-Agent": "ok-kibo map fetcher", "Accept-Encoding": "gzip"})
    with urlopen(req, timeout=15) as response:
        content = response.read()
        if response.headers.get("Content-Encoding", "").lower() == "gzip":
            content = gzip.decompress(content)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(dir=path.parent, delete=False)
    pending = Path(tmp.name)
    try:
        with tmp:
            tmp.write(content)
        result = validate(pending)
        pending.replace(path)
        return result
    finally:
        with suppress(OSError):
            pending.unlink(missing_ok=True)


def check_webp(path):
    with path.open("rb") as stream:
        header = stream.read(12)
    if header[:4] != b"RIFF" or header[8:] != b"WEBP":
        raise ValueError("响应不是 WebP 图片")


def download_icon(job):
    path, url = job
    try:
        fetch(url, path, check_webp)
    except (OSError, ValueError, EOFError, HTTPException, zlib.error) as exc:
        print(f"下载失败 {path.name}：{exc}", file=sys.stderr)
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="重新下载地图数据并补齐缺少的图标")
    if parser.parse_args().refresh or not MAP_FILE.is_file():
        data = fetch(f"{SITE}/data/map.json", MAP_FILE, load)
    else:
        data = load(MAP_FILE)
    paths = {obj.icon_path for group in (data.categories, data.points) for obj in group if obj.icon_path}
    urls = {}
    for path in paths | data.plate_assets:
        try:
            urls[icon_file(path)] = icon_url(path)
        except ValueError:
            continue
    missing = [(path, url) for path, url in urls.items() if not path.is_file()]
    with ThreadPoolExecutor(max_workers=4) as pool:
        downloaded = sum(pool.map(download_icon, missing))
    failed = len(missing) - downloaded
    print(f"地图点位 {len(data.points)}，图标已存在 {len(urls)-len(missing)}，下载 {downloaded}，失败 {failed}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())


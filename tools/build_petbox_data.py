"""把本机解包产物里和仓库整理有关的几张表，整理成 user_data/game_data/<资源版本>/petbox.json。

用法（只读解包产物，不读游戏目录、不发按键）：
    .venv/Scripts/python.exe -X utf8 tools/build_petbox_data.py --harvest harvest
产出只留本机，不提交、不随软件发布。读取方是 src/kibo/petbox/data.py，约定见 docs/spec/petbox.md。
同一版本的文件夹里还有别人的文件：这里只写自己的 petbox.json，已经有了就停下，加 --replace 才换。
tools/build_game_data.py 会整个替换那个版本的文件夹，跑过它以后要重跑这里。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo.petbox import data  # noqa: E402

BEIJING = timezone(timedelta(hours=8))


def ints(text, sep="|"):
    return [int(v) for v in str(text or "").split(sep) if v]


def version_in(text):
    found = re.search(r"\d{6,}", str(text))
    if not found:
        raise ValueError(f"看不出资源版本：{text!r}")
    return found.group()


def build(harvest, root=data.ROOT, replace=False, log=print):
    harvest = Path(harvest)

    def read(name):
        return json.loads((harvest / name).read_text(encoding="utf-8"))

    def table(name):
        """本机原表：文字存的是编号，换成中文。"""
        raw = read(f"tables/local/tables/{name}.json")
        texts = raw.get("texts", {}).get("zh-CN", {})
        return [{k: texts.get(v, v) if isinstance(v, str) else v for k, v in row.items()} for row in raw["rows"]]

    capture, box = read("capture/capture.json"), read("gapfill/tables/petbox/petbox.json")
    version = version_in(capture["resource_version"])
    if version != version_in(box["source"]):
        raise ValueError(f"两份产物的版本不一样：{version} 和 {box['source']}")
    flags = {row["id"]: row for row in box["species_flags"]["rows"]}
    pets = {row["id"]: row for row in table("pet")}
    jobs = {row["id"]: row for row in table("pet_home_talent")}
    species = []
    for kibo in capture["kibo_species"]:
        sid, job = kibo["id"], jobs.get(kibo["id"], {})
        spans = [ints(span, "#") for span in job.get("laborScoreLimit", "").split("|") if span]
        species.append({
            "id": sid, "name": kibo["name"]["zh-CN"],
            "also": [name for name in (kibo["name_color_variant_zh"], kibo["name_starcolor_zh"]) if name],
            "line": kibo["pet_group"] or 0, "stage": kibo["stage"] or 0, "next": kibo["evo_next"] or 0,
            "rarity": kibo["rarity"] or 0, "codex": bool(kibo["in_codex"]),
            "unique": bool(flags[sid]["is_special"]), "releasable": bool(flags[sid]["is_release"]),
            "element": (kibo["element"] or [0])[0], "role": (ints(pets[sid].get("battleTag")) or [0])[0],
            "good": ints(pets[sid].get("dnaRecommend")),
            "labour": [[kind, *span] for kind, span in zip(ints(job.get("laborType")), spans, strict=True)]})
    tiers = {}
    for row in box["grade_tiers"]["rows"]:
        tiers.setdefault(f"{row['pet_rank']}|{row['pet_rare']}", []).append(row["score_range"][0])
    aptitude = dict.fromkeys(row["filter_name"] for row in box["aptitude_tiers"]["rows"])   # 最低两行是同一档
    labels = {"labour": {r["id"]: r["name"] for r in table("home_labor_type")},
              "talent": {r["talentId"]: f"{r['talentName']} {r['talentLevel']} 级" for r in table("home_talent")},
              "factor": {r["id"]: r["name"] for r in table("pet_dna")},
              "element": {o["id"]: o["name"] for o in box["filter_types"]["2"]["options"]},
              "role": {t["id"]: t["title"] for t in box["battle_tags"] if t["type"] == 2},
              "aptitude": dict(enumerate(aptitude, 1)),
              "hobby": {r["id"]: r["name_zh"] for r in box["hobbies"]["rows"]}}
    limits = box["constants"]
    out = {"schema": data.SCHEMA, "version": version, "built_beijing": datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M"),
           "source": "本机解包产物：capture、gapfill/tables/petbox、tables/local（pet、pet_home_talent、pet_dna、home_labor_type、home_talent）",
           "boxes": int(limits["PET_BOX_NUM"]["value"]), "per_box": int(limits["PET_BOX_LIMIT"]["value"]),
           "species": species, "labels": labels, "tiers": tiers}
    path = Path(root) / version / data.FILE
    if path.exists() and not replace:
        raise FileExistsError(f"{path} 已经有了，要重做请加 --replace")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n")
    os.replace(temp, path)
    log(f"{len(species)} 种奇波已写到 {path}，{path.stat().st_size / 1000:.0f} KB")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", default=str(data.ROOT))
    parser.add_argument("--replace", action="store_true", help="换掉这个版本已有的 petbox.json")
    args = parser.parse_args()
    build(args.harvest, args.out, args.replace)

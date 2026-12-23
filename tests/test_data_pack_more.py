"""数据包的护栏：弄坏一处就要响。名字拼路径、大得离谱的坏包、坏包旁边的好包、下载的几处分岔、出包前的检查和核对、换路线换到一半。"""
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import time
import unittest
import zipfile
from contextlib import closing, suppress
from pathlib import Path
from unittest.mock import patch

import numpy as np

from src.kibo import data_pack, game_data
from tests import test_data_pack as T
from tools import build_data_pack as builder
from tools import build_knowledge

NAME = "ok-kibo-data-{}.zip"
tearDownModule = T.tearDownModule


class PackSafety(T.Folder):
    def rewrap(self, change, version="35614636"):
        """照真包重写一个：change(清单, 各段) 改完再装回去，sha256 跟着改对。"""
        _, path = self.pack(version)
        with zipfile.ZipFile(path) as old:
            parts = {name: old.read(name) for name in old.namelist()}
        told = json.loads(parts.pop("manifest.json"))
        change(told, parts)
        told["files"] = {name: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()} for name, raw in parts.items()}
        with zipfile.ZipFile(path, "w") as new:
            for name, raw in {"manifest.json": json.dumps(told).encode(), **parts}.items():
                new.writestr(name, raw)
        return path

    def test_names_in_the_pack_never_lead_outside(self):
        def region(told, parts):
            told["regions"]["../x"] = told["regions"].pop("xysg")
            for name in [n for n in parts if n.startswith("xysg/")]:
                parts["../x/" + name[5:]] = parts.pop(name)
        for change in (lambda told, parts: told.update(version="x/../../y"), region):
            path = self.rewrap(change)
            with self.assertRaises(data_pack.Trouble):
                data_pack.install(path, self.home)
            self.assertEqual([], list(self.home.iterdir()))
            self.assertEqual({"home", "shipped", "fetched"}, {p.name for p in self.dir.iterdir()})
        data_pack.install(self.rewrap(lambda told, parts: parts.update({"../out.json": b"{}"})), self.home)
        self.assertEqual([], list(self.dir.rglob("out.json")))

    def test_other_schema_is_not_guessed_at(self):
        path = self.rewrap(lambda told, parts: told.update(schema=game_data.SCHEMA + 1))
        with self.assertRaisesRegex(data_pack.Trouble, "软件"):
            data_pack.install(path, self.home)

    def test_my_own_older_version_stays_when_a_newer_pack_comes(self):
        mine = T.native(self.home, "100")
        before = T.inside(mine)
        self.pack("200")
        self.assertEqual([200, 100], [v for v, *_ in game_data.packages()])
        self.assertEqual(before, T.inside(mine))

    def test_older_pack_is_not_unpacked_beside_newer_data(self):
        mine = T.native(self.home, "200")
        self.pack("100")
        self.assertEqual([mine], [folder for _, folder, _ in game_data.packages()])

    def test_a_bad_pack_does_not_block_a_good_one(self):
        """新的那个坏了：清单坏、压着的数据坏、整个不是压缩包，都要接着用旧一版的好包，还要说得出是坏了。"""
        _, bad = self.pack("200", out=self.fetched)
        whole = bad.read_bytes()
        with zipfile.ZipFile(bad) as pack:
            spots = [pack.getinfo(name).header_offset + 30 + len(name) + 40 for name in ("manifest.json", "xysg/ground")]
        self.pack("100")
        for spot in (None, *spots):
            hurt = bytearray(whole)
            if spot is None:
                hurt = b"not a zip"
            else:
                hurt[spot] ^= 16
            bad.write_bytes(hurt)
            data_pack._tried.clear(); data_pack._failed.clear()
            shutil.rmtree(self.home / "100", ignore_errors=True)
            with self.subTest(spot), self.assertLogs(data_pack.logger, "WARNING"):
                self.assertEqual([100], [v for v, *_ in game_data.packages()])
                self.assertEqual("", data_pack.why(), "有一个装上了，就不用再说哪里不好")

    def test_absurd_sizes_are_turned_down_before_asking_for_memory(self):
        """几千字节的坏包，写着几十万格、或者悬着几百段，照着去要就是几十吉字节。这里不真的去要：一走到那一步就算没过。"""
        def wide(told, parts):
            told["regions"]["xysg"]["shape"] = [200000, 200000]
        with patch.object(data_pack, "unfold", side_effect=AssertionError("照着清单去要内存了")), self.assertRaisesRegex(data_pack.Trouble, "坏了"):
            data_pack.install(self.rewrap(wide), self.home)

        def stacked(told, parts):
            parts["xysg/over"] = b"\xff" * len(parts["xysg/over"])
        with patch.object(np, "full", side_effect=AssertionError("段数没对上就去要内存了")), self.assertRaisesRegex(data_pack.Trouble, "坏了"):
            data_pack.install(self.rewrap(stacked), self.home)
        path = self.rewrap(lambda *_: None)
        with patch.object(data_pack, "MOST", 1000), patch.object(data_pack, "unfold", side_effect=AssertionError("加起来太大也去展开了")), \
                self.assertRaisesRegex(data_pack.Trouble, "坏了"):
            data_pack.install(path, self.home)

    def test_a_piece_bigger_than_the_card_says_is_not_read(self):
        path = self.rewrap(lambda *_: None)
        with zipfile.ZipFile(path) as old:
            parts = {name: old.read(name) for name in old.namelist()}
        told = json.loads(parts["manifest.json"])
        told["files"]["places.json"]["bytes"] = 5
        with zipfile.ZipFile(path, "w") as new:
            for name, raw in (parts | {"manifest.json": json.dumps(told).encode()}).items():
                new.writestr(name, raw)
        with self.assertRaisesRegex(data_pack.Trouble, "坏了"):
            data_pack.install(path, self.home)

    def test_no_memory_is_not_called_a_missing_or_broken_pack(self):
        _, path = self.pack()
        with patch.object(data_pack, "unfold", side_effect=MemoryError), self.assertLogs(data_pack.logger, "WARNING"):
            self.assertEqual([], game_data.packages())
        self.assertIn("内存不够", data_pack.why())
        self.assertIn("内存不够", data_pack.state().words)
        self.assertEqual([], list(self.home.iterdir()))

    def test_files_reach_the_disk_before_the_name_changes(self):
        _, path = self.pack()
        with patch.object(os, "fsync") as sync:
            folder = data_pack.install(path, self.home)
        self.assertEqual(len(list(folder.iterdir())), sync.call_count)

    def test_made_here_after_the_pack_came_first_is_still_mine(self):
        from tools import build_game_data as maker
        self.pack(petbox='{"谁做的": "包"}')
        game_data.packages()
        folder, work = self.home / "35614636", self.home / "_building"
        (folder / "petbox.json").write_text('{"谁做的": "我"}', encoding="utf-8")            # build_petbox_data.py 这类：直接写进去
        data_pack._tried.clear()
        game_data.packages()
        self.assertIn("我", (folder / "petbox.json").read_text(encoding="utf-8"))
        shutil.copytree(T.native(self.dir / "src", seed=9), work)                         # build_game_data.py：在 _building 里做好再换上
        maker.install(work, folder)
        self.assertFalse((folder / "pack.json").exists(), "那是「包展开来的」的单子，留着只会让人认错")
        mine = T.inside(folder)
        data_pack._tried.clear()
        game_data.packages()
        self.assertEqual(mine, T.inside(folder))
        builder.build(folder, self.dir / "out", T.edges(), T.REACH, log=lambda *_: None)          # 做包的人认得出这是本机自己做的

    def test_a_broken_library_is_put_back_not_kept_as_mine(self):
        """开头还在、后面没了的，和中间有一页成了乱字的，都是坏了，不是用户重做的。"""
        T.TablesTest.library(None, self.dir / "old.sqlite")
        source = T.native(self.dir / "src")
        (source / "knowledge.sqlite").write_bytes(builder.library(self.dir / "old.sqlite"))
        builder.build(source, self.shipped, T.edges(), T.REACH, log=lambda *_: None)
        game_data.packages()
        book = self.home / "35614636" / "knowledge.sqlite"
        whole = book.read_bytes()
        page = int.from_bytes(whole[16:18], "big")
        for hurt, size in ((whole[:len(whole) // 2], "短了"), (whole[:-page] + b"\x55" * page, "一样")):      # 后一种打得开、也查得动，要查过一遍才说不对
            with self.subTest(size):
                book.write_bytes(hurt)
                if size == "一样":                           # 大小没变，平时看不出来：别的文件也坏了、要重装的时候，别把它当成用户的留下
                    (book.parent / "xysg-flags.npy").write_bytes(b"short")
                data_pack._tried.clear()
                game_data.packages()
                self.assertEqual(whole, book.read_bytes())


class PackFetch(T.FetchTest):
    """只加新的，父类那些不重跑。"""

    def test_offered_only_when_it_would_help(self):
        self.pack("200")
        for version, offered in (("300", True), ("200", False), ("100", False)):
            with patch.object(data_pack, "SOURCE", self.source(version=version)):
                self.assertEqual(offered, data_pack.can_fetch(), version)

    def test_every_address_is_checked(self):
        with self.assertRaisesRegex(data_pack.Trouble, "网址"):
            data_pack.fetch(self.source(urls=(self.shop.url(), "http://example.com/a")))
        self.assertEqual([], self.shop.asked)

    def test_a_wrong_file_already_there_is_replaced(self):
        (self.fetched / NAME.format(35614636)).write_bytes(b"old")
        self.assertEqual(self.body, data_pack.fetch(self.source()).read_bytes())

    def test_a_piece_from_somewhere_else_is_not_glued_on(self):
        (self.fetched / (NAME.format(35614636) + ".part")).write_bytes(self.body[:5000])
        real = T._Counter.send_header

        def shifted(handler, name, value):
            real(handler, name, value.replace("bytes 5000-", "bytes 0-") if name == "Content-Range" else value)
        with patch.object(T._Counter, "send_header", shifted):
            data_pack.fetch(self.source())
        self.assertIsNone(self.shop.asked[-1][1])

    def test_an_endless_answer_is_cut_off(self):
        """不说有多长、又一直给个不停的：够数了就不再要，不然会把硬盘写满。"""
        sizes, real = [], data_pack._right

        def endless(handler):
            handler.send_response(200)
            handler.end_headers()
            with suppress(OSError):                         # 这边不要了，连接就断了
                for _ in range(20):
                    handler.wfile.write(self.body)
        with patch.object(T._Counter, "do_GET", endless), \
                patch.object(data_pack, "_right", side_effect=lambda path, source: sizes.append(path.stat().st_size if path.is_file() else 0) or real(path, source)), \
                self.assertRaises(data_pack.Trouble):
            data_pack.fetch(self.source())
        self.assertTrue(len(self.body) < max(sizes) <= len(self.body) + data_pack.PIECE, sizes)

    def test_stop_works_while_waiting_to_try_again(self):
        self.shop.status = 503
        with patch.object(data_pack, "WAIT_S", .3), self.assertRaises(data_pack.Stopped):
            data_pack.fetch(self.source(), stop=lambda: bool(self.shop.asked))

    def test_full_disk_is_not_called_a_bad_network(self):
        with patch.object(data_pack, "_pull", side_effect=OSError(errno.ENOSPC, "")), self.assertRaisesRegex(data_pack.Trouble, "硬盘满了"):
            data_pack.fetch(self.source())

    def test_a_silent_site_is_given_up_on(self):
        real = T._Counter.do_GET

        def slow(handler):
            time.sleep(1.5)
            real(handler)
        with patch.object(data_pack, "SLOW_S", .2), patch.object(data_pack, "TRIES", 1), patch.object(T._Counter, "do_GET", slow), self.assertRaises(data_pack.Trouble):
            data_pack.fetch(self.source())

    def web_page(self, told=True):
        """头一个地址失效后常见的样子：状态 200，给的是一张网页。told：说不说这一页多长。"""
        real = T._Counter.do_GET

        def page(handler):
            if handler.path != "/page":
                return real(handler)
            handler.server.asked.append((handler.path, handler.headers.get("Range"), ""))
            text = b"<html>please log in</html>"
            handler.send_response(200)
            if told:
                handler.send_header("Content-Length", str(len(text)))
            handler.end_headers()
            handler.wfile.write(text)
        self.enterContext(patch.object(T._Counter, "do_GET", page))

    def test_a_web_page_from_one_address_does_not_spoil_the_next(self):
        """网页不能接在好文件前面：以前后面的好地址从网页的尾巴接着下，对不上，三轮都一样。"""
        for told in (True, False):
            with self.subTest(told=told):
                self.web_page(told)
                for urls in (("page", "good"), ("page", "page", "good")):
                    self.shop.asked.clear()
                    self.assertEqual(self.body, (done := data_pack.fetch(self.source(*urls))).read_bytes())
                    self.assertLessEqual(len(self.shop.asked), len(urls) + 1, "第一轮就该下成")
                    done.unlink()

    def test_a_web_page_does_not_throw_away_what_was_half_done(self):
        """好地址断在一半，备用的那个给了张网页：说了有多长的，一看就知道不对，下了一半的留着接着下。"""
        self.web_page()
        self.shop.cut = 300_000
        self.assertEqual(self.body, data_pack.fetch(self.source("good", "page")).read_bytes())
        self.assertEqual([None, None, "bytes=300000-"], [row[1] if row[0] != "/page" else None for row in self.shop.asked])

    def test_only_web_pages_says_so(self):
        self.web_page()
        with self.assertRaisesRegex(data_pack.Trouble, "不是这个文件"):
            data_pack.fetch(self.source("page"))


for name in [n for n in dir(T.FetchTest) if n.startswith("test_")]:
    setattr(PackFetch, name, None)


class PackBuild(T.Folder):
    def told(self, text):
        """同一句话放进数值表、放进资料库，各查一次：拦住了是 True。"""
        def stopped(name, raw):
            try:
                builder._refuse(name, raw)
            except ValueError:
                return True
            return False
        with closing(sqlite3.connect(":memory:")) as con:              # 不落盘：硬盘忙的时候一次提交要等好几秒
            con.executescript(build_knowledge.TABLES)
            con.execute("INSERT INTO entry VALUES(1, '材料', '1', '甲', '', ?, '{}', '', '')", (build_knowledge.dump([text]),))
            con.commit()
            book = con.serialize()
        return stopped("a.json", json.dumps({"a": text}, ensure_ascii=False).encode()), stopped("knowledge.sqlite", book)

    def test_last_check_before_it_goes_out(self):
        for text in ("H:/某处/x.json", str(Path("C:/Users/某人/x.json")), r"\\nas\share\x", "ab" * 16, "0x" + "ab" * 32, "商城", "充值", "普罗米利亚游记", "定向观测", "飞信订约"):
            with self.subTest(text):
                self.assertEqual((True, True), self.told(text))
        for text in ("森之祈愿", "飞信雀", "升到 9 级：普攻 1%→2%", "3:1532016", "1/2", r"第一行\n第二行"):
            with self.subTest(text):
                self.assertEqual((False, False), self.told(text))

    def test_words_inside_pictures_are_checked_too(self):
        """小图文件里也有字：道具叫什么、建筑叫什么。写成 \\u5546 这样的也要认得出。"""
        def picture(**more):
            np.savez_compressed(self.dir / "a.npz", art=np.zeros((2, 2), np.uint8), **more)
            return (self.dir / "a.npz").read_bytes()
        builder._refuse("home_icons.npz", picture(about=json.dumps({"names": {"1": "熔炉"}})))
        for bad in (dict(about=json.dumps({"names": {"1": "商城"}})), dict(names=np.array(["甲", "月卡"])), dict(note="H:/某处/x.png"), dict(note=json.dumps({"a": "C:" + r"\Users\x"})),
                    dict(info=json.dumps({"3:1": ["旅伴邀约·某某", 4, 31]}))):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "不该发"):
                builder._refuse("home_icons.npz", picture(**bad))

    def test_goods_are_checked_against_the_paid_list(self):
        """名字看不出来的，照解包目录里的付费名单、游戏自己写的来源再查一遍。铺子里拿尤尼买的种子不算。"""
        harvest = self.dir / "harvest" / "tables"
        (harvest / "scripts").mkdir(parents=True)
        (harvest / "local" / "tables").mkdir(parents=True)
        (harvest / "scripts" / "paid.py").write_text("def paid_name(path):\n    return 'ticket' in path and '抽卡' or None\n", encoding="utf-8")
        words = {"1": "红石", "2": "栗栗花小铺购买", "3": "商城", "4": "打怪", "5": "每月一次的月卡给的"}
        row = lambda i, way, icon, desc="4": {"id": i, "name": "1", "desc": desc, "wayDesc": way, "icon": icon}
        rows = [row(1, "2", "a/stone.png"), row(2, "4|3", "a/stone.png"), row(3, "4", "a/ticket.png"), row(4, "", "a/x.png", "5"), row(5, "4", "a/ticket.png")]
        (harvest / "local" / "tables" / "common_item.json").write_text(json.dumps({"texts": {"zh-CN": words}, "rows": rows}, ensure_ascii=False), encoding="utf-8")
        note = {"info": {f"3:{i}": [f"石{i}", 1, 32] for i in range(1, 5)}}
        np.savez_compressed(self.dir / "a.npz", note=json.dumps(note, ensure_ascii=False))
        self.assertEqual(["石2", "石3", "石4"], builder.priced((self.dir / "a.npz").read_bytes(), harvest.parent))

    def test_whole_sentences_from_the_game_are_caught(self):
        """和游戏的文字表比：连着二十四个字一样就是原文。标签、换行、空格不算数，自己写的事实句要放行。"""
        lang = self.dir / "lang"
        lang.mkdir()
        said = "从前有一只很小很小的奇波，住在山的那一边，每天数着星星<color=#fff>睡觉</color>，\\n醒来以后又忘了数到几。"
        (lang / "ui_texts_zh_ja_tw.tsv").write_text(f"1\t2\t3\t4\t{said}\n坏的一行\n", encoding="utf-8")
        ours = "【普攻】130%攻击力的木属性伤害。获得1枚火印记。" * 3
        leak = "住在 山的那一边，每天数着星星睡觉，醒来以后又忘了数到几"
        self.assertEqual({}, builder.copied({"battle.json": json.dumps({"a": ours}, ensure_ascii=False).encode()}, lang))
        found = builder.copied({"battle.json": json.dumps({"a": ours, "b": [leak]}, ensure_ascii=False).encode()}, lang)
        self.assertEqual(["battle.json"], list(found))
        with self.assertRaises(ValueError):
            builder.copied({}, self.dir / "没有这个文件夹")

    def finish(self, *args):
        """走一遍命令行：(停在哪句话, 说了什么)。本机那份和红线用假的，随机问的那一道关掉。"""
        said = []
        with patch.object(builder, "_asked", return_value=[False]), patch.object(builder.build_knowledge, "lower_priority"), \
                patch("apmap.bsm.regions.load_game_boundary", return_value=T.edges()), patch("builtins.print", lambda *a, **k: said.append(" ".join(map(str, a)))):
            try:
                builder.main(["--source", str(self.source), "--out", str(self.dir / "out"), *args])
                return "", said
            except (ValueError, SystemExit) as error:
                return str(error), said

    def test_the_last_good_pack_is_replaced_only_after_the_check(self):
        self.source, out = T.native(self.dir / "src"), self.dir / "out"
        lang = self.dir / "harvest" / "tables" / "lang"
        lang.mkdir(parents=True)
        (lang / "ui_texts_zh_ja_tw.tsv").write_text("1\t2\t3\t4\t一句谁也没有抄过来的话，只是长得超过了二十四个字而已罢了\n", encoding="utf-8")
        wrong, said = self.finish()
        self.assertEqual("", wrong)
        self.assertIn("没有和游戏原文比过", "".join(said), "没比过要明说")
        zips = lambda: {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in out.glob("*.zip")}
        good, real = zips(), data_pack.unfold
        self.assertEqual([NAME.format(35614636)], list(good))

        def higher(read, row):
            ground, surface, flags, solids = real(read, row)
            return ground, np.where(surface == game_data.NODATA, surface, surface + 1).astype(np.int16), flags, solids
        with patch.object(data_pack, "unfold", higher):
            self.assertIn("不一样", self.finish()[0])
        self.assertEqual(good, zips(), "没过的坏包不能顶掉上一个好的")
        (self.source / "petbox.json").write_text('{"说明": ["一句谁也没有抄过来的话，只是长得超过了二十四个字而已罢了"]}', encoding="utf-8")
        self.assertIn("带出了游戏原文", self.finish("--harvest", str(self.dir / "harvest"))[0])
        self.assertEqual(good, zips())
        (self.source / "petbox.json").unlink()
        (out / "没核对完" / "上次别的版本.zip").write_bytes(b"x")
        wrong, said = self.finish("--harvest", str(self.dir / "harvest"))
        self.assertEqual("", wrong)
        self.assertNotIn("没有和游戏原文比过", "".join(said))
        self.assertEqual([NAME.format(35614636)], [p.name for p in out.iterdir()], "核对过了，半成品那个文件夹收掉")

    def test_only_from_data_made_here(self):
        _, path = self.pack()
        folder = data_pack.install(path, self.home)
        with self.assertRaisesRegex(ValueError, "本机"):
            builder.build(folder, self.dir / "out", T.edges(), T.REACH, log=lambda *_: None)

    def test_places_outside_the_red_line_keep_their_ground(self):
        source = T.native(self.dir / "src")
        (source / "places.json").write_text(json.dumps({"xysg": [{"id": 1, "name": "甲", "x": 5., "y": 101., "z": 75.}]}), encoding="utf-8")
        card = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
        raw = (source / "places.json").read_bytes()
        card["files"]["places.json"] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        (source / "manifest.json").write_text(json.dumps(card), encoding="utf-8")
        new = self.open(data_pack.install(builder.build(source, self.dir / "out", T.edges(), T.REACH, log=lambda *_: None), self.home).parent)
        self.assertIsNotNone(new.surface.at(5., 75.))

    def test_the_comparison_notices_a_wrong_pack(self):
        source, path = self.pack()
        quiet = dict(log=lambda *_: None)
        patcher = patch.object(builder, "_asked", return_value=[False])          # 随机问 1500 处很慢，这里只看前面两道
        patcher.start()
        self.addCleanup(patcher.stop)
        builder.same(source, path, **quiet)
        real = data_pack.unfold

        def higher(read, row):
            ground, surface, flags, solids = real(read, row)
            return ground, np.where(surface == game_data.NODATA, surface, surface + 1).astype(np.int16), flags, solids

        def thinner(read, row):
            ground, surface, flags, solids = real(read, row)
            solids.hi = solids.hi - 1
            return ground, surface, flags, solids
        for wrong in (higher, thinner):
            with patch.object(data_pack, "unfold", wrong), self.assertRaises(ValueError):
                builder.same(source, path, **quiet)

    def test_the_comparison_notices_pictures_nobody_can_read(self):
        source = T.native(self.dir / "src")
        T.pictures(source)
        quiet = dict(log=lambda *_: None)
        with patch.object(builder, "_asked", return_value=[False]):
            builder.same(source, builder.build(source, self.dir / "out", T.edges(), T.REACH, **quiet), **quiet)
            whole = {name: (source / f"{name}_icons.npz").read_bytes() for name in builder.ICONS}
            for name, raw in whole.items():
                np.savez_compressed(source / f"{name}_icons.npz", note='{"info": {}, "keys": []}', other=np.zeros(3))         # 打得开，可是不是那种格式
                path = builder.build(source, self.dir / name, T.edges(), T.REACH, **quiet)
                (source / f"{name}_icons.npz").write_bytes(raw)
                with self.subTest(name), self.assertRaisesRegex(ValueError, f"{name}_icons.npz.*读不进"):
                    builder.same(source, path, **quiet)
            (source / "home_icons.npz").unlink()
            path = builder.build(source, self.dir / "less", T.edges(), T.REACH, **quiet)
            (source / "home_icons.npz").write_bytes(whole["home"])
            with self.assertRaisesRegex(ValueError, "home_icons.npz"):
                builder.same(source, path, **quiet)


class PackRoutes(T.RoutesTest):
    """只加新的：换到一半断电、收着的时候出了新版、连收两回、主人手动放的那套以后也要能换新。"""

    def mine(self, tag):
        return lambda i: {"name": f"{tag}{i}", "replay": True}

    def old_names(self):
        return {json.loads(p.read_text(encoding="utf-8"))["name"] for p in (self.now / "old").rglob("*.json")}

    def test_half_copied_set_is_not_taken_for_my_own(self):
        self.go(False)
        real, done = shutil.copy2, []

        def dies_after_two(source, target):
            if len(done) == 2:
                raise OSError("断电")
            done.append(target)
            return real(source, target)
        with patch("src.kibo.route_optimizer.shutil.copy2", side_effect=dies_after_two), self.assertRaises(OSError):
            self.go(True)
        self.assertEqual(self.NEW, self.go(True))

    def test_put_away_when_a_new_release_comes(self):
        self.go(True)
        self.put(self.mine("我排"), 4)
        self.go(True)
        self.go(False)
        self.ship("full", 3, lambda i: {"name": f"新录{i}", "actions": [i]})
        self.assertEqual(self.NEW, self.go(True), "随包的换了版本，收着的不再自动放回来")
        self.assertEqual([], list((self.now / "old" / "fls-mine").glob("*.json")))
        self.assertLessEqual({f"我排{i}" for i in range(1, 5)}, self.old_names())

    def test_put_away_twice_brings_back_the_last_one(self):
        self.go(True)
        self.put(self.mine("甲"), 4)
        self.go(True)
        self.go(False)
        self.put(self.mine("乙"), 4)
        self.assertEqual(self.OLD, self.go(False))
        self.assertEqual([f"乙{i}" for i in range(1, 5)], self.go(True))
        self.assertLessEqual({f"甲{i}" for i in range(1, 5)}, self.old_names())

    def test_owner_gets_the_next_release_too(self):
        self.go(False)
        for f in self.now.glob("full-fls-*.json"):
            f.unlink()
        self.put(lambda i: json.loads((self.designed / f"full-fls-{i:02d}.json").read_text(encoding="utf-8")), 4, "\r\n")
        self.go(True)
        self.ship("designed", 4, lambda i: {"name": f"再排{i}", "replay": True})
        self.assertEqual([f"再排{i}" for i in range(1, 5)], self.go(True))


for name in [n for n in dir(T.RoutesTest) if n.startswith("test_")]:
    setattr(PackRoutes, name, None)


if __name__ == "__main__":
    unittest.main()

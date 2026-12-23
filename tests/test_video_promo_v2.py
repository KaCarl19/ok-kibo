"""v2 字幕、固定剪辑网格与素材隐私；可独立在干净检出中运行。"""
import json
from pathlib import Path
import re
import unittest

import numpy as np

from tools.video.edl import VIDEO
from tools.video.promo_edit import SECTION_ENDS, default, strings, validate, v3_from_v2

FORBIDDEN=re.compile(r"飞|空中|天上|飞行|FLY|FLIGHT|唯一|首个|最|全网|零风险",re.IGNORECASE)


class PromoEditTest(unittest.TestCase):
    def check_copy(self,plan):
        # 遍历所有字符串，也覆盖新增卡片、嵌套标签、网址与后置字幕。
        for text in strings(plan):
            self.assertNotRegex(text,FORBIDDEN)
        validate(plan)

    def test_default_text_and_timing(self):
        plan=default()
        self.check_copy(plan)
        self.assertEqual([s["end"] for s in plan["shots"]],
                         [2,8,10,12,14,16,18,20,22,24,26,28,30,32,34,36,44,52,60])

    def test_delivered_edl_text(self):
        edit=VIDEO/"edl_v2.json"
        if not edit.exists():
            self.skipTest("干净检出不含本机视频交付目录")
        self.check_copy(json.loads(edit.read_text("utf8")))

    def test_v3_copy_art_bar_grid_and_section_boundaries(self):
        baseline=default()
        plan=v3_from_v2(baseline)
        self.assertEqual(baseline["version"],2)
        self.assertEqual(baseline["shots"][0]["end"],2)
        self.check_copy(plan)
        self.assertEqual(plan["labels"],baseline["labels"])
        self.assertEqual(plan["shots"][0]["end"],4)
        self.assertEqual([s["art"] for s in plan["shots"] if "art" in s],
                         ["hook_sleepy","logic_map","found","end_wave"])
        self.assertTrue(set(SECTION_ENDS).issubset(s["end"] for s in plan["shots"]))
        start=0
        for shot in plan["shots"]:
            if shot["transition"]!="cut":
                self.assertEqual(start%2,0)
            start=shot["end"]
        plan["labels"]["links"][2][1]="FLIGHT"
        with self.assertRaises(ValueError):
            validate(plan)

    def test_delivered_v3_edl_text(self):
        edit=VIDEO/"edl_v3.json"
        if not edit.exists():
            self.skipTest("干净检出不含本机视频交付目录")
        self.check_copy(json.loads(edit.read_text("utf8")))

    def test_nested_label_and_shot_caption_checked_before_render(self):
        for term in ("飞","空中","天上","飞行","fLy","fligHt","唯一","首个","最","全网","零风险"):
            for key in ("labels","shots"):
                with self.subTest(term=term,key=key):
                    plan=default()
                    if key=="labels":
                        plan["labels"]["links"][1][0]=term
                    else:
                        plan["shots"][0]["caption"]=term
                    with self.assertRaises(ValueError):
                        validate(plan)

    def test_v4_copy_safety_and_sections(self):
        from tools.video.launch_edit import SECTIONS, edit, validate as validate_launch
        plans=[edit()]
        delivered=VIDEO/"edl_v4.json"
        if delivered.exists():
            plans.append(json.loads(delivered.read_text("utf8")))
        for plan in plans:
            validate_launch(plan)
            for value in strings(plan["labels"]):
                self.assertNotRegex(value,FORBIDDEN)
            starts={s["frame"]:s for s in plan["shots"]}
            self.assertTrue(all(sec*60 in starts for sec,_ in SECTIONS[:-1]))
            self.assertEqual(starts[44*60]["view"],"safety")
            self.assertFalse(any(44*60<f<50*60 for f in starts))
            self.assertEqual(plan["frames"],3600)
            for term in ("FLIGHT","全网","零风险","飞"):
                plan["labels"]["links"][2][0]=term
                with self.assertRaises(ValueError):
                    validate_launch(plan)

    def test_uid_mask_precedes_crop(self):
        from tools.video.build_v2 import Footage
        for w,h in ((1280,720),(1920,1080),(2560,1440)):
            image=np.full((h,w,3),185,np.uint8)
            view=Footage.safe_view(image)
            self.assertTrue(np.all(image[int(h*.90),int(w*.08)]==[16,28,37]))
            self.assertTrue(np.all(view==185))


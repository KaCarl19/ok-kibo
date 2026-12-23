"""合成菜单和本机识别器替身，不读取截图、存档或真实库存。"""

from dataclasses import replace
from hashlib import blake2b
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from src.kibo.card_evidence import CardReference, inspect_card_evidence
from src.kibo.card_menu import MenuRead, expected_rows


_VALUES = (82, 326, 7, 1, 0)
_TITLE = "切换星结卡"


def _draw_number(image, east, south, value, color=(235, 239, 242)):
    patch = np.zeros((36, 90), np.uint8)
    cv2.putText(patch, str(value), (5, 25), cv2.FONT_HERSHEY_SIMPLEX, .58, 255, 1, cv2.LINE_AA)
    left, top, width, height = cv2.boundingRect(patch)
    glyph = patch[top:top + height, left:left + width]
    top, left = south - height // 2, east - width // 2
    target = image[top:top + height, left:left + width]
    opacity = glyph[:, :, None].astype(np.float32) / 255
    target[:] = (1 - opacity) * target + opacity * color


def _icon(index):
    image = np.full((54, 54, 3), (51, 40, 37), np.uint8)
    if index == 1:
        cv2.circle(image, (27, 27), 18, (180, 203, 222), 4, cv2.LINE_AA)
        cv2.line(image, (17, 26), (35, 26), (32, 215, 72), 5, cv2.LINE_AA)
    elif index == 2:
        cv2.rectangle(image, (8, 8), (45, 45), (24, 164, 225), 4)
        cv2.line(image, (16, 16), (39, 39), (185, 164, 95), 5)
    else:
        for column, color in zip((6, 16, 26, 36, 46), (
            (22, 38, 222), (35, 210, 216), (53, 224, 28), (216, 92, 48), (218, 26, 196)
        )):
            cv2.line(image, (column, 8), (column, 43), color, 5)
    return image


def _menu(values=_VALUES, selected=3, height=1080, color=(235, 239, 242)):
    image = np.full((1080, 1920, 3), (35, 30, 25), np.uint8)
    for index, (row, value) in enumerate(zip(expected_rows(selected), values), 1):
        active = index == selected
        column = 141 if active else 127
        center = row - 6
        radius = 34 if active else 27
        image[center - radius:center + radius, column - radius:column + radius] = cv2.resize(
            _icon(index), (2 * radius, 2 * radius)
        )
        if active:
            image[row - 39:row + 28, 97:102] = 252
            image[row - 39:row + 28, 168:173] = 252
        _draw_number(image, 43, row, index)
        if value is not None:
            _draw_number(image, column, row + (43 if active else 36), value, color)
    return cv2.resize(image, (height * 16 // 9, height), interpolation=cv2.INTER_LINEAR)


class _Recognizer:
    def __init__(self, values=_VALUES, title=_TITLE, badges=(1, 2, 3, 4, 5), names=()):
        self.title = title
        # 注入位置仍按（编号/数量/名称，组内视图序号）指定。名称仍一次提交。
        self.batches = [(group, row * 8, [(str(value), .99)] * 8)
                        for group, items in enumerate((badges, values))
                        for row, value in enumerate(items) if value is not None]
        if names:
            self.batches.append((2, 0, [(str(name), .99) for name in names if name is not None for _ in range(2)]))
        self.calls = 0
        self.changes = {}

    def __call__(self, image, *, cls, det=True):
        if det:
            return [[([[10, 10]] * 4, (self.title, .99))]]
        self.calls += 1
        if self.calls > len(self.batches):
            return [[]]
        group, start, pairs = self.batches[self.calls - 1]
        if len(image) != len(pairs):
            raise AssertionError("字形或名称视图数量不符")
        return [[self.changes.get((group, start + i), pair) for i, pair in enumerate(pairs)]]


def _reference(index):
    name = ("普通星结卡", "金色星结卡", "彩色星结卡")[index - 1]
    kind = ("standard", "gold", "rainbow")[index - 1]
    return CardReference(name, kind, _icon(index), verified=True)


def _primary(image, counts=_VALUES, selected=3):
    return MenuRead((True,) * 5, counts, selected, expected_rows(selected), blake2b(image, digest_size=16).digest())


class CardEvidenceTests(unittest.TestCase):
    def read(self, image=None, recognize=None, selected=3, **options):
        return inspect_card_evidence(_menu(selected=selected) if image is None else image,
                                     _Recognizer() if recognize is None else recognize,
                                     expected_rows(selected), selected, **options)

    def test_all_rows_including_single_digit_and_explicit_zero(self):
        for height in (720, 1080, 1440):
            for selected in range(1, 6):
                with self.subTest(height=height, selected=selected):
                    image = _menu(height=height, selected=selected)
                    image.setflags(write=False)
                    result = self.read(image, selected=selected)
                    self.assertEqual(result.slots, (True,) * 5)
                    self.assertEqual(result.counts, _VALUES)
                    self.assertFalse(result.conflict)
                    self.assertFalse(result.executable)
                    self.assertEqual(result.summary(), dict(badges=5, quantities=5, identities=0, conflicts=0))
                    self.assertNotIn(str(_VALUES), repr(result))
                    self.assertNotIn(str(_VALUES[1]), repr(result.quantities[1]))

    def test_empty_quantity_is_unknown_even_with_an_intact_badge(self):
        values = (82, 326, 7, None, None)
        result = self.read(_menu(values), _Recognizer(values))
        self.assertEqual(result.slots, (True,) * 5)
        self.assertEqual(result.counts, values)
        self.assertFalse(result.conflict)

    def test_obscured_badge_cannot_confirm_its_row(self):
        image = _menu()
        row = expected_rows(3)[-1]
        image[row - 16:row + 17, 26:60] = 44
        result = self.read(image, _Recognizer(badges=(1, 2, 3, 4)))
        self.assertEqual(result.slots, (True,) * 4 + (False,))
        self.assertIsNone(result.counts[-1])

    def test_age_or_other_frame_cannot_supply_primary(self):
        image = _menu()
        primary = _primary(image)
        image[0, 0] = 224
        with self.assertRaises(ValueError):
            self.read(image, primary=primary)
        for invalid in (replace(_primary(image), counts=(True,) * 5),
                        replace(_primary(image), selected=4), replace(_primary(image), rows=expected_rows(1))):
            with self.assertRaises(ValueError):
                self.read(image, primary=invalid)

    def test_conflicting_primary_and_missing_primary(self):
        image = _menu()
        primary = _primary(image, (82, None, 7, 2, 0))
        result = self.read(image, primary=primary)
        self.assertEqual(result.counts, (82, 326, 7, None, 0))
        self.assertTrue(result.quantities[3].conflict)
        self.assertTrue(result.conflict)

    def test_wrong_badge_and_ocr_disagreement(self):
        reader = _Recognizer()
        reader.changes[0, 8] = ("3", .97)
        reader.changes[1, 7] = ("32", .98)
        result = self.read(recognize=reader)
        self.assertTrue(result.badges[1].conflict)
        self.assertTrue(result.quantities[0].conflict)
        self.assertEqual(result.counts, (None, None, 7, 1, 0))

    def test_only_one_preprocessing_family_is_insufficient(self):
        reader = _Recognizer()
        for index in range(4):
            reader.changes[1, index] = ("", 0.)
        result = self.read(recognize=reader)
        self.assertIsNone(result.counts[0])
        self.assertFalse(result.quantities[0].conflict)
        self.assertEqual(result.quantities[0].support, 4)
        self.assertEqual(reader.calls, 10)

    def test_ocr_incorrect_digit_shapes_malformed_or_truncated_output(self):
        for pair in (("9", .99), ("０", .99), ("?8", .99), ("017", .99), ("100000", .99),
                     ("82", float("nan")), ("82", True), ("82", 1.1), None):
            with self.subTest(pair=pair):
                reader = _Recognizer()
                reader.changes[1, 0] = pair
                result = self.read(recognize=reader)
                self.assertIsNone(result.counts[0])
                self.assertTrue(result.quantities[0].conflict)
        result = self.read(recognize=_Recognizer(values=(82, 326)))
        self.assertEqual(result.counts, (82, 326, None, None, None))
        self.assertEqual(tuple(n.conflict for n in result.quantities), (False, False, True, True, True))

    def test_menu_title_first_and_no_secondary_reads_on_failure(self):
        for title in ("", "骑乘轮盘", "切换星结卡 确认购买", "切换星结卡 骑乘轮盘"):
            reader = _Recognizer(title=title)
            with self.assertRaises(ValueError):
                self.read(recognize=reader)
            self.assertEqual(reader.calls, 0)
        reader = Mock(return_value=[None])
        with self.assertRaises(ValueError):
            self.read(recognize=reader)
        self.assertEqual(reader.call_count, 1)

    def test_invalid_images_and_row_geometry(self):
        for image in (np.zeros((360, 640, 3), np.uint8), np.zeros((720, 1280, 4), np.uint8),
                      np.zeros((720, 1280, 3), np.float32), np.zeros((900, 1200, 3), np.uint8)):
            with self.assertRaises(ValueError):
                self.read(image)
        for rows, selected in (((), 3), (None, 3), (expected_rows(3), True), (expected_rows(3), 5),
                               ((305.,) * 5, 1), ((None,) * 5, 3)):
            with self.assertRaises(ValueError):
                inspect_card_evidence(_menu(), _Recognizer(), rows, selected)
        with self.assertRaises(ValueError):
            self.read(_menu(selected=4), selected=3)

    def test_identity_needs_explicit_name_distinct_icon_and_forbidden_reference(self):
        rows = expected_rows(3)
        regions = tuple((210, row - 18, 409, row + 12) for row in rows)
        references = tuple(_reference(index) for index in range(1, 4))
        names = tuple(item.name for item in references) + (references[2].name,) * 2
        without_names = self.read(references=references)
        self.assertTrue(without_names.identities[0].matched)
        self.assertTrue(all(item.kind is None for item in without_names.identities))
        result = self.read(recognize=_Recognizer(names=names), references=references, name_regions=regions)
        self.assertEqual(result.identities[0].kind, "standard")
        self.assertEqual(result.identities[1].kind, "gold")
        self.assertTrue(all(item.kind is None and item.excluded for item in result.identities[2:]))
        self.assertNotIn(names[0], repr(result.identities[0]))
        partial = self.read(recognize=_Recognizer(names=names), references=references[:2], name_regions=regions)
        self.assertTrue(all(item.kind is None for item in partial.identities))

    def test_verified_rarity_and_fifth_slot_veto_even_for_standard_icon(self):
        image = _menu()
        rows = expected_rows(3)
        regions = tuple((210, row - 18, 409, row + 12) for row in rows)
        refs = tuple(replace(_reference(i), rarity=i) for i in range(1, 4))
        names = tuple(refs[i].name for i in (2, 1, 2, 2, 0))
        for row, icon in ((rows[0], _icon(3)), (rows[4], _icon(1))):
            image[row-33:row+21, 100:154] = icon
        result = self.read(image, _Recognizer(names=names), references=refs, name_regions=regions)
        self.assertEqual(result.identities[1].kind, "gold")
        self.assertEqual(result.identities[1].rarity, 2)
        for i in (0, 2, 3, 4):
            self.assertTrue(result.identities[i].excluded)
            self.assertIsNone(result.identities[i].kind)
            self.assertIsNone(result.identities[i].rarity)
        self.assertFalse(result.executable)
        for value in (-1, True, 1.2, "3"):
            with self.assertRaises(ValueError):
                self.read(references=(replace(refs[0], rarity=value),))

    def test_three_different_backgrounds_do_not_grant_throw_permission(self):
        from src.kibo.card_evidence import audit_series
        rows = expected_rows(3)
        regions = tuple((210, row - 18, 409, row + 12) for row in rows)
        refs = tuple(replace(_reference(i), rarity=i) for i in range(1, 4))
        names = tuple(refs[i].name for i in (0, 1, 2, 2, 2))
        frames = [_menu() for _ in range(3)]
        for i, image in enumerate(frames):
            image[:, 500:] = (i * 50, 60, 70)
        readers = iter(_Recognizer(names=names) for _ in frames)

        def recognize(image, *, cls, det=True):
            if det:
                recognize.current = next(readers)
            return recognize.current(image, cls=cls, det=det)

        result = audit_series(frames, recognize, references=refs, name_regions=regions)
        self.assertEqual(result, dict(badges=5, quantities=5, identities=2, rarities=2, executable=False))
        for bad in ([frames[0]] * 3, frames[:2] + [_menu(selected=2)]):
            with self.assertRaises(ValueError):
                audit_series(bad, recognize, references=refs, name_regions=regions)

    def test_low_confidence_payment_and_split_login_veto_menu(self):
        from src.kibo.card_menu import clear_card_menu
        page = [(None, ("切换星结卡", .99)), (None, ("退出星结模式", .95))]
        self.assertTrue(clear_card_menu(page))
        for extra in (("购", "买"), ("登", "录"), ("退", "出"), ("需要", "更新"), ("支付",),
                      ("确认",), ("切换星结卡",)):
            self.assertFalse(clear_card_menu(page + [(None, (word, .58)) for word in extra]), extra)
        self.assertFalse(clear_card_menu([(None, ("切换星结卡", .65))]))

    def test_spacing_requires_same_frame_and_independent_highlight(self):
        image = _menu()
        primary = replace(_primary(image), diagnostic=True)
        self.assertEqual(self.read(image, primary=primary).counts, _VALUES)
        for changed in (replace(primary, slots=(False,)*5), replace(primary, fingerprint=b""),
                        replace(primary, conflicts=(True,)*5)):
            with self.assertRaises(ValueError):
                self.read(image, primary=changed)
        other = _menu(selected=4)
        with self.assertRaises(ValueError):
            self.read(other, primary=replace(_primary(other), diagnostic=True))

    def test_identity_rejects_repeated_pattern_and_conflicting_or_rainbow_labels(self):
        references = tuple(_reference(index) for index in range(1, 4))
        rows = expected_rows(3)
        regions = tuple((212, row - 11, 413, row + 13) for row in rows)
        reader = _Recognizer(names=(references[0].name,) * 5)
        reader.changes[2, 1] = (references[2].name, .99)
        result = self.read(recognize=reader, references=references, name_regions=regions)
        self.assertTrue(result.identities[0].excluded and result.identities[0].conflict)
        self.assertTrue(result.identities[1].conflict)
        self.assertTrue(all(item.kind is None for item in result.identities))
        duplicate = replace(references[0], name="另一种星结卡")
        result = self.read(references=references + (duplicate,))
        self.assertFalse(result.identities[0].matched)

    def test_unknown_plain_icon_and_unverified_references(self):
        image = _menu()
        row = expected_rows(3)[0]
        image[row - 33:row + 21, 100:154] = (14, 224, 65)
        result = self.read(image)
        self.assertFalse(result.identities[0].visible)
        self.assertIsNone(result.identities[0].kind)
        with self.assertRaises(ValueError):
            self.read(references=(replace(_reference(2), verified=False),))
        with self.assertRaises(ValueError):
            self.read(references=(replace(_reference(3), kind="standard"),))
        with self.assertRaises(ValueError):
            self.read(name_regions=((300, 10, 410, 63),) * 5)

    def test_fixed_card_weak_read_denies_even_a_matching_standard_icon(self):
        refs = tuple(_reference(i) for i in range(1, 4))
        for label in ("幻彩的星结卡", "幻 彩星结卡", "物品１００００９１星结卡"):
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.read(references=(replace(refs[0], name=label),))
        rows = expected_rows(3)
        regions = tuple((212, row-11, 413, row+13) for row in rows)
        reader = _Recognizer(names=(refs[0].name,)*5)
        reader.changes[2, 1] = ("幻彩的星结卡", .32)
        result = self.read(recognize=reader, references=refs, name_regions=regions)
        self.assertTrue(result.identities[0].excluded)
        self.assertIsNone(result.identities[0].kind)

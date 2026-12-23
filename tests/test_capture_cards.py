from dataclasses import replace
from itertools import permutations
from unittest import TestCase

from src.kibo.camera import EncounterPort
from src.kibo.capture_cards import BLUE, GOLD, KINDS, RAINBOW, TINTS, Card, CardWheel, forbidden_card
from src.kibo.encounter import Encounter, Sight
if __package__:
    from .card_fixtures import inventory
else:
    from card_fixtures import inventory


class CardTests(TestCase):
    def setUp(self):
        self.basic = Card("low", "standard", 1, 4)
        self.stock = Card("many", "standard", 1, 8)
        self.high = Card("high", "standard", 2, 200)
        self.gold = Card("gold", "gold", 3, 500)
        self.rainbow = Card("rare", "rainbow", 4, 999)
        self.wheel = inventory((self.basic, self.stock, self.high, self.gold, self.rainbow), "many")
        self.sight = Sight(1, 2, "fls", "site", "spawn", "entity", "500043", 10., kind="异色",
                           locked=True, world=True, at_site=True, passive_team=True, no_pending_damage=True,
                           non_damaging=True, aimed=True, bag_space=True, free_cards=8, wheel=self.wheel)
        self.encounter = Encounter(1, 2, "fls", "site", "500043", include_family=True)

    def test_sort_independent_of_slot_and_never_rainbow(self):
        for cards in permutations(self.wheel.cards):
            self.assertEqual(replace(self.wheel, cards=cards).preferred(), self.stock)
        self.assertTrue(self.wheel.ready())
        for selected in ("low", "high", "gold", "rare"):
            self.assertFalse(replace(self.wheel, selected=selected).ready())
        tied = replace(self.basic, count=8)
        self.assertTrue(CardWheel((tied, self.stock), "many", True).ready())
        self.assertTrue(CardWheel((self.gold, self.rainbow), "gold", True).ready())

    def test_known_forbidden_card_cannot_be_mislabelled_or_hidden_by_stock(self):
        for key in ("幻彩的星结卡", "幻　彩星结卡", "彩色卡", "1000091",
                    "物品１００００９１", "RaiNbow", "幻\u200b彩", " "):
            for kind in ("standard", "gold"):
                with self.subTest(key=key, kind=kind):
                    wrong = Card(key, kind, 3, 9999)
                    self.assertIsNone(CardWheel((wrong,), key, True).preferred())
                    self.assertIsNone(CardWheel((self.stock, replace(wrong, count=0)), "many", True).preferred())
        wheel = inventory((*self.wheel.cards[:-1], replace(self.rainbow, key="幻彩的星结卡")), "many")
        self.assertTrue(wheel.ready_for_capture(8))
        self.assertFalse(replace(wheel, selected="幻彩的星结卡").ready())

    def test_normalised_duplicate_identity_must_not_compete_on_stock(self):
        for key in ("ｍａｎｙ", "MANY", "m a n y", "many "):
            conflicting = replace(self.stock, key=key, count=999)
            self.assertIsNone(CardWheel((self.stock, conflicting), key, True).preferred())

    def test_no_fallback_when_empty_or_unconfirmed(self):
        for wheel in (None, replace(self.wheel, confirmed=False), replace(self.wheel, selected="absent"),
                      CardWheel((self.rainbow,), "rare", True),
                      CardWheel((replace(self.basic, count=0), self.rainbow), "rare", True),
                      CardWheel((self.stock, self.stock), "many", True)):
            self.assertIsNone(self.encounter.intent(replace(self.sight, wheel=wheel), 10.))
        for change in (dict(kind="?"), dict(rarity=None), dict(rarity=0), dict(count=True),
                       dict(count=-1), dict(count="999"), dict(key="")):
            wheel = CardWheel((self.stock, replace(self.rainbow, **change)), "many", True)
            self.assertIsNone(wheel.preferred())

    def test_incomplete_or_conflicting_inventory_blocks_capture(self):
        for n in range(1, 5):
            group = (self.stock, self.basic, self.high, self.gold)[:n]
            wheel = replace(self.wheel, cards=group)
            self.assertTrue(wheel.ready())
            self.assertIsNone(self.encounter.intent(replace(self.sight, wheel=wheel), 10.))
        for stock in (1, 7, 9, True, 8., None):
            self.assertIsNone(self.encounter.intent(replace(self.sight, free_cards=stock), 10.))
        self.assertEqual(self.encounter.intent(self.sight, 10.), "capture")

    def test_recheck_before_throw(self):
        for wheel in (self.wheel, replace(self.wheel, selected="rare"),
                      replace(self.wheel, cards=(replace(self.stock, count=7),)), None):
            encounter = Encounter(1, 2, "fls", "site", "500043")
            frames = iter(replace(self.sight, frame=10.+index*.06, wheel=current)
                          for index, current in enumerate((self.wheel, self.wheel, self.wheel, wheel)))
            port = EncounterPort(encounter, lambda: next(frames), lambda: 10.2, lambda: True)
            try:
                for _ in range(3):
                    port.step()
                self.assertEqual(port.capture_cards, ["many"] if wheel is self.wheel else [])
                self.assertEqual(encounter.throws, len(port.capture_cards))
            finally:
                port.stop()

    def test_pending_attack_and_stale_frames_cannot_override_special(self):
        ordinary = replace(self.sight, kind="ordinary", isolated_normal=True, known_clear=True,
                           single_target=True, skill_ready=True)
        self.encounter.pending = ("attack", ordinary.identity, 9.9)
        self.assertIsNone(self.encounter.observe(self.sight, 10.))
        self.assertTrue(self.encounter.closed)
        self.assertIsNone(self.encounter.pending)
        for result in ("hit", "defeated"):
            self.assertFalse(self.encounter.acknowledge(ordinary.identity, result, 10.1, 10.1))
        self.assertFalse(self.encounter.completed)
        for stamp in (9.95, 10.4, 10.5, 10.6):
            self.assertIsNone(self.encounter.observe(replace(ordinary, frame=stamp), max(stamp, 10.1)))
        self.assertTrue(self.encounter.protected)

    def test_family_switch_clears_attack_votes(self):
        for stamp in (9.84, 9.92):
            ordinary = replace(self.sight, frame=stamp, kind="ordinary", isolated_normal=True,
                               known_clear=True, single_target=True, skill_ready=True)
            self.assertIsNone(self.encounter.observe(ordinary, stamp))
        self.assertIsNone(self.encounter.observe(replace(self.sight, species="500045"), 10.))
        self.assertTrue(self.encounter.protected)
        self.assertEqual(len(self.encounter.samples), 1)


class KindTests(TestCase):
    """九种能自动用的星结卡。编号是背包里的道具编号，颜色就是设置里「最高用到」的那五档。"""

    def test_rainbow_is_not_in_the_table(self):
        self.assertEqual(len(KINDS), 9)
        self.assertNotIn(RAINBOW, KINDS)
        self.assertTrue(forbidden_card(RAINBOW))
        self.assertFalse([kind.name for kind in KINDS.values() if forbidden_card(kind.key) or forbidden_card(kind.name)])

    def test_stronger_cards_never_have_a_lower_colour(self):
        order = sorted(KINDS.values(), key=lambda kind: kind.power)
        self.assertEqual([kind.tint for kind in order], sorted(kind.tint for kind in order))
        self.assertEqual({kind.tint for kind in order}, set(range(len(TINTS))))
        self.assertEqual(len({kind.power for kind in order}), 9)
        self.assertEqual([kind.key for kind in order if kind.tint == BLUE], ["1000003", "1000008"])
        self.assertEqual(order[-1].tint, GOLD)

    def test_the_old_wheel_accepts_the_table(self):
        cards = tuple(Card(kind.key, "gold" if kind.tint == GOLD else "standard", kind.tint, 5) for kind in KINDS.values())
        wheel = CardWheel((*cards, Card(RAINBOW, "rainbow", GOLD + 1, 5)), "1000009", True)
        self.assertEqual(wheel.preferred().key, "1000001")

"""群落循环仅用内存假时钟、合成观察和已有 EncounterPort 的模拟事件。"""
from dataclasses import FrozenInstanceError, replace
from math import inf, nan
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from apmap.bsm.kibo_catch import CatchFrame
from src.kibo import habitat_cycle as cycle, susu
from src.kibo.camera import EncounterPort
from src.kibo.capture_cards import CARD_NOTICE, CardWheel
from src.kibo.encounter import Sight
from src.kibo.habitat_patrol import Targets
from src.kibo.lineage import SPECIES
from src.kibo.patrol import Hold

SITE = susu.SusuPoint("site~500043~1~2", "小浮蝶", "kiboHabitat", "500043", None, "xysg", 80., 90., None)
POLICY = Targets("500043", False, (SITE.region, SITE.sid))
BASE = Sight(12, 31, SITE.region, SITE.sid, "刷新一", "目标一", SITE.sub, 10.,
             kind="ordinary", locked=True, world=True, at_site=True, passive_team=True,
             no_pending_damage=True, isolated_normal=True, known_clear=True, single_target=True, skill_ready=True)
SPECIAL = replace(BASE, target="特殊", kind="异色", isolated_normal=False, known_clear=False,
                  non_damaging=True, aimed=True, bag_space=True, free_cards=9, wheel=cycle._sample_wheel())


class Fixture:
    def __init__(self, *items, policy=POLICY, point=SITE):
        self.t = 10.
        self.reads = 0
        self.releases = 0
        self.batches = []
        self.items = items or (BASE,)
        self.replies = []
        self.active = True
        self.stopped = False
        self.change = lambda batch: batch
        self.response = lambda result: result
        self.cycle = cycle.HabitatCycle(
            point, policy, 12, 31, clock=lambda: self.t, read_scene=self.read, feedback=self.feedback,
            active=lambda: self.active, release=self.release, stopped=lambda: self.stopped)

    def read(self):
        self.reads += 1
        self.t += .08
        batch = cycle.Scene(tuple(replace(s, frame=self.t) for s in self.items), complete=True, refreshed=True)
        batch = self.change(batch)
        self.batches.append(batch)
        return batch

    def feedback(self, action, identity):
        self.t += .1
        self.replies.append((action, identity))
        self.items = tuple(s for s in self.items if s.identity != identity)
        name = SPECIES[identity[6]][0]
        result = "defeated" if action == "attack" else CatchFrame(True, True, "异色", "异色"+name)
        return self.response(cycle.Feedback(identity, self.t, result))

    def release(self):
        self.releases += 1


class PlanAndStopTests(TestCase):
    def test_plan_binds_one_site_and_freezes_only_reciprocal_family(self) -> None:
        targets = Targets("500044", True)
        f = Fixture(BASE, replace(BASE, target="其它普通", species="500046"), policy=targets)
        plan = f.cycle.plan
        self.assertEqual(plan.point, SITE)
        self.assertIsNot(plan.point, SITE)
        self.assertEqual(plan.targets, replace(targets, site=(SITE.region, SITE.sid)))
        self.assertEqual(targets.site, ())
        self.assertEqual(plan.allowed, targets.allowed)
        self.assertIn("500043", plan.allowed)
        self.assertNotIn("500046", plan.allowed)
        self.assertEqual(plan.interval, 600.)
        self.assertFalse(plan.executable)
        self.assertRaises(FrozenInstanceError, setattr, plan, "executable", True)
        self.assertRaises(FrozenInstanceError, setattr, plan, "interval", 1.)
        self.assertEqual(f.cycle.run_round(), cycle.Round(10., ("attack",), False))
        self.assertEqual(f.replies, [("attack", BASE.identity)])
        self.assertEqual(f.cycle.next_at, 10. + plan.interval)

    def test_plan_refuses_missing_invalid_or_prebound_other_site(self) -> None:
        for point, policy in ((None, POLICY), (SITE, None), (SITE, Targets()),
                              (replace(SITE, x=nan), POLICY), (replace(SITE, category="eggNest"), POLICY),
                              (SITE, Targets("500044")), (SITE, Targets("500046", True)),
                              (SITE, replace(POLICY, site=("fls", SITE.sid))),
                              (SITE, replace(POLICY, site=(SITE.region, "另一处")))):
            with self.subTest(point=point, policy=policy), self.assertRaises(Hold):
                cycle.CyclePlan(point, policy)

    def test_broken_reverse_link_cannot_be_used_or_carried_to_next_round(self) -> None:
        policy = Targets("500044", True)
        f = Fixture(policy=policy)
        f.cycle.run_round()
        f.t = f.cycle.next_at
        f.items = (replace(BASE, spawn="新刷新"),)
        row = SPECIES["500043"]
        with patch.dict(SPECIES, {"500043": (*row[:4], "", *row[5:])}):
            self.assertRaises(Hold, cycle.CyclePlan, SITE, policy)
            self.assertRaises(Hold, f.cycle.run_round)
        self.assertTrue(f.cycle.closed)
        self.assertRaises(Hold, f.cycle.run_round)
        self.assertEqual((f.reads, len(f.replies), f.releases), (5, 1, 2))

    def test_stop_before_poll_or_during_wait_never_starts_another_round(self) -> None:
        for first in (False, True):
            f = Fixture()
            if first:
                f.cycle.run_round()
            f.cycle.stop()
            f.cycle.stop()
            f.t = 1810.
            self.assertTrue(f.cycle.closed)
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((f.reads, len(f.replies), f.releases), (5, 1, 1) if first else (0, 0, 0))

    def test_stop_during_fourth_confirmation_or_feedback_latches_only_pending(self) -> None:
        for during_feedback in (False, True):
            f = Fixture(BASE, SPECIAL)

            def read(batch: cycle.Scene) -> cycle.Scene:
                if not during_feedback and f.reads == 5:
                    f.cycle.stop()
                return batch

            def feedback(reply: cycle.Feedback) -> cycle.Feedback:
                f.cycle.stop()
                return reply

            f.change, f.response = read, feedback
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertTrue(f.cycle.closed)
            self.assertEqual(f.cycle.pending is not None, during_feedback)
            self.assertIsNone(EncounterPort._owner)
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((f.reads, f.releases), (5, 1))
            self.assertEqual(f.replies, [("capture", SPECIAL.identity)] if during_feedback else [])

    def test_mixed_binding_conflict_or_unclear_bystander_vetoes_the_round(self) -> None:
        other = replace(BASE, species="500046", target="旁侧")
        for bad in (replace(other, session=13), replace(other, epoch=32),
                    replace(SPECIAL, target=BASE.target), replace(other, known_clear=False)):
            f = Fixture(BASE, bad)
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((f.reads, f.replies, f.releases), (1, [], 1))
            self.assertTrue(f.cycle.closed)

    def test_card_warning_uses_shared_rule_before_rehearsal_and_invalid_callbacks_hold(self) -> None:
        events: list[str] = []
        with patch.object(susu, "load", return_value=SimpleNamespace(points=[SITE])) as catalog:
            self.assertRaises(Hold, cycle.rehearse_cycle, SITE, POLICY, stopped=None)
            self.assertRaises(Hold, cycle.rehearse_cycle, SITE, POLICY, progress=None)
            catalog.assert_not_called()
            report = cycle.rehearse_cycle(SITE, POLICY, progress=events.append)
        self.assertEqual(len(events), 2)
        self.assertIn(CARD_NOTICE, events[0])
        self.assertIn("不会使用彩色星结卡", events[0])
        self.assertIn("单体击杀", report.summary())
        self.assertIn("特殊优先捕捉", report.summary())
        self.assertEqual((report.executable, report.defeated, report.caught), (False, 0, 0))


class TimingTests(TestCase):
    def test_incomplete_ports_or_invalid_binding_rejected_before_poll(self):
        def unused():
            self.fail("无效任务不应调用端口")
        ports = dict.fromkeys(("clock", "read_scene", "feedback", "active", "release", "stopped"), unused)
        for key in ports:
            self.assertRaises(Hold, cycle.HabitatCycle, SITE, POLICY, 12, 31, **{**ports, key: None})
        for session, epoch in ((True, 1), (1, True), (0, 31), (12, -1), ("12", 31)):
            self.assertRaises(Hold, cycle.HabitatCycle, SITE, POLICY, session, epoch, **ports)

    def test_exact_deadline_uses_start_not_previous_receipt(self):
        f = Fixture()
        self.assertEqual(f.cycle.run_round(), cycle.Round(10., ("attack",), False))
        self.assertEqual((f.reads, f.releases, f.cycle.next_at), (5, 1, 610.))
        f.t = 609.999999
        self.assertIsNone(f.cycle.run_round())
        self.assertEqual((f.reads, f.releases), (5, 1))
        f.t = 610.
        f.items = (replace(BASE, spawn="新批次"),)
        self.assertEqual(f.cycle.run_round().started, 610.)
        self.assertEqual((f.reads, f.releases, f.cycle.next_at), (10, 2, 1210.))
        self.assertIsNone(f.cycle.pending)

    def test_missed_intervals_do_not_catch_up(self):
        f = Fixture()
        f.cycle.run_round()
        f.items = (replace(BASE, spawn="新批次"),)
        f.t = 1877.
        self.assertEqual(f.cycle.run_round().started, 1877.)
        self.assertEqual(f.cycle.next_at, 2477.)
        self.assertIsNone(f.cycle.run_round())
        self.assertEqual(len(f.replies), 2)

    def test_guard_failure_between_rounds_is_terminal(self):
        f = Fixture()
        f.cycle.run_round()
        f.t, f.active = 500., False
        self.assertRaises(Hold, f.cycle.run_round)
        f.t, f.active = 610., True
        f.items = (replace(BASE, spawn="新批次"),)
        self.assertRaises(Hold, f.cycle.run_round)
        self.assertEqual((len(f.replies), f.reads, f.releases), (1, 5, 2))

    def test_late_callback_cannot_reenter_or_release_owner_or_competing_cycle(self):
        f, other = Fixture(), Fixture()
        def reenter(reply):
            for nested in (f, other):
                with self.assertRaisesRegex(Hold, "并发"):
                    nested.cycle.run_round()
                self.assertEqual(nested.releases, 0)
            self.assertIsNotNone(f.cycle.pending)
            return reply
        f.response = reenter
        self.assertEqual(f.cycle.run_round().actions, ("attack",))
        self.assertEqual((len(f.replies), f.releases, other.reads), (1, 1, 0))
        self.assertEqual(other.cycle.run_round().actions, ("attack",))

    def test_bad_clock_stops_permanently_even_while_waiting(self):
        for value in (9., nan, inf, True, "10"):
            with self.subTest(value=value):
                f = Fixture()
                f.cycle.run_round()
                f.t = value
                self.assertRaises(Hold, f.cycle.run_round)
                self.assertTrue(f.cycle.closed)
                f.t = 800.
                self.assertRaises(Hold, f.cycle.run_round)
                self.assertEqual((f.reads, f.releases), (5, 2))

    def test_stale_batch_is_not_refreshed_by_elapsed_time(self):
        for new in (BASE, replace(BASE, target="另一个"), replace(BASE, spawn="新批次")):
            f = Fixture()
            f.cycle.run_round()
            f.t = 610.
            f.items = (new,)
            if new.spawn != BASE.spawn:
                f.change = lambda batch: replace(batch, refreshed=False)
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((len(f.replies), f.releases), (1, 2))
            self.assertTrue(f.cycle.closed)

    def test_cancel_before_or_during_poll(self):
        for when in (0, 1, 4, 5):
            f = Fixture()
            f.stopped = when == 0
            def cancel(batch):
                f.stopped = f.reads == when
                return batch
            f.change = cancel
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertTrue(f.cycle.closed)
            self.assertEqual((f.reads, f.releases, f.replies), (when, 1, []))

    def test_no_session_or_controller_may_disturb_busy_port(self):
        other = EncounterPort(POLICY.encounter(SITE, 12, 31), lambda: BASE, lambda: 10., lambda: True)
        try:
            self.assertIsNone(other.step())
            f = Fixture()
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((f.releases, f.replies), (1, []))
            self.assertIs(EncounterPort._owner, other)
        finally:
            other.stop()

    def test_original_four_reads_cannot_count_census_or_compress_confirmation(self):
        for step in (.04, .251):
            f = Fixture()
            def sparse(batch):
                f.t = 10. + f.reads * step
                return replace(batch, sights=(replace(BASE, frame=f.t),))
            f.change = sparse
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((f.releases, f.replies), (1, []))
            self.assertTrue(f.cycle.closed)
            self.assertIsNone(EncounterPort._owner)


class SelectionTests(TestCase):
    def test_unrelated_normal_skipped_and_family_explicit(self):
        sibling = replace(BASE, species="500044")
        for policy, expected in ((POLICY, ()), (replace(POLICY, family=True), ("attack",))):
            f = Fixture(sibling, policy=policy)
            self.assertEqual(f.cycle.run_round().actions, expected)
            self.assertEqual(len(f.replies), len(expected))
        self.assertRaises(Hold, Fixture, policy=Targets())
        self.assertRaises(Hold, Fixture, policy=Targets("500044"))
        self.assertRaises(Hold, Fixture, policy=Targets("500043", site=("fls", SITE.sid)))

    def test_multiple_entities_per_spawn_deduplicated_by_entire_identity(self):
        another = replace(BASE, target="第二只")
        f = Fixture(BASE, BASE, another)
        self.assertEqual(f.cycle.run_round().actions, ("attack", "attack"))
        self.assertEqual(f.replies, [("attack", BASE.identity), ("attack", another.identity)])
        self.assertEqual((f.reads, f.releases), (9, 1))

    def test_special_any_species_wins_in_both_orders_and_no_normal_afterwards(self):
        outside = replace(SPECIAL, species="500046")
        for items in ((BASE, outside), (outside, BASE), (outside, outside, BASE)):
            f = Fixture(*items)
            result = f.cycle.run_round()
            self.assertTrue(result.protected)
            self.assertEqual(f.replies, [("capture", outside.identity)])
            self.assertEqual(f.reads, 5)

    def test_unknown_suspect_mixed_time_or_contradiction_stops_entire_batch(self):
        for bad in (replace(BASE, target="未知", kind="unknown"), replace(BASE, kind="疑似"),
                    replace(BASE, session=True), replace(BASE, species="unknown"),
                    replace(BASE, site="other"), replace(BASE, epoch=32), replace(BASE, region="fls"),
                    replace(BASE, world=False), replace(BASE, at_site=False), replace(BASE, no_pending_damage=False),
                    replace(BASE, passive_team=False), replace(BASE, target=SPECIAL.target),
                    replace(BASE, target=""), replace(BASE, spawn=" ")):
            f = Fixture(SPECIAL, bad)
            with self.subTest(bad=bad), self.assertRaises(Hold):
                f.cycle.run_round()
            self.assertEqual((f.releases, f.replies), (1, []))
        for change in (lambda batch: None, lambda batch: replace(batch, sights=()),
                       lambda batch: replace(batch, complete=1),
                       lambda batch: replace(batch, sights=(batch.sights[0], BASE)),
                       lambda batch: replace(batch, sights=(replace(BASE, frame=nan),))):
            f = Fixture()
            f.change = change
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual(f.replies, [])

    def test_special_arrives_during_fourth_confirmation(self):
        f = Fixture()
        def more(batch):
            if f.reads == 5:
                return replace(batch, sights=batch.sights+(replace(SPECIAL, frame=f.t),))
            return batch
        f.change = more
        self.assertRaises(Hold, f.cycle.run_round)
        self.assertEqual((f.reads, f.releases, f.replies), (5, 1, []))
        self.assertIsNone(EncounterPort._owner)

    def test_evidence_follows_id_not_list_order_and_rechecks_bystanders(self):
        other = replace(BASE, target="旁侧普通", species="500046")
        for conflict in (True, False):
            f = Fixture(BASE, other)
            def reorder(batch):
                a, b = batch.sights
                if conflict and f.reads == 5:
                    return replace(batch, sights=(a, replace(b, single_target=False)))
                return batch if f.reads % 2 else replace(batch, sights=(b, a))
            f.change = reorder
            if conflict:
                self.assertRaisesRegex(Hold, "全场状态", f.cycle.run_round)
                self.assertEqual(f.replies, [])
            else:
                self.assertEqual(f.cycle.run_round().actions, ("attack",))
                self.assertEqual(f.replies, [("attack", BASE.identity)])
            self.assertEqual(f.releases, 1)

    def test_scope_and_permission_change_stop_before_commit(self):
        for value in (False, None, 1, "policy", "site"):
            p, t = replace(SITE), replace(POLICY)
            f = Fixture(point=p, policy=t)
            def interrupt(batch):
                if f.reads == 4:
                    if value == "policy":
                        object.__setattr__(t, "family", True)
                    elif value == "site":
                        object.__setattr__(p, "x", 5.)
                    else:
                        f.active = value
                return batch
            f.change = interrupt
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((f.replies, f.releases), ([], 1))

    def test_outside_ordinary_ignored_but_new_special_stops_before_any_action(self):
        f = Fixture(replace(BASE, species="500046"))
        f.change = lambda batch: batch if f.reads == 1 else replace(batch, sights=(replace(SPECIAL, frame=f.t),))
        self.assertRaises(Hold, f.cycle.run_round)
        self.assertEqual((f.releases, f.reads, f.replies), (1, 2, []))

    def test_incomplete_or_changed_frame_on_any_vote_stops_without_intent(self):
        for read in range(2, 6):
            for change in (dict(locked=False), dict(single_target=False), dict(known_clear=False),
                           dict(skill_ready=False), dict(isolated_normal=False),
                           dict(epoch=99), dict(session=7), dict(target="替换"),
                           dict(spawn="新刷新"), dict(species="500044"), dict(frame=10.05)):
                f = Fixture(policy=replace(POLICY, family=True))
                def mutate(batch):
                    if f.reads == read:
                        return replace(batch, sights=(replace(batch.sights[0], **change),))
                    return batch
                f.change = mutate
                with self.subTest(read=read, change=change), self.assertRaises(Hold):
                    f.cycle.run_round()
                self.assertEqual((f.replies, f.releases), ([], 1))
                self.assertIsNone(EncounterPort._owner)

    def test_first_census_problems_cannot_be_repaired_by_later_votes(self):
        other = CardWheel.from_pages(tuple(replace(p, batch=4) for p in SPECIAL.wheel.pages))
        for item, change in ((BASE, dict(locked=False)), (BASE, dict(skill_ready=False)),
                             (SPECIAL, dict(wheel=None)), (SPECIAL, dict(wheel=other)),
                             (SPECIAL, dict(bag_space=False)), (SPECIAL, dict(free_cards=1))):
            f = Fixture(item)
            def initial(batch):
                return replace(batch, sights=(replace(batch.sights[0], **change),)) if f.reads == 1 else batch
            f.change = initial
            with self.subTest(change=change), self.assertRaises(Hold):
                f.cycle.run_round()
            self.assertEqual((f.releases, f.replies), (1, []))

    def test_false_duplicates_never_substitute_for_typed_evidence(self):
        for key, value in (("locked", 1), ("bag_space", 0), ("free_cards", False), ("known_clear", None)):
            f = Fixture(BASE, replace(BASE, **{key: value}))
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((f.releases, f.replies), (1, []))


class CardsAndFeedback(TestCase):
    def test_bystander_inventory_cannot_contradict_capture_or_authorize_rainbow(self):
        wheel = SPECIAL.wheel
        rainbow = CardWheel.from_pages(tuple(replace(p, equipped="彩") for p in wheel.pages))
        self.assertIsNotNone(rainbow)
        for other in (replace(BASE, wheel=rainbow, free_cards=99),
                      replace(BASE, wheel=wheel, free_cards=8)):
            for items in ((SPECIAL, other), (other, SPECIAL)):
                f = Fixture(*items)
                with self.assertRaises(Hold):
                    f.cycle.run_round()
                self.assertEqual((f.replies, f.releases), ([], 1))
                self.assertIsNone(f.cycle.pending)
        f = Fixture(replace(BASE, wheel=wheel, free_cards=9), SPECIAL)
        self.assertEqual(f.cycle.run_round().actions, ("capture",))

    def test_rainbow_names_and_number_cannot_pose_as_common_even_with_high_stock(self):
        for alias in ("幻彩的星结卡", "彩 色 星结卡", "１００００９１", "Rainbow"):
            cards = tuple(replace(c, key=alias, rarity=0, count=999) if c.key == "丁" else c
                          for c in SPECIAL.wheel.cards)
            pages = tuple(replace(p, equipped=alias, cards=cards[p.offset:p.offset+5])
                          for p in SPECIAL.wheel.pages)
            wheel = CardWheel(cards, alias, True, pages)
            f = Fixture(BASE, replace(SPECIAL, wheel=wheel, free_cards=999))
            with self.subTest(alias=alias), self.assertRaises(Hold):
                f.cycle.run_round()
            self.assertEqual((f.reads, f.replies, f.releases), (1, [], 1))
            self.assertTrue(f.cycle.closed)

    def test_frame_during_last_guard_is_not_feedback_for_a_later_commit(self):
        for sight in (BASE, SPECIAL):
            f = Fixture(sight)
            # 第四拍读完后，端口先取时、再复核独占，之后才记录模拟事件。
            def slow_guard():
                if f.reads == 5 and not f.replies and EncounterPort._owner is not None:
                    f.t += .04
                return True
            f.cycle._active = slow_guard
            f.response = lambda reply: replace(reply, frame=f.cycle.pending[2]+.02)
            with self.subTest(kind=sight.kind), self.assertRaises(Hold):
                f.cycle.run_round()
            self.assertTrue(f.cycle.closed)
            self.assertEqual(f.cycle.pending[1], sight.identity)
            self.assertEqual((len(f.replies), f.releases), (1, 1))
            self.assertIsNone(EncounterPort._owner)

    def test_simultaneous_specials_with_conflicting_cards_stop_before_first_receipt(self):
        different = CardWheel.from_pages(tuple(replace(p, batch=9) for p in SPECIAL.wheel.pages))
        for change in (dict(wheel=None), dict(wheel=different), dict(free_cards=5), dict(bag_space=False)):
            f = Fixture(SPECIAL, BASE, replace(SPECIAL, target="另一只", **change))
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((f.reads, f.replies, f.releases), (1, [], 1))
            self.assertTrue(f.cycle.closed)
            self.assertIsNone(f.cycle.pending)

    def test_real_card_assembly_excludes_rainbow_selects_lowest_and_most(self):
        wheel = SPECIAL.wheel
        self.assertEqual(len(wheel.pages), 2)
        self.assertEqual(len(wheel.cards), 6)
        self.assertEqual(wheel.preferred().key, "丁")
        self.assertTrue(wheel.ready_for_capture(9))
        self.assertFalse(wheel.ready_for_capture(99))
        self.assertIsNone(CardWheel.from_pages((wheel.pages[0],)))
        self.assertIsNone(CardWheel.from_pages((wheel.pages[0], replace(wheel.pages[1], verified=False))))
        for selection in ("甲", "金", "彩"):
            bad = CardWheel.from_pages(tuple(replace(p, equipped=selection) for p in wheel.pages))
            count = next(c.count for c in bad.cards if c.key == selection)
            f = Fixture(BASE, replace(SPECIAL, wheel=bad, free_cards=count))
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((f.replies, f.releases), ([], 1))

    def test_partial_cards_or_veto_never_revert_to_attack(self):
        for change in (dict(free_cards=0), dict(free_cards=True), dict(free_cards=10),
                       dict(wheel=None), dict(wheel=replace(SPECIAL.wheel, pages=())),
                       dict(wheel=replace(SPECIAL.wheel, confirmed=False)), dict(bag_space=False),
                       dict(aimed=False), dict(non_damaging=False), dict(locked=False)):
            f = Fixture(BASE, replace(SPECIAL, **change))
            with self.subTest(change=change), self.assertRaises(Hold):
                f.cycle.run_round()
            self.assertEqual((f.replies, f.releases), ([], 1))
            self.assertTrue(f.cycle.closed)

    def test_new_card_batch_at_fourth_vote_cannot_inherit_prior_votes(self):
        f = Fixture(SPECIAL)
        second = CardWheel.from_pages(tuple(replace(p, batch=3) for p in SPECIAL.wheel.pages))
        def replace_batch(batch):
            if f.reads == 5:
                return replace(batch, sights=(replace(batch.sights[0], wheel=second),))
            return batch
        f.change = replace_batch
        self.assertRaises(Hold, f.cycle.run_round)
        self.assertEqual((f.reads, f.releases, f.replies), (5, 1, []))
        self.assertIsNone(EncounterPort._owner)

    def test_two_specials_need_separate_inventory_and_fresh_observations(self):
        for fresh in (False, True):
            second = replace(SPECIAL, target="特殊二", kind="rare_kibo")
            f = Fixture(BASE, SPECIAL, second)
            def recheck(reply):
                if fresh and len(f.replies) == 1:
                    wheel = CardWheel.from_pages(tuple(replace(p, batch=9) for p in SPECIAL.wheel.pages))
                    f.items = (BASE, replace(second, wheel=wheel))
                return reply
            f.response = recheck
            if fresh:
                self.assertEqual(f.cycle.run_round().actions, ("capture", "capture"))
                self.assertEqual(f.reads, 9)
            else:
                self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual([a for a, _ in f.replies], ["capture"]*(2 if fresh else 1))
            self.assertEqual(f.releases, 1)

    def test_new_round_cannot_reuse_a_consumed_inventory_batch(self):
        f = Fixture(SPECIAL)
        self.assertTrue(f.cycle.run_round().protected)
        f.t = 610.
        f.items = (replace(SPECIAL, spawn="新批次"),)
        self.assertRaisesRegex(Hold, "清单已使用", f.cycle.run_round)
        self.assertEqual((f.releases, f.replies), (2, [("capture", SPECIAL.identity)]))

    def test_missing_stale_late_or_wrong_receipt_latches_unresolved(self):
        for bad in (lambda r: None, lambda r: replace(r, frame=nan), lambda r: replace(r, frame=r.frame+1.),
                    lambda r: replace(r, frame=r.frame-.1), lambda r: replace(r, outcome="hit"),
                    lambda r: replace(r, outcome="caught"), lambda r: replace(r, identity=SPECIAL.identity),
                    lambda r: replace(r, identity=(True, *r.identity[1:]))):
            f = Fixture()
            f.response = bad
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual(f.cycle.pending[:2], ("attack", BASE.identity))
            self.assertTrue(f.cycle.closed)
            self.assertIsNone(EncounterPort._owner)
            f.t += 1200.
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual((len(f.replies), f.releases), (1, 1))

    def test_confirmation_deadline_and_receipt_age_checked_separately(self):
        for duration, age, ok in ((8., .25, True), (8.001, 0., False), (1., .251, False)):
            f = Fixture()
            def delay(reply):
                f.t = f.cycle.pending[2] + duration
                return replace(reply, frame=f.t-age)
            f.response = delay
            if ok:
                self.assertEqual(f.cycle.run_round().actions, ("attack",))
                self.assertIsNone(f.cycle.pending)
            else:
                self.assertRaises(Hold, f.cycle.run_round)
                self.assertIsNotNone(f.cycle.pending)
            self.assertEqual(f.releases, 1)

    def test_elapsed_guard_after_last_sample_or_receipt_cannot_be_ignored(self):
        for after_feedback in (False, True):
            f = Fixture()
            calls = 0
            def guard():
                nonlocal calls
                if f.reads == 5 and bool(f.replies) == after_feedback:
                    calls += 1
                    if calls == 2:
                        f.t += .251
                return True
            f.cycle._active = guard
            self.assertRaisesRegex(Hold, "复核时间超限", f.cycle.run_round)
            self.assertEqual((len(f.replies), f.releases), (int(after_feedback), 1))
            self.assertEqual(f.cycle.pending is not None, after_feedback)
            self.assertIsNone(EncounterPort._owner)

    def test_capture_needs_original_catch_frame_with_matching_identity_prefix_and_name(self):
        for bad in ("caught", "escaped", CatchFrame(False), CatchFrame(True, False, "异色", "异色小浮蝶"),
                    CatchFrame(True, True, "异色", "异色浮蝶"), CatchFrame(True, True, "星彩", "星彩小浮蝶"),
                    CatchFrame(True, True, "", "小浮蝶")):
            f = Fixture(BASE, SPECIAL)
            f.response = lambda r: replace(r, outcome=bad)
            self.assertRaises(Hold, f.cycle.run_round)
            self.assertEqual(f.cycle.pending[:2], ("capture", SPECIAL.identity))
            self.assertEqual((len(f.replies), f.releases), (1, 1))
            self.assertIsNone(EncounterPort._owner)

    def test_disconnected_or_cancelled_during_feedback_always_releases(self):
        for reason in ("cancel", "inactive", "io"):
            f = Fixture()
            def fail(reply):
                if reason == "cancel":
                    f.stopped = True
                elif reason == "inactive":
                    f.active = False
                else:
                    raise OSError("合成中断")
                return reply
            f.response = fail
            self.assertRaises(OSError if reason == "io" else Hold, f.cycle.run_round)
            self.assertTrue(f.cycle.closed)
            self.assertIsNotNone(f.cycle.pending)
            self.assertIsNone(EncounterPort._owner)
            self.assertEqual(f.releases, 1)

    def test_release_failure_does_not_leave_an_owner_or_start_new_round(self):
        f = Fixture()
        f.cycle._release = lambda: False
        self.assertRaisesRegex(Hold, "松键", f.cycle.run_round)
        self.assertTrue(f.cycle.closed)
        self.assertIsNone(EncounterPort._owner)
        self.assertIsNone(f.cycle.pending)
        self.assertEqual(Fixture().cycle.run_round().actions, ("attack",))


class RehearsalTests(TestCase):
    def test_progress_cannot_reenter_between_rounds_or_leak_lock_on_error(self):
        other = Fixture()
        events = []
        def nested(text):
            events.append(text)
            with self.assertRaisesRegex(Hold, "并发"):
                cycle.rehearse_cycle(SITE, POLICY)
            with self.assertRaisesRegex(Hold, "并发"):
                other.cycle.run_round()
            if len(events) == 2:
                raise RuntimeError("进度接收者已结束")
        with patch.object(susu, "load", return_value=SimpleNamespace(points=[SITE])) as load:
            with self.assertRaisesRegex(RuntimeError, "进度接收者"):
                cycle.rehearse_cycle(SITE, POLICY, progress=nested)
            self.assertEqual((load.call_count, other.reads, other.releases), (1, 0, 0))
        self.assertEqual(other.cycle.run_round().actions, ("attack",))

    def test_both_maps_two_rounds_only_simulated_and_progress_ephemeral(self):
        for region in ("xysg", "fls"):
            p = replace(SITE, region=region)
            source = SimpleNamespace(points=[p])
            for policy in (Targets(p.sub), Targets("500044", True, (region, p.sid))):
                events = []
                with patch.object(susu, "load", return_value=source) as catalog:
                    report = cycle.rehearse_cycle(p, policy, progress=events.append)
                self.assertEqual(catalog.call_count, 2)
                self.assertEqual(report.point, p)
                self.assertEqual(report.rounds, (cycle.Round(10., ("attack",), False),
                                                  cycle.Round(610., ("capture",), True)))
                self.assertEqual((report.executable, report.defeated, report.caught), (False, 0, 0))
                self.assertTrue(all(r.executable is False for r in report.rounds))
                self.assertRaises(FrozenInstanceError, setattr, report, "executable", True)
                self.assertEqual(len(events), 2)
                self.assertTrue(all(p.name in text for text in events))
                line = report.summary()
                self.assertEqual(len(line.splitlines()), 1)
                for phrase in ("小浮蝶", cycle.REGIONS[region], "600 秒", "演练", "特殊优先", "未消耗"):
                    self.assertIn(phrase, line)
                self.assertIsNone(EncounterPort._owner)

    def test_site_species_and_catalog_must_all_match(self):
        wrong = replace(SITE, region="fls")
        for point, policy, rows in (
                (SITE, Targets(), [SITE]), (SITE, Targets("500044"), [SITE]),
                (SITE, Targets("500043", site=("xysg", "另一处")), [SITE]),
                (wrong, POLICY, [wrong]), (None, POLICY, [SITE]), (SITE, None, [SITE]),
                (SITE, POLICY, []), (SITE, POLICY, [wrong]), (SITE, POLICY, [SITE, SITE]),
                (SITE, POLICY, [replace(SITE, x=SITE.x+1.)]), (SITE, POLICY, [None]),
                (replace(SITE, y=nan), POLICY, [SITE]), (replace(SITE, name="浮蝶"), POLICY, [SITE]),
                (replace(SITE, category="eggNest"), POLICY, [SITE])):
            with self.subTest(point=point, policy=policy), patch.object(
                    susu, "load", return_value=SimpleNamespace(points=rows)), self.assertRaises(Hold):
                cycle.rehearse_cycle(point, policy, progress=lambda _: self.fail("已出现过期进度"))

    def test_catalog_changed_on_original_or_final_read(self):
        for change_original in (False, True):
            source = SimpleNamespace(points=[SITE])
            final = SimpleNamespace(points=[SITE] if change_original else [])
            def update(_):
                if change_original:
                    source.points.clear()
            with patch.object(susu, "load", side_effect=[source, final]), self.assertRaisesRegex(Hold, "目录已变化"):
                cycle.rehearse_cycle(SITE, POLICY, progress=update)
            self.assertIsNone(EncounterPort._owner)

    def test_changed_filter_or_site_cancels_the_whole_preview(self):
        for kind in ("site", "family"):
            p, policy = replace(SITE), replace(POLICY)
            def update(text):
                if "第 2 轮" in text:
                    if kind == "site":
                        object.__setattr__(p, "sid", "其他群落")
                    else:
                        object.__setattr__(policy, "family", True)
            with patch.object(susu, "load", return_value=SimpleNamespace(points=[p])), self.assertRaises(Hold):
                cycle.rehearse_cycle(p, policy, progress=update)
            self.assertIsNone(EncounterPort._owner)

    def test_cancel_before_load_or_during_either_round(self):
        for cancel_at in (0, 1, 2):
            events = []
            with patch.object(susu, "load", return_value=SimpleNamespace(points=[SITE])) as load:
                with self.assertRaisesRegex(Hold, "取消"):
                    cycle.rehearse_cycle(SITE, POLICY, stopped=lambda: len(events) == cancel_at,
                                         progress=events.append)
                self.assertEqual(load.call_count, int(cancel_at != 0))
            self.assertEqual(len(events), cancel_at)
            self.assertIsNone(EncounterPort._owner)

    def test_real_time_rollback_and_timeout_in_spite_of_compressed_clock(self):
        for late in (19.99, 20.+cycle.habitat_round.ROUND_SECONDS, inf, nan):
            events = []
            fake = SimpleNamespace(monotonic=lambda: late if events else 20.)
            with patch.object(cycle, "time", fake), patch.object(
                    susu, "load", return_value=SimpleNamespace(points=[SITE])), self.assertRaises(Hold):
                cycle.rehearse_cycle(SITE, POLICY, progress=events.append)
            self.assertEqual(len(events), 1)
            self.assertIsNone(EncounterPort._owner)

    @skipUnless(susu.MAP_FILE.is_file(), "未随包提供公开点位目录")
    def test_bundled_public_habitat(self):
        point = next(p for p in susu.load().points if p.category == "kiboHabitat"
                     and p.sub == "500043" and p.region == "xysg")
        report = cycle.rehearse_cycle(point, Targets("500044", True, (point.region, point.sid)))
        self.assertEqual(report.point, point)
        self.assertFalse(report.executable)
        self.assertEqual(report.rounds[1].actions, ("capture",))

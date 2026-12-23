from dataclasses import replace
from types import SimpleNamespace
import unittest
from src.kibo.lineage import GroupTarget, SPECIES, lineage, attackable
from src.kibo.encounter import Encounter, Sight
from src.kibo.camera import EncounterPort
from src.kibo.capture_cards import Card
if __package__:
    from .card_fixtures import inventory
else:
    from card_fixtures import inventory


class Family(unittest.TestCase):
    def setUp(self):
        self.site=SimpleNamespace(category="kiboHabitat",region="fls",sid="group",name="幻蝶",sub="500045")
        self.target=GroupTarget.select(self.site)
        self.state=Sight(1,2,"fls","group","spawn","entity","500043",10.,
                         kind="ordinary",locked=True,world=True,at_site=True,passive_team=True,
                         no_pending_damage=True,isolated_normal=True,known_clear=True,
                         single_target=True,skill_ready=True,aimed=True,bag_space=True,free_cards=1,
                         non_damaging=True,wheel=inventory((Card("a","standard",1,1),Card("b","standard",1,0),
                                   Card("c","standard",2,3),Card("d","gold",3,6),Card("e","rainbow",4,9)),"a"))

    def test_chain(self):
        ids=("500043","500044","500045","500185")
        self.assertEqual(self.target.ids,ids)
        self.assertEqual(self.target.description,"小浮蝶 → 浮蝶 → 幻蝶 → 森彩灵蝶")
        for sid in ids:
            self.assertEqual(lineage(sid,True),ids)
            self.assertEqual(lineage(sid),(sid,))
        for sid in SPECIES:
            for other in lineage(sid,True):
                self.assertEqual(lineage(sid,True),lineage(other,True))
        self.assertEqual(len({lineage(sid,True) for sid in SPECIES if len(lineage(sid,True))>1}),69)
        self.assertTrue(any(len(lineage(k,True))>1 and p[4] and SPECIES[p[4]][2]>p[2]+1
                            for k,p in SPECIES.items()))

    def test_no_side_branch_or_merge(self):
        table={"a":("a",1,1,"","b",0,True), "b":("b",1,2,"a","",0,True),
               "c":("c",1,2,"a","",0,True), "d":("d",1,1,"","b",0,True)}
        self.assertEqual(lineage("b",True,table=table),("a","b"))
        for sid in ("c","d"):
            self.assertEqual(lineage(sid,True,table=table),(sid,))
        table["b"]=("b",2,2,"a","",0,True)
        self.assertEqual(lineage("a",True,table=table),("a",))

    def test_unknown_never_widens(self):
        for attr,value in (("sub","5001341"),("sub","500043"),("category","boss"),("region","xll")):
            with self.assertRaises(ValueError):
                GroupTarget.select(SimpleNamespace(**(vars(self.site)|{attr:value})))
        self.assertEqual(lineage("5001341",True),())
        self.assertFalse(attackable("500747"))
        for sid in ("5001341","500747","not-known"):
            e=Encounter(1,2,"fls","group",sid,include_family=True)
            self.assertIsNone(e.intent(replace(self.state,species=sid),10.))

    def test_strict_scope(self):
        e=self.target.encounter(1,2)
        for sid in self.target.ids:
            self.assertEqual(e.intent(replace(self.state,species=sid),10.),"attack")
        for bad in (dict(site="other"),dict(region="xysg"),dict(epoch=3),
                    dict(species="500134"),dict(kind="unknown"),dict(species="5000431")):
            self.assertIsNone(e.intent(replace(self.state,**bad),10.))
        self.assertEqual(e.intent(replace(self.state,kind="闪光"),10.),"capture")
        self.assertIsNone(e.intent(replace(self.state,kind="异色",free_cards=0),10.))
        strict=GroupTarget.select(self.site,False).encounter(1,2)
        self.assertIsNone(strict.intent(self.state,10.))
        self.assertEqual(strict.intent(replace(self.state,species="500045"),10.),"attack")

    def test_commit_and_receipt(self):
        for last,expected in (("500043","attack"),("500185",None)):
            e=self.target.encounter(1,2)
            frames=iter([replace(self.state,frame=10+i*.08,species=sid)
                         for i,sid in enumerate(["500043"]*3+[last])])
            now=[10.]
            def read():
                s=next(frames)
                now[0]=s.frame
                return s
            port=EncounterPort(e,read,lambda:now[0],lambda:True)
            try:
                self.assertEqual([port.step() for i in range(3)],[None,None,expected])
                if expected:
                    now[0]+=.1
                    wrong=replace(self.state,species="500045").identity
                    self.assertFalse(port.receipt(wrong,"defeated",now[0]))
                    self.assertTrue(port.receipt(self.state.identity,"defeated",now[0]))
                else:
                    self.assertTrue(e.protected)
                    self.assertFalse(port.events)
            finally:
                port.stop()

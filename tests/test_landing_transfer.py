import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tools.spatial.landing_references import Reference
from tools.spatial.landing_transfer import candidate, panel, projection


def box(text, y):
    return dict(text=text, region=[.8, y-.01, .9, y+.01])


class LandingTransferTest(unittest.TestCase):
    def test_panel_requires_unique_title_and_action(self):
        boxes = [box("草原",.06), box("传 送",.92)]
        self.assertIsNotNone(panel(boxes,"草原"))
        self.assertIsNone(panel(boxes,"草原北"))
        for other in (box("草原",.06), box("传送",.92), box("消耗",.4),
                      box("支付",.3), box("未解锁",.2), box("不可传送",.7)):
            self.assertIsNone(panel(boxes+[other],"草原"))

    def test_alignment_disagreement_rejected(self):
        match = (1., (200,300), .85)
        def result(second):
            return projection([match,second], (200,300), (960,540))
        self.assertEqual(result(match), (.5,.5))
        for bad in (None,(1.,(210,300),.9),(1.,(200,300),.4),
                    (1.03,(200,300),.9),(1.,(float("nan"),300),.85)):
            self.assertIsNone(result(bad))

    @patch("tools.spatial.landing_transfer.terrain_reason",return_value="待现场核对")
    def test_distinct_runs_and_unambiguous_portal(self, terrain):
        def point(x,name):
            return SimpleNamespace(x=x,y=200,name=name,category="transfer",
                                   sub="transfer",region="xysg")
        data = SimpleNamespace(points=[point(200,"甲")])
        a,b = [Reference(run,"xysg",(200,200),1,3) for run in ("a","b")]
        def choose(refs):
            return candidate(data,"xysg",(10,10),refs,())
        self.assertIsNone(choose([a,a]))
        self.assertEqual(choose([a,b])[2],2)
        for other in (point(205,"乙"),point(2000,"甲")):
            data.points.append(other)
            self.assertIsNone(choose([a,b]))
            data.points.pop()
        terrain.return_value = "障碍"
        self.assertIsNone(choose([a,b]))

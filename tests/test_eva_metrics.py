import unittest
from qa.eva_metrics import summarize, latency, route_manifest
from qa.eva_baseline import cases


class Metrics(unittest.TestCase):
    def test_missing_stays_visible(self):
        report=summarize(cases(),[])
        self.assertEqual(report["all"]["missing"],140)
        self.assertEqual(len(report["by_group"]),9)

    def test_route_is_not_execution(self):
        manifest=route_manifest([("a","q",None),("b","w","lookup"),("c","s",None)])
        records=[dict(id=1,status="done",actual=None,diagnostics={"failure":"schema"}),
                 dict(id=2,status="done",actual="lookup",first_ms=13),dict(id=3,status="blocked")]
        total=summarize(manifest,records)["all"]
        self.assertEqual([total[k] for k in ("planned","attempted","route_matches","executed","verified")],
                         [3,2,1,0,0])
        with self.assertRaises(ValueError):
            summarize(manifest,records+records)
        records[1].update(verified=True,evidence="preview")
        with self.assertRaises(ValueError):
            summarize(manifest,records)

    def test_percentiles(self):
        self.assertEqual(latency(range(1,21)),dict(n=20,p50=10.5,p95=19,max=20))

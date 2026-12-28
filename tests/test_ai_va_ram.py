"""Chay: python -m unittest discover -s tests"""
import sys
import unittest
from pathlib import Path

import numpy as np
from sklearn.ensemble import IsolationForest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "ai-service"), str(ROOT / "scripts")]
import ai_explain  # noqa: E402
import resource_monitor as rm  # noqa: E402

LINE = '{"Name":"%s","MemUsage":"%s","CPUPerc":"%s"}'


class ExplainTest(unittest.TestCase):
    def test_dac_trung_bi_lech_dung_dau(self):
        x = np.random.default_rng(0).normal(size=(2000, 4))
        model = IsolationForest(n_estimators=100, random_state=0).fit(x)
        reasons = ai_explain.explain_anomaly(model, [[0.1, 0.0, 9.0, -0.1]], ["a", "b", "c", "d"])
        self.assertEqual(reasons[0][0], "c")
        self.assertGreater(reasons[0][1], 0)
        self.assertIn("+9.0 sigma", ai_explain.format_reasons(reasons))


class MonitorTest(unittest.TestCase):
    def test_doc_don_vi_va_bo_qua_container_tat(self):
        out = "\n".join([LINE % ("a", "256MiB / 512MiB", "1.50%"), LINE % ("b", "1GiB / 2GiB", "0.00%"),
                         LINE % ("tat", "0B / 0B", "0.00%")])
        rows = rm.parse_stats(out)
        self.assertEqual(set(rows), {"a", "b"})
        self.assertAlmostEqual(rows["a"]["ram_pct"], 50.0)
        self.assertAlmostEqual(rows["b"]["ram_mb"], 1024.0)
        self.assertIn("container_stats,container=a ram_mb=256.000", rm.to_line_protocol(rows))

    def test_thong_ke_min_tb_max(self):
        mk = lambda r: {"ram_mb": r, "limit_mb": 100.0, "ram_pct": r, "cpu_pct": 1.0}
        r = rm.summarize({"a": [mk(10.0), mk(20.0), mk(90.0)]})[0]
        self.assertEqual((r["ram_min_mb"], r["ram_tb_mb"], r["ram_max_mb"], r["ram_max_pct"]), (10.0, 40.0, 90.0, 90.0))


if __name__ == "__main__":
    unittest.main()

"""Hoc tu so do that: dac trung khong doi, loc mau dung, khong tron mo phong, model hong thi bo qua."""
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "ai-service"), str(ROOT / "scripts")]
import ai_device as ad  # noqa: E402
import train_ai_device as tr  # noqa: E402


def lamp(n=3000, amp=0.27, seed=0):
    """Tai nho 1 pha (quat/bong den ~60 W), giong so do PZEM."""
    r = np.random.default_rng(seed)
    t = np.arange(n)
    v = 221 + 2 * np.sin(t / 300) + r.normal(0, 0.4, n)
    i = amp * (1 + 0.03 * np.sin(t / 40)) + r.normal(0, 0.002, n)
    pf = 0.95 + r.normal(0, 0.004, n)
    return tr.normalize(pd.DataFrame({"time": pd.date_range("2027-01-01", periods=n, freq="s", tz="UTC"),
                                      "voltage": v, "current": i, "power_factor": pf, "power_w": v * i * pf}))


class FeatureTest(unittest.TestCase):
    def test_giong_cong_thuc_cu_cua_app(self):
        win = SimpleNamespace(prev_i_ratio=0.0, i_window=deque(maxlen=5), pf_window=deque(maxlen=5))
        hist, prev = [], 0.0
        for i, pf in [(10, .9), (12, .92), (0, 1.0), (14, .8), (15, .85), (11, .93), (9, .94)]:
            f = ad.compute_features(win, 215.0, 0.4, i, i + 1, pf, 2.2, 5000.0, 18.0, "3P4W")
            hist.append((i / 18.0, pf))
            w = hist[-5:]
            old = [215 / 220, 0.4, i / 18, (i + 1) / 18, pf, 2.2, 5000 / (3 * 220 * 18),
                   np.std([x for x, _ in w]) if len(w) > 1 else 0.0, np.mean([p for _, p in w]), abs(i / 18 - prev)]
            prev = i / 18
            np.testing.assert_allclose([f[c] for c in ad.FEATURE_COLS], old)


class CleanTest(unittest.TestCase):
    def test_bo_luc_tat_vuot_nguong_va_vua_bat(self):
        df = lamp(200)
        df.loc[50:59, "current"] = 0.0
        df.loc[100, "voltage"] = 170.0
        df.loc[150:, "time"] += pd.Timedelta(minutes=5)
        ok, dropped = tr.usable_mask(df, 10.0, tr.pick_min_current(df))
        for k in [*range(0, 5), *range(50, 65), *range(100, 106), *range(150, 155)]:
            self.assertFalse(ok[k], k)
        self.assertEqual(int(ok.sum()), 200 - 5 - 15 - 6 - 5)
        self.assertEqual(sum(dropped.values()), 31)


class TrainTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = tr.train(lamp(), "DEV_003", min_samples=1000)

    def test_tai_nho_hoc_duoc_va_bat_loi(self):
        m = self.bundle["meta"]
        self.assertLess(m["min_current_a"], 0.1)          # nguong 0.5 A cu se bo qua ca bong den
        self.assertLessEqual(m["false_alarm_rate"], tr.MAX_FALSE_ALARM)
        for kind in ("dong tang 50 %", "cos phi giam 0.2", "dong giat +-30 %"):
            hit, n = m["injected_faults"][kind]
            self.assertGreater(n, 5)
            self.assertEqual(hit, n, kind)
        # Sut ap chi lam lech 1-2 dac trung nen Isolation Forest bat kem; loi nay do luat IEC (lop 1) lo.
        self.assertIn("sut ap 15 %", m["injected_faults"])

    def test_it_du_lieu_thi_tu_choi(self):
        with self.assertRaises(SystemExit):
            tr.train(lamp(500), "DEV_003")

    def test_nap_model_rieng_va_bo_qua_tep_hong(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            tr.save(self.bundle, lamp(10), d, d / "raw")
            (d / "HONG.joblib").write_bytes(b"khong phai model")
            old = {**self.bundle, "meta": {**self.bundle["meta"], "device_id": "CU", "sklearn_version": "0.1"}}
            joblib.dump(old, d / "CU.joblib")
            self.assertEqual(list(ad.load_device_models(str(d))), ["DEV_003"])


class SourceTest(unittest.TestCase):
    def test_khong_tron_mo_phong_voi_that(self):
        with tempfile.TemporaryDirectory() as d:
            df = lamp(300)
            df["simulated"] = 1
            df.to_csv(Path(d) / "a.csv", index=False)
            argv, sys.argv = sys.argv, ["x", "--csv", str(Path(d) / "a.csv"), "--out-dir", d, "--data-dir", d]
            try:
                with self.assertRaisesRegex(SystemExit, "MO PHONG"):
                    tr.main()
            finally:
                sys.argv = argv


if __name__ == "__main__":
    unittest.main()

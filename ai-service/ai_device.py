"""Phan dung CHUNG giua luc hoc (scripts/train_ai_device.py) va luc chay (app.py).

Dac trung phai duoc tinh y het nhau o hai noi, neu lech thi model hoc mot kieu ma cham diem mot kieu.
"""
import glob
import logging
import os
import warnings

import joblib
import numpy as np
import sklearn

FEATURE_COLS = [
    "v_pu", "vuf_pct", "i_load_ratio", "i_max_ratio", "pf",
    "thd_v_pct", "p_load_ratio", "i_rolling_std", "pf_rolling_mean", "delta_i_ratio",
]
WINDOW = 5            # so mau cua cua so truot (= maxlen cua i_window / pf_window)
DEFAULT_MIN_CURRENT = 0.5

# device_id: (dong dinh muc Ie (A), kieu dau day)
DEVICE_RATING = {
    "DEV_001": (18.0, "3P4W"),
    "DEV_002": (15.0, "3P4W"),
    "DEV_003": (10.0, "1P2W"),
}


def compute_features(win, v_avg, vuf_pct, i_avg, i_max, pf, thd_v, p_w, rated_current, phase_mode) -> dict:
    """Tinh 10 dac trung cua mot mau. `win` giu prev_i_ratio, i_window, pf_window va duoc cap nhat."""
    rated_p = (3.0 if phase_mode == "3P4W" else 1.0) * 220.0 * rated_current
    i_load_ratio = i_avg / rated_current
    delta_i_ratio = abs(i_load_ratio - win.prev_i_ratio)
    win.prev_i_ratio = i_load_ratio
    win.i_window.append(i_load_ratio)
    win.pf_window.append(pf)
    return {
        "v_pu": v_avg / 220.0,
        "vuf_pct": vuf_pct,
        "i_load_ratio": i_load_ratio,
        "i_max_ratio": i_max / rated_current,
        "pf": pf,
        "thd_v_pct": thd_v,
        "p_load_ratio": p_w / rated_p if rated_p > 0 else 0.0,
        "i_rolling_std": float(np.std(win.i_window)) if len(win.i_window) >= 2 else 0.0,
        "pf_rolling_mean": float(np.mean(win.pf_window)),
        "delta_i_ratio": delta_i_ratio,
    }


def load_device_models(folder="./models/devices") -> dict:
    """{device_id: {"model", "scaler", "meta"}}. Tep hong hoac khac phien ban thi bo qua, may do dung model chung."""
    out = {}
    for path in sorted(glob.glob(os.path.join(folder, "*.joblib"))):
        name = os.path.basename(path)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                b = joblib.load(path)
            meta = b["meta"]
            if meta["features"] != FEATURE_COLS:
                raise ValueError("danh sach dac trung khong khop")
            if meta["sklearn_version"] != sklearn.__version__:
                raise ValueError(f"hoc bang scikit-learn {meta['sklearn_version']}, dang chay {sklearn.__version__}")
            float(meta["min_current_a"])
            b["model"].decision_function(b["scaler"].transform(np.zeros((1, len(FEATURE_COLS)))))
            out[meta["device_id"]] = b
            logging.info(f"[AI MODEL] {meta['device_id']} dung model RIENG ({meta['train_samples']} mau, "
                         f"nguon: {meta['data_source']}, hoc luc {meta['trained_at']}).")
        except Exception as e:
            logging.warning(f"[AI MODEL] Bo qua model rieng {name} ({e}). Thiet bi nay dung model chung.")
    return out

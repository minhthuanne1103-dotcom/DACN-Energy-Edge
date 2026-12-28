"""Giai thich VI SAO Isolation Forest cham diem bat thuong cho mot mau.

Cach lam (che tung dac trung - occlusion): lan luot dua tung dac trung ve gia tri trung binh luc
may chay binh thuong (= 0 sau StandardScaler) roi cham diem lai. Dac trung nao khi "tra ve binh
thuong" lam diem tang nhieu nhat thi dong gop nhieu nhat vao canh bao.

Gioi han: day la muc dong gop cua dac trung vao DIEM SO, khong phai chan doan nguyen nhan hong hoc.
"""

import numpy as np

FEATURE_LABELS = {
    "v_pu": "Dien ap",
    "vuf_pct": "Lech pha ap",
    "i_load_ratio": "Dong trung binh",
    "i_max_ratio": "Dong pha lon nhat",
    "pf": "cos(phi)",
    "thd_v_pct": "Song hai THD",
    "p_load_ratio": "Cong suat",
    "i_rolling_std": "Do giat dong 5s",
    "pf_rolling_mean": "cos(phi) TB 5s",
    "delta_i_ratio": "Dong thay doi dot ngot",
}


def explain_anomaly(model, x_scaled, feature_names, top: int = 3):
    """Tra ve [(ten dac trung, muc dong gop, do lech theo sigma)], dong gop lon nhat dung truoc."""
    x = np.asarray(x_scaled, dtype=float).reshape(1, -1)
    n = x.shape[1]
    variants = np.repeat(x, n + 1, axis=0)      # dong 0 = mau goc, dong i+1 = mau da che dac trung i
    variants[np.arange(1, n + 1), np.arange(n)] = 0.0
    scores = model.decision_function(variants)
    gains = scores[1:] - scores[0]
    order = np.argsort(-gains)[:top]
    return [(feature_names[i], float(gains[i]), float(x[0, i])) for i in order if gains[i] > 0]


def format_reasons(reasons) -> str:
    if not reasons:
        return "khong co dac trung noi bat"
    return ", ".join(f"{FEATURE_LABELS.get(name, name)} ({z:+.1f} sigma)" for name, _, z in reasons)

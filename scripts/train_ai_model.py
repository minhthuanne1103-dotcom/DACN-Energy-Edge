"""
Academic-Grade Local AI Anomaly Detection Training Pipeline
- Reference: Liu, F. T., Ting, K. M., & Zhou, Z. H. (2008). "Isolation Forest", IEEE ICDM 2008, pp. 413-422.
- Zero Data Leakage:
    * Chronological split: Train ONLY on normal industrial baseline cycles (Semi-supervised iForest).
    * Test on strictly held-out unseen time-series containing normal cycles, legitimate motor inrush,
      IEC hard faults, AND subtle mechanical degradation (bearing wear) that static relays miss.
- Normalized 10-feature sliding-window vector generalizes across any 3-phase/1-phase industrial machine.
"""

import os
import json
import math
import time
import joblib
import numpy as np
import pandas as pd
import sklearn
from collections import deque
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import classification_report, confusion_matrix, roc_auc_score

os.makedirs("./ai-service/models", exist_ok=True)
os.makedirs("./dataset", exist_ok=True)

CSV_PATH = "./dataset/energy_training_data.csv"
FEATURE_COLS = [
    "v_pu",
    "vuf_pct",
    "i_load_ratio",
    "i_max_ratio",
    "pf",
    "thd_v_pct",
    "p_load_ratio",
    "i_rolling_std",
    "pf_rolling_mean",
    "delta_i_ratio",
]


def simulate_time_series(n_train_normal: int = 3600, n_test: int = 2400, seed: int = 42) -> pd.DataFrame:
    """Sinh chuoi thoi gian van hanh nha may 3 pha (380V/220V, Ie=18A) co tinh tuong quan thoi gian."""
    rng = np.random.default_rng(seed)
    rated_i = 18.0
    rated_p = 3.0 * 220.0 * rated_i  # 11880 VA base

    total_steps = n_train_normal + n_test
    rows = []

    i_window = deque(maxlen=5)
    pf_window = deque(maxlen=5)
    prev_i_ratio = 0.78
    i_smooth = 14.0

    # Tao cac doan su co co chu ky trong tap TEST (khong co trong tap TRAIN)
    test_events = {}
    # (start_offset_in_test, duration, event_type, label)
    event_plan = [
        (120, 2, "INRUSH_NORMAL", 0),       # Khoi dong hop le 2s -> khong phai su co (kiem tra FPR)
        (250, 25, "BEARING_WEAR", 1),       # Ket o bi tinh vi (dong < Ie, AI phai bat duoc!)
        (450, 20, "OVERLOAD", 1),           # Qua tai dong co
        (650, 20, "VOLTAGE_SAG", 1),        # Sut ap luoi IEEE 1159
        (850, 20, "PHASE_UNBALANCE", 1),    # Lech pha >5% NEMA MG1
        (1050, 25, "LOW_PF_HARMONIC", 1),   # Hong tu bu / song hai cao
        (1300, 2, "INRUSH_NORMAL", 0),      # Khoi dong hop le lan 2
        (1450, 30, "BEARING_WEAR", 1),      # Ket o bi lan 2
        (1700, 25, "OVERLOAD", 1),
        (1950, 25, "PHASE_UNBALANCE", 1),
        (2150, 25, "VOLTAGE_SAG", 1),
    ]
    for start_off, dur, etype, lbl in event_plan:
        for t in range(start_off, min(n_test, start_off + dur)):
            test_events[n_train_normal + t] = (etype, lbl)

    for step in range(total_steps):
        split = "train" if step < n_train_normal else "test"
        etype, label = test_events.get(step, ("NORMAL", 0))

        # Dien ap pha binh thuong theo TT 39/2015 (+-5%, dao dong thuc te quanh 220V)
        va = 220.2 + rng.normal(0.0, 0.8)
        vb = 220.0 + rng.normal(0.0, 0.8)
        vc = 219.8 + rng.normal(0.0, 0.8)
        thd_v = float(np.clip(2.4 + rng.normal(0.0, 0.25), 1.5, 3.6))

        # Chu ky gia cong CNC muot (light -> medium -> heavy cutting trong 0.55 - 0.92 Ie)
        target_i = 13.5 + 2.4 * math.sin(step / 25.0) + 0.8 * math.cos(step / 9.0) + rng.normal(0.0, 0.25)
        i_smooth = 0.72 * i_smooth + 0.28 * target_i
        ia = float(np.clip(i_smooth + rng.normal(0.0, 0.18), 8.5, 17.2))
        ib = float(np.clip(i_smooth + rng.normal(0.0, 0.18), 8.5, 17.2))
        ic = float(np.clip(i_smooth + rng.normal(0.0, 0.18), 8.5, 17.2))
        pf = float(np.clip(0.935 + rng.normal(0.0, 0.012), 0.90, 0.97))

        if etype == "INRUSH_NORMAL":
            inrush = rated_i * rng.uniform(3.8, 4.4)
            ia, ib, ic = inrush, inrush * 0.99, inrush * 1.01
            va, vb, vc = va - 6.0, vb - 6.0, vc - 6.0
            pf = 0.65
        elif etype == "OVERLOAD":
            ov = rated_i * rng.uniform(2.2, 2.6)
            ia, ib, ic = ov, ov * 1.02, ov * 0.98
            va, vb, vc = 212.5 + rng.normal(0, 0.7), 212.0 + rng.normal(0, 0.7), 211.5 + rng.normal(0, 0.7)
            pf = float(rng.uniform(0.75, 0.82))
            thd_v = float(rng.uniform(4.8, 5.8))
        elif etype == "VOLTAGE_SAG":
            va, vb, vc = 168.0 + rng.normal(0, 1.5), 169.0 + rng.normal(0, 1.5), 167.5 + rng.normal(0, 1.5)
            sag_i = rated_i * rng.uniform(1.25, 1.40)
            ia, ib, ic = sag_i, sag_i * 1.01, sag_i * 0.99
            pf = float(rng.uniform(0.76, 0.82))
        elif etype == "PHASE_UNBALANCE":
            va, vb, vc = 221.0 + rng.normal(0, 0.8), 219.5 + rng.normal(0, 0.8), 178.0 + rng.normal(0, 2.0)
            ia, ib, ic = rated_i * 1.42, rated_i * 1.32, rated_i * 0.45
            pf = float(rng.uniform(0.72, 0.78))
        elif etype == "LOW_PF_HARMONIC":
            pf = float(rng.uniform(0.62, 0.70))
            ia, ib, ic = 16.5 + rng.normal(0, 0.3), 16.4 + rng.normal(0, 0.3), 16.6 + rng.normal(0, 0.3)
            thd_v = float(rng.uniform(6.8, 8.2))
        elif etype == "BEARING_WEAR":
            # Su co tinh vi: dong trung binh VAN < Ie (18A) nhung dao dong rung giat manh + PF giam + THD tang
            jitter = rng.choice([-4.0, 4.3])
            ia = float(np.clip(14.8 + jitter, 8.0, 19.5))
            ib = float(np.clip(14.5 - jitter * 0.5, 8.0, 19.5))
            ic = float(np.clip(14.6 + jitter * 0.3, 8.0, 19.5))
            pf = float(rng.uniform(0.76, 0.82))
            thd_v = float(rng.uniform(5.7, 6.5))

        v_avg = (va + vb + vc) / 3.0
        vuf_pct = max(abs(va - v_avg), abs(vb - v_avg), abs(vc - v_avg)) / v_avg * 100.0
        i_avg = (ia + ib + ic) / 3.0
        i_max = max(ia, ib, ic)
        s_va = va * ia + vb * ib + vc * ic
        p_w = s_va * pf

        v_pu = v_avg / 220.0
        i_load_ratio = i_avg / rated_i
        i_max_ratio = i_max / rated_i
        p_load_ratio = p_w / rated_p
        delta_i_ratio = abs(i_load_ratio - prev_i_ratio)
        prev_i_ratio = i_load_ratio

        i_window.append(i_load_ratio)
        pf_window.append(pf)
        i_rolling_std = float(np.std(i_window)) if len(i_window) >= 2 else 0.0
        pf_rolling_mean = float(np.mean(pf_window))

        rows.append([
            round(v_pu, 4), round(vuf_pct, 3), round(i_load_ratio, 4), round(i_max_ratio, 4),
            round(pf, 4), round(thd_v, 3), round(p_load_ratio, 4),
            round(i_rolling_std, 4), round(pf_rolling_mean, 4), round(delta_i_ratio, 4),
            split, etype, label,
        ])

    df = pd.DataFrame(rows, columns=FEATURE_COLS + ["split", "event_type", "label"])
    df.to_csv(CSV_PATH, index=False)
    return df


def train_and_evaluate(force_regenerate: bool = True):
    df = simulate_time_series() if (force_regenerate or not os.path.exists(CSV_PATH)) else pd.read_csv(CSV_PATH)

    train_df = df[df["split"] == "train"]
    test_df = df[df["split"] == "test"]

    X_train = train_df[FEATURE_COLS].values
    X_test = test_df[FEATURE_COLS].values
    y_test = test_df["label"].values

    # Fit Scaler va IsolationForest CHI tren tap TRAIN (du lieu van hanh binh thuong - KHONG Data Leakage)
    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_test_scaled = scaler.transform(X_test)

    model = IsolationForest(
        n_estimators=150,
        max_samples=256,
        contamination=0.015,
        random_state=42,
        n_jobs=-1,
    )
    model.fit(X_train_scaled)

    # Danh gia nghiem ngat tren tap TEST doc lap
    t0 = time.perf_counter()
    raw_preds = model.predict(X_test_scaled)
    scores = model.decision_function(X_test_scaled)
    latency_ms = ((time.perf_counter() - t0) / len(X_test_scaled)) * 1000.0

    y_pred = np.where(raw_preds == -1, 1, 0)
    roc_auc = roc_auc_score(y_test, -scores)

    # Kiem tra rieng kha nang bat loi tinh vi BEARING_WEAR (loi ma ro-le qua tai tinh bo lot)
    bearing_mask = (test_df["event_type"] == "BEARING_WEAR").values
    bearing_recall = float(np.mean(y_pred[bearing_mask] == 1)) if bearing_mask.any() else 0.0

    print("=========================================================================")
    print("  KET QUA HUAN LUYEN & DANH GIA AI LOCAL ANOMALY DETECTION (ZERO LEAKAGE)")
    print("=========================================================================")
    print(f"Tap Train (Normal Baseline): {len(train_df)} mau | Tap Test doc lap: {len(test_df)} mau")
    print(f"Thoi gian suy luan Edge    : {latency_ms:.4f} ms/mau")
    print(f"ROC-AUC (Held-out Test)    : {roc_auc:.4f}")
    print(f"Recall loi tinh vi (Ket o bi/Bearing Wear): {bearing_recall * 100:.2f}%")
    print("\nConfusion Matrix (Held-out Test Set):")
    print(confusion_matrix(y_test, y_pred))
    print("\nClassification Report (Held-out Test Set):")
    print(classification_report(y_test, y_pred, target_names=["Normal (0)", "Anomaly (1)"]))

    joblib.dump(model, "./ai-service/models/iso_forest.joblib")
    joblib.dump(scaler, "./ai-service/models/scaler.joblib")

    meta = {
        "algorithm": "IsolationForest (Liu, Ting & Zhou, IEEE ICDM 2008)",
        "sklearn_version": sklearn.__version__,
        "features": FEATURE_COLS,
        "train_samples_normal": int(len(train_df)),
        "test_samples_unseen": int(len(test_df)),
        "roc_auc_test": round(float(roc_auc), 4),
        "bearing_wear_recall": round(bearing_recall, 4),
        "inference_latency_ms": round(float(latency_ms), 4),
    }
    with open("./ai-service/models/model_meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print("[OK] Da luu model, scaler va model_meta.json vao ./ai-service/models/")


if __name__ == "__main__":
    train_and_evaluate(force_regenerate=True)

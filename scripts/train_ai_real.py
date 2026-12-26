"""
Huan luyen AI Local (Isolation Forest) bang DU LIEU DO THAT:
UCI "Individual household electric power consumption" (Hebrail & Berard, EDF R&D, 2006-2010).

- Du lieu: ho gia dinh Phap, 1 pha 230V, do moi 1 phut, 2.075.259 dong.
- Hoc ban giam sat: chi hoc tu du lieu thuc te (giai doan huan luyen), KHONG co nhan su co.
- Chia THEO THOI GIAN: huan luyen = 2007-2008, kiem thu doc lap = 2009-2010 (mo hinh chua tung thay).
- Do chinh xac: du lieu goc khong co nhan -> CHEN su co gia vao doan du lieu thuc cua tap kiem thu,
  roi xem mo hinh co bat duoc khong. Moi con so bao cao phai ghi ro "nen that, su co chen them".
- Dac trung: 8 dac trung (khong co vuf_pct, thd_v_pct vi du lieu 1 pha, khong do song hai).

Chay (trong moi truong giong container de tranh lech phien ban sklearn):
  docker run --rm -v "${PWD}:/work" -w /work dacn-energy-edge-v4-ai_engine python scripts/train_ai_real.py
"""

import json
import os
import time

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import confusion_matrix, precision_recall_fscore_support, roc_auc_score
from sklearn.preprocessing import StandardScaler

SRC = "./dataset/real/household_power_consumption.txt"
OUT_DIR = "./ai-service/models"
REPORT = "./benchmark/KET_QUA_DU_LIEU_THAT.json"
SEED = 42
WINDOW = 5
V_NOM = 230.0
# Du lieu that nhieu hon du lieu mo phong: moi cay dung 4096 mau (mo phong: 256) va nguong 3%
# (mo phong: 1.5%). Chon dua tren bang so sanh nguong in ra khi huan luyen.
MAX_SAMPLES = 4096
CONTAM = 0.03

FEATURES = [
    "v_pu", "i_load_ratio", "i_max_ratio", "pf",
    "p_load_ratio", "i_rolling_std", "pf_rolling_mean", "delta_i_ratio",
]


def load_raw() -> pd.DataFrame:
    df = pd.read_csv(SRC, sep=";", na_values=["?"], low_memory=False,
                     usecols=["Date", "Time", "Global_active_power", "Global_reactive_power",
                              "Voltage", "Global_intensity"])
    df["ts"] = pd.to_datetime(df["Date"] + " " + df["Time"], format="%d/%m/%Y %H:%M:%S")
    df = df.rename(columns={"Global_active_power": "p_kw", "Global_reactive_power": "q_kvar",
                            "Voltage": "v", "Global_intensity": "i"})
    n0 = len(df)
    df = df.dropna(subset=["p_kw", "q_kvar", "v", "i"]).sort_values("ts").reset_index(drop=True)
    print(f"[DATA] {n0} dong, bo {n0 - len(df)} dong thieu du lieu ('?') -> con {len(df)}")
    return df[["ts", "p_kw", "q_kvar", "v", "i"]]


def make_features(raw: pd.DataFrame, i_ref: float, p_ref: float) -> pd.DataFrame:
    """Tinh dac trung. Chi giu dong co du WINDOW mau LIEN TIEP (khong co khoang trong thoi gian)."""
    d = raw.copy()
    s_kva = np.sqrt(d["p_kw"] ** 2 + d["q_kvar"] ** 2)
    d["pf"] = np.where(s_kva > 1e-6, d["p_kw"] / s_kva, 1.0)
    d["v_pu"] = d["v"] / V_NOM
    d["i_load_ratio"] = d["i"] / i_ref
    d["p_load_ratio"] = d["p_kw"] / p_ref
    d["i_max_ratio"] = d["i_load_ratio"].rolling(WINDOW).max()
    d["i_rolling_std"] = d["i_load_ratio"].rolling(WINDOW).std().fillna(0.0)
    d["pf_rolling_mean"] = d["pf"].rolling(WINDOW).mean()
    d["delta_i_ratio"] = d["i_load_ratio"].diff().abs()
    gap_ok = d["ts"].diff(WINDOW - 1).dt.total_seconds().eq(60.0 * (WINDOW - 1))
    d = d[gap_ok].dropna(subset=FEATURES)
    return d


def inject_faults(raw: pd.DataFrame, rng: np.random.Generator, i_ref: float, n_per_type: int = 40, seg: int = 15):
    """Chen su co gia vao cac doan 15 phut cua du lieu thuc. Tra ve (raw_moi, nhan, loai_su_co)."""
    r = raw.copy().reset_index(drop=True)
    label = np.zeros(len(r), dtype=int)
    etype = np.array([""] * len(r), dtype=object)
    types = ["qua_tai", "sut_ap", "pf_thap", "dong_giat_mon_bi"]
    taken = np.zeros(len(r), dtype=bool)
    for t in types:
        placed = 0
        tries = 0
        while placed < n_per_type and tries < 5000:
            tries += 1
            a = int(rng.integers(WINDOW + 1, len(r) - seg - WINDOW - 1))
            b = a + seg
            # doan phai lien tuc 1 phut/mau va chua bi chen
            if taken[a - WINDOW: b + WINDOW].any():
                continue
            ts = r["ts"].iloc[a - WINDOW: b + WINDOW]
            if ts.diff().dropna().dt.total_seconds().ne(60.0).any():
                continue
            idx = np.arange(a, b)
            if t == "qua_tai":            # dong dat 2.0-2.5 lan I_ref (giong dinh nghia cua ban mo phong)
                k = rng.uniform(2.0, 2.5)
                r.loc[idx, "i"] = k * i_ref
                r.loc[idx, "p_kw"] = k * i_ref * r.loc[idx, "v"].values * 0.95 / 1000.0
            elif t == "sut_ap":           # dien ap tut 20-28%
                r.loc[idx, "v"] *= rng.uniform(0.72, 0.80)
            elif t == "pf_thap":          # hu tu bu: cong suat phan khang tang manh
                r.loc[idx, "q_kvar"] = r.loc[idx, "q_kvar"] * 3.0 + 1.5
                r.loc[idx, "i"] *= 1.25
            else:                         # mon o bi: dong giat manh, PF tut nhe
                noise = 1.0 + rng.normal(0.0, 0.35, size=len(idx))
                r.loc[idx, "i"] = np.clip(r.loc[idx, "i"].values * noise, 0.3, None)
                r.loc[idx, "q_kvar"] = r.loc[idx, "q_kvar"] * 1.8
            label[idx] = 1
            etype[idx] = t
            taken[a - WINDOW: b + WINDOW] = True
            placed += 1
    return r, label, etype


def main():
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    raw = load_raw()
    train_raw = raw[(raw["ts"] >= "2007-01-01") & (raw["ts"] < "2009-01-01")].reset_index(drop=True)
    test_raw = raw[(raw["ts"] >= "2009-01-01")].reset_index(drop=True)
    print(f"[SPLIT] Huan luyen 2007-2008: {len(train_raw)} mau | Kiem thu doc lap 2009-2010: {len(test_raw)} mau")

    # Gia tri tham chieu lay CHI tu tap huan luyen (tranh ro ri du lieu)
    i_ref = float(train_raw["i"].quantile(0.95))
    p_ref = float(train_raw["p_kw"].quantile(0.95))
    print(f"[REF ] I_ref={i_ref:.2f} A, P_ref={p_ref:.2f} kW (phan vi 95% cua tap huan luyen)")

    train_f = make_features(train_raw, i_ref, p_ref)
    scaler = StandardScaler().fit(train_f[FEATURES].values)
    Xtr = scaler.transform(train_f[FEATURES].values)

    model = IsolationForest(n_estimators=150, max_samples=MAX_SAMPLES, contamination=CONTAM,
                            random_state=SEED, n_jobs=-1)
    model.fit(Xtr)
    print(f"[TRAIN] Isolation Forest 150 cay, {len(Xtr)} mau ({time.time() - t0:.1f}s)")

    # ---- Danh gia 1: du lieu thuc chua thay (khong chen gi) ----
    test_f = make_features(test_raw, i_ref, p_ref)
    Xte = scaler.transform(test_f[FEATURES].values)
    pred = model.predict(Xte) == -1
    real_alarm = float(pred.mean())
    # Quy tac he thong: bao dong khi 3 mau lien tiep bi gan nhan bat thuong
    run3 = pd.Series(pred.astype(int)).rolling(3).sum().eq(3)
    real_alarm_3 = float(run3.mean())
    print(f"[THAT ] Ty le mau bi gan bat thuong tren du lieu thuc 2009-2010: {real_alarm*100:.2f}% "
          f"(sau quy tac 3 mau lien tiep: {real_alarm_3*100:.2f}%)")

    # ---- Danh gia 2: chen su co gia vao du lieu thuc ----
    inj_raw, label, etype = inject_faults(test_raw, rng, i_ref)
    inj_f = make_features(inj_raw, i_ref, p_ref)
    lab = pd.Series(label, index=inj_raw.index).loc[inj_f.index].values
    et = pd.Series(etype, index=inj_raw.index).loc[inj_f.index].values
    # loai cac dong "tran cua so" ngay sau doan chen (dac trung con bi anh huong)
    near = pd.Series(label, index=inj_raw.index).rolling(WINDOW, min_periods=1).max().loc[inj_f.index].values
    keep = (lab == 1) | (near == 0)
    Xi = scaler.transform(inj_f[FEATURES].values)[keep]
    yi = lab[keep]
    eti = et[keep]
    score = -model.decision_function(Xi)
    yhat = (model.predict(Xi) == -1).astype(int)
    auc = float(roc_auc_score(yi, score))
    p, r_, f1, _ = precision_recall_fscore_support(yi, yhat, average="binary", zero_division=0)
    cm = confusion_matrix(yi, yhat)
    tn, fp, fn, tp = cm.ravel()
    fpr = float(fp / (fp + tn))
    per_type = {t: float(yhat[eti == t].mean()) for t in ["qua_tai", "sut_ap", "pf_thap", "dong_giat_mon_bi"]}
    print(f"[CHEN ] ROC-AUC={auc:.4f} | Recall={r_*100:.2f}% | Precision={p*100:.2f}% | F1={f1*100:.2f}% | FPR={fpr*100:.2f}%")
    print(f"[CHEN ] Recall theo su co: " + ", ".join(f"{k} {v*100:.1f}%" for k, v in per_type.items()))
    print(f"[CHEN ] So mau: {int(yi.sum())} bat thuong (chen) / {int((yi == 0).sum())} thuc (khong chen)")

    # ---- Bang so sanh nguong bao dong (nguong lay tu phan vi diem so cua TAP HUAN LUYEN) ----
    tr_score = -model.decision_function(Xtr[:200000])
    real_score = -model.decision_function(Xte)
    print("[NGUONG] Ty le bao dong mong muon tren tap huan luyen -> ket qua tren kiem thu:")
    sweep = []
    for q in (0.01, 0.02, 0.03, 0.05, 0.08):
        thr = float(np.quantile(tr_score, 1 - q))
        rec = float((score[yi == 1] > thr).mean())
        fpr_q = float((score[yi == 0] > thr).mean())
        print(f"           {q*100:4.1f}% | recall su co chen {rec*100:5.1f}% | bao dong tren du lieu thuc {float((real_score > thr).mean())*100:5.2f}%")
        sweep.append({"train_alarm_pct": q * 100, "recall": rec, "fpr": fpr_q})

    # ---- Toc do suy luan 1 mau ----
    one = Xte[:1]
    for _ in range(50):
        model.decision_function(one)
    t1 = time.perf_counter()
    n = 300
    for k in range(n):
        s = scaler.transform(test_f[FEATURES].values[k:k + 1])
        model.predict(s)
        model.decision_function(s)
    lat_ms = (time.perf_counter() - t1) / n * 1000
    print(f"[SPEED] {lat_ms:.2f} ms / mau")

    os.makedirs(OUT_DIR, exist_ok=True)
    joblib.dump(model, f"{OUT_DIR}/iso_forest_real.joblib")
    joblib.dump(scaler, f"{OUT_DIR}/scaler_real.joblib")
    import sklearn
    meta = {
        "algorithm": "IsolationForest (Liu, Ting & Zhou, IEEE ICDM 2008)",
        "data_source": "UCI Individual household electric power consumption (EDF R&D, 2006-2010), do that, 1 phut/mau",
        "sklearn_version": sklearn.__version__,
        "features": FEATURES,
        "i_ref_A": i_ref, "p_ref_kW": p_ref, "v_nominal": V_NOM, "window": WINDOW,
        "train_period": "2007-01-01..2008-12-31", "test_period": "2009-01-01..2010-11-26",
        "train_samples": int(len(Xtr)), "test_samples_real": int(len(Xte)),
        "real_alarm_rate_pct": real_alarm * 100, "real_alarm_rate_3consec_pct": real_alarm_3 * 100,
        "injected_eval": {"roc_auc": auc, "recall": float(r_), "precision": float(p), "f1": float(f1),
                          "fpr": fpr, "recall_per_type": per_type,
                          "n_injected": int(yi.sum()), "n_clean": int((yi == 0).sum()),
                          "threshold_sweep": sweep},
        "max_samples": MAX_SAMPLES, "contamination": CONTAM,
        "latency_ms_per_sample": lat_ms,
    }
    with open(f"{OUT_DIR}/model_meta_real.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    os.makedirs("./benchmark", exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    size_kb = os.path.getsize(f"{OUT_DIR}/iso_forest_real.joblib") / 1024
    print(f"[OK] Da luu {OUT_DIR}/iso_forest_real.joblib ({size_kb:.0f} KB), scaler_real.joblib, model_meta_real.json")


if __name__ == "__main__":
    main()

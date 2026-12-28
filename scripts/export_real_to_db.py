"""
Dua ket qua mo hinh AI huan luyen bang DU LIEU THAT len PostgreSQL de ve tren Grafana.

Tao 2 bang:
  real_data_scores : 7 ngay do that (UCI, 2009-03-02..2009-03-08) + diem AI + co bao dong + loai su co chen them
  real_data_eval   : cac chi so danh gia (ROC-AUC, recall theo su co, bang nguong...)

Chay trong moi truong container (can sklearn dung phien ban), sau do nap vao Postgres:
  docker run --rm -v "${PWD}:/work" -w /work dacn-energy-edge-v4-ai_engine python scripts/export_real_to_db.py
  (script ghi benchmark/real_data_scores.csv, benchmark/real_data_eval.csv va benchmark/real_data_load.sql)
"""

import json
import os
import sys

import joblib
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import train_ai_real as T  # noqa: E402

MODELS = "./ai-service/models"
VIEW_FROM, VIEW_TO = "2009-03-02", "2009-03-09"


def main():
    meta = json.load(open(f"{MODELS}/model_meta_real.json", encoding="utf-8"))
    model = joblib.load(f"{MODELS}/iso_forest_real.joblib")
    scaler = joblib.load(f"{MODELS}/scaler_real.joblib")
    i_ref, p_ref = meta["i_ref_A"], meta["p_ref_kW"]

    raw = T.load_raw()
    view = raw[(raw["ts"] >= VIEW_FROM) & (raw["ts"] < VIEW_TO)].reset_index(drop=True)
    rng = np.random.default_rng(7)
    # Chen su co gia (3 doan moi loai, moi doan 45 phut) de nhin thay tren bieu do. Phan con lai la SO DO THAT.
    inj, label, etype = T.inject_faults(view, rng, i_ref, n_per_type=3, seg=45)
    feats = T.make_features(inj, i_ref, p_ref)
    X = scaler.transform(feats[T.FEATURES].values)
    score = model.decision_function(X)          # am = bat thuong
    flag = (model.predict(X) == -1).astype(int)

    out = pd.DataFrame({
        "ts": feats["ts"].dt.strftime("%Y-%m-%d %H:%M:%S+00"),
        "p_kw": feats["p_kw"].round(3),
        "voltage": feats["v"].round(2),
        "current_a": feats["i"].round(2),
        "pf": feats["pf"].round(3),
        "ai_score": np.round(score, 4),
        "ai_flag": flag,
        "injected_type": pd.Series(etype, index=inj.index).loc[feats.index].values,
    })
    os.makedirs("./benchmark", exist_ok=True)
    out.to_csv("./benchmark/real_data_scores.csv", index=False)

    ev = meta["injected_eval"]
    rows = [
        ("tong_quan", "ROC-AUC (su co chen vs du lieu that)", ev["roc_auc"], ""),
        ("tong_quan", "Recall su co chen (%)", ev["recall"] * 100, ""),
        ("tong_quan", "Bao dong tren du lieu that nguyen ban (%)", meta["real_alarm_rate_pct"], ""),
        ("tong_quan", "Bao dong sau quy tac 3 mau lien tiep (%)", meta["real_alarm_rate_3consec_pct"], ""),
        ("tong_quan", "So mau huan luyen (that, 2007-2008)", meta["train_samples"], ""),
        ("tong_quan", "So mau kiem thu doc lap (that, 2009-2010)", meta["test_samples_real"], ""),
        ("tong_quan", "Do tre moi mau (ms)", meta["latency_ms_per_sample"], ""),
    ]
    names = {"qua_tai": "Qua tai (2-2.5 x I_ref)", "sut_ap": "Sut ap 20-28%",
             "pf_thap": "Hong tu bu (PF thap)", "dong_giat_mon_bi": "Dong giat (mon o bi)"}
    for k, v in ev["recall_per_type"].items():
        rows.append(("recall_su_co", names[k], v * 100, ""))
    for s in ev["threshold_sweep"]:
        rows.append(("nguong", f"{s['train_alarm_pct']:.0f}% bao dong tren tap huan luyen", s["recall"] * 100,
                     f"bao dong gia tren du lieu that: {s['fpr'] * 100:.2f}%"))
    pd.DataFrame(rows, columns=["section", "name", "value", "note"]).to_csv("./benchmark/real_data_eval.csv", index=False)

    with open("./benchmark/real_data_load.sql", "w", encoding="utf-8") as f:
        f.write("""
DROP TABLE IF EXISTS real_data_scores;
DROP TABLE IF EXISTS real_data_eval;
CREATE TABLE real_data_scores (
  ts TIMESTAMPTZ NOT NULL, p_kw DOUBLE PRECISION, voltage DOUBLE PRECISION, current_a DOUBLE PRECISION,
  pf DOUBLE PRECISION, ai_score DOUBLE PRECISION, ai_flag INT, injected_type TEXT);
CREATE TABLE real_data_eval (section TEXT, name TEXT, value DOUBLE PRECISION, note TEXT);
CREATE INDEX ON real_data_scores (ts);
""")
    n_flag = int(flag.sum())
    n_inj = int((label[feats.index] == 1).sum())
    print(f"[OK] {len(out)} mau do that ({VIEW_FROM}..{VIEW_TO}), {n_inj} mau co chen su co, AI bao dong {n_flag} mau")


if __name__ == "__main__":
    main()

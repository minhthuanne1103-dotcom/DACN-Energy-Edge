"""Phep do chay BEN TRONG container AI (edge_ai_engine): do_do_chinh_xac, toc_do suy luan va RAM cua tien trinh.

Khong can build lai image. benchmark_ai.py day file nay vao container qua stdin:
    docker exec -i -e PROBE_SECONDS=15 edge_ai_engine python - < scripts/ai_probe.py

Dung dung mo hinh va scaler ma AI engine dang dung (/app/models), va tap du lieu kiem thu
doc lap (split=test) trong /app/dataset. Ket qua in ra dong cuoi cung o dang JSON.
"""
import json
import os
import platform
import time


def rss_mb():
    """(RSS hien tai, RSS dinh) cua tien trinh nay, don vi MB, doc tu /proc (Linux container)."""
    cur = peak = 0.0
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    cur = int(line.split()[1]) / 1024.0
                elif line.startswith("VmHWM:"):
                    peak = int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return cur, peak


MODEL_DIR = os.getenv("MODEL_DIR", "/app/models")
CSV_PATH = os.getenv("DATASET_CSV", "/app/dataset/energy_training_data.csv")
SECONDS = float(os.getenv("PROBE_SECONDS", "15"))

rss_start = rss_mb()[0]

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import sklearn  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402

rss_imports = rss_mb()[0]

model = joblib.load(os.path.join(MODEL_DIR, "iso_forest.joblib"))
scaler = joblib.load(os.path.join(MODEL_DIR, "scaler.joblib"))
with open(os.path.join(MODEL_DIR, "model_meta.json"), encoding="utf-8") as f:
    features = json.load(f)["features"]
rss_model = rss_mb()[0]

df = pd.read_csv(CSV_PATH)
test = df[df["split"] == "test"].reset_index(drop=True)
X = test[features].values
y = test["label"].values

# ---- 1. Do chinh xac tren tap kiem thu doc lap (mo hinh khong tung thay du lieu nay khi huan luyen) ----
Xs = scaler.transform(X)
pred = np.where(model.predict(Xs) == -1, 1, 0)
score = -model.decision_function(Xs)
tp = int(((pred == 1) & (y == 1)).sum())
fp = int(((pred == 1) & (y == 0)).sum())
fn = int(((pred == 0) & (y == 1)).sum())
tn = int(((pred == 0) & (y == 0)).sum())


def pct(a, b):
    return round(100.0 * a / b, 2) if b else 0.0


precision, recall = pct(tp, tp + fp), pct(tp, tp + fn)
f1 = round(2 * precision * recall / (precision + recall), 2) if (precision + recall) else 0.0
per_event = {}
for etype, grp in test.groupby("event_type"):
    idx = grp.index.values
    if etype == "NORMAL":
        per_event[etype] = {"n": len(idx), "false_alarm_pct": pct(int((pred[idx] == 1).sum()), len(idx))}
    elif int(grp["label"].iloc[0]) == 0:     # khoi dong dong co hop le (INRUSH_NORMAL)
        per_event[etype] = {"n": len(idx), "false_alarm_pct": pct(int((pred[idx] == 1).sum()), len(idx))}
    else:
        per_event[etype] = {"n": len(idx), "recall_pct": pct(int((pred[idx] == 1).sum()), len(idx))}

accuracy_block = {
    "test_samples": int(len(test)), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
    "accuracy_pct": pct(tp + tn, len(test)), "precision_pct": precision, "recall_pct": recall, "f1_pct": f1,
    "fpr_pct": pct(fp, fp + tn), "roc_auc": round(float(roc_auc_score(y, score)), 4),
    "per_event": per_event,
}

# ---- 2. Toc do suy luan tung mau, giong AI engine thuc te (transform + predict + decision_function) ----
lat_ms = []
deadline = time.perf_counter() + SECONDS
n = len(X)
i = 0
while time.perf_counter() < deadline:
    row = X[i % n].reshape(1, -1)
    t0 = time.perf_counter()
    z = scaler.transform(row)
    model.predict(z)
    model.decision_function(z)
    lat_ms.append((time.perf_counter() - t0) * 1000.0)
    i += 1
lat = np.array(lat_ms)

# ---- 3. Thong luong khi suy luan theo lo ----
t0 = time.perf_counter()
reps = 20
for _ in range(reps):
    model.predict(scaler.transform(X))
batch_per_s = (reps * n) / (time.perf_counter() - t0)

rss_end, rss_peak = rss_mb()
print(json.dumps({
    "python": platform.python_version(), "sklearn": sklearn.__version__, "numpy": np.__version__,
    "n_features": len(features), "n_estimators": int(getattr(model, "n_estimators", 0)),
    "model_file_kb": round(os.path.getsize(os.path.join(MODEL_DIR, "iso_forest.joblib")) / 1024.0, 1),
    "probe_seconds": SECONDS, "calls": int(len(lat)),
    "latency_mean_ms": round(float(lat.mean()), 4), "latency_p50_ms": round(float(np.percentile(lat, 50)), 4),
    "latency_p95_ms": round(float(np.percentile(lat, 95)), 4), "latency_p99_ms": round(float(np.percentile(lat, 99)), 4),
    "throughput_per_s": round(float(1000.0 / lat.mean()), 1), "batch_throughput_per_s": round(batch_per_s, 0),
    "rss_start_mb": round(rss_start, 1), "rss_after_imports_mb": round(rss_imports, 1),
    "rss_after_model_mb": round(rss_model, 1), "rss_end_mb": round(rss_end, 1), "rss_peak_mb": round(rss_peak, 1),
    "accuracy": accuracy_block,
}))

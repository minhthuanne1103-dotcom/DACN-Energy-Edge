"""Chung minh AI chay LOCAL: cham diem trong container bi cat mang hoan toan (--network none).

docker run --rm --network none -v "${PWD}/scripts:/s:ro" dacn-energy-edge-ai_engine python /s/thu_offline.py
"""
import json
import socket
import sys

sys.path.insert(0, "/app")
import joblib  # noqa: E402

from ai_explain import explain_anomaly, format_reasons  # noqa: E402

try:
    socket.create_connection(("1.1.1.1", 443), 2).close()
    print("[!] Container VAN CO MANG - hay them --network none")
except OSError as e:
    print(f"[OK] Container khong co mang: {e}")

model = joblib.load("/app/models/iso_forest.joblib")
scaler = joblib.load("/app/models/scaler.joblib")
with open("/app/models/model_meta.json", encoding="utf-8") as f:
    names = json.load(f)["features"]

SAMPLES = {
    "May chay binh thuong": [1.0, 0.3, 0.78, 0.79, 0.94, 2.4, 0.73, 0.02, 0.94, 0.01],
    "Ket o bi (dong TB van duoi Ie)": [1.0, 0.3, 0.82, 1.05, 0.79, 6.1, 0.65, 0.10, 0.80, 0.15],
}
for label, values in SAMPLES.items():
    x = scaler.transform([values])
    score = float(model.decision_function(x)[0])
    verdict = "BAT THUONG, do " + format_reasons(explain_anomaly(model, x, names)) if score < 0 else "binh thuong"
    print(f"{label}: diem {score:+.3f} -> {verdict}")

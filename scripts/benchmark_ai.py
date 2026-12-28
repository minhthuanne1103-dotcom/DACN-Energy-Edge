"""Benchmark AI Local (Anomaly Engine Service): do RAM, CPU, toc do xu ly va do chinh xac, LUU TUNG LAN CHAY.

Moi lan chay se:
  1. Do RAM/CPU cua container AI luc dang nhan du lieu that (pha "nen") bang `docker stats`.
  2. Day scripts/ai_probe.py vao container, suy luan lien tuc N giay (pha "tai nang"), trong luc do RAM/CPU.
     Probe cung do do chinh xac tren tap kiem thu doc lap va do toc do tung mau.
  3. Ghi 1 dong vao benchmark/ai_benchmark_runs.csv, 1 dong vao bang PostgreSQL ai_benchmark_runs
     (hien tren Grafana), va ve lai bao cao benchmark/BAO_CAO_BENCHMARK.md co so sanh voi cac lan truoc.

Cach chay (he thong Docker phai dang chay):
    .\\venv\\Scripts\\python.exe scripts/benchmark_ai.py --label "Truoc khi toi uu"
    .\\venv\\Scripts\\python.exe scripts/benchmark_ai.py --label "Sau khi toi uu" --burst-seconds 30
"""
import argparse
import csv
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "benchmark"
CSV_PATH = OUT_DIR / "ai_benchmark_runs.csv"
MD_PATH = OUT_DIR / "BAO_CAO_BENCHMARK.md"
PROBE_PATH = ROOT / "scripts" / "ai_probe.py"

FIELDS = [
    "run_no", "run_at", "label", "git_commit", "python", "sklearn", "mem_limit_mb",
    "idle_samples", "ram_idle_avg_mb", "ram_idle_max_mb", "cpu_idle_avg_pct",
    "burst_samples", "ram_burst_avg_mb", "ram_burst_max_mb", "cpu_burst_avg_pct", "cpu_burst_max_pct",
    "rss_after_imports_mb", "rss_after_model_mb", "rss_peak_mb", "model_file_kb", "n_estimators",
    "latency_mean_ms", "latency_p95_ms", "latency_p99_ms", "throughput_per_s", "batch_throughput_per_s",
    "test_samples", "accuracy_pct", "precision_pct", "recall_pct", "f1_pct", "fpr_pct", "roc_auc",
    "recall_overload_pct", "recall_unbalance_pct", "recall_harmonic_pct", "recall_bearing_pct",
    "recall_sag_pct", "inrush_false_alarm_pct",
]
TEXT_FIELDS = {"run_at", "label", "git_commit", "python", "sklearn"}

DDL = """
CREATE TABLE IF NOT EXISTS ai_benchmark_runs (
    run_id SERIAL PRIMARY KEY,
    run_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    label VARCHAR(120),
    git_commit VARCHAR(20),
    python VARCHAR(20),
    sklearn VARCHAR(20),
    mem_limit_mb FLOAT,
    idle_samples INT, ram_idle_avg_mb FLOAT, ram_idle_max_mb FLOAT, cpu_idle_avg_pct FLOAT,
    burst_samples INT, ram_burst_avg_mb FLOAT, ram_burst_max_mb FLOAT, cpu_burst_avg_pct FLOAT, cpu_burst_max_pct FLOAT,
    rss_after_imports_mb FLOAT, rss_after_model_mb FLOAT, rss_peak_mb FLOAT, model_file_kb FLOAT, n_estimators INT,
    latency_mean_ms FLOAT, latency_p95_ms FLOAT, latency_p99_ms FLOAT, throughput_per_s FLOAT, batch_throughput_per_s FLOAT,
    test_samples INT, accuracy_pct FLOAT, precision_pct FLOAT, recall_pct FLOAT, f1_pct FLOAT, fpr_pct FLOAT, roc_auc FLOAT,
    recall_overload_pct FLOAT, recall_unbalance_pct FLOAT, recall_harmonic_pct FLOAT, recall_bearing_pct FLOAT,
    recall_sag_pct FLOAT, inrush_false_alarm_pct FLOAT
);
"""

_UNITS = {"b": 1, "kb": 1e3, "kib": 1024, "mb": 1e6, "mib": 1024 ** 2, "gb": 1e9, "gib": 1024 ** 3}


def to_mb(text):
    m = re.match(r"\s*([\d.]+)\s*([A-Za-z]+)", text)
    return float(m.group(1)) * _UNITS[m.group(2).lower()] / (1024 ** 2) if m else 0.0


def sh(cmd, stdin=None, timeout=300):
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def docker_stats(container):
    """(RAM MB, gioi han RAM MB, CPU %) cua container; None neu loi."""
    r = sh(["docker", "stats", "--no-stream", "--format", "{{json .}}", container], timeout=30)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    d = json.loads(r.stdout.strip().splitlines()[-1])
    used, _, limit = d["MemUsage"].partition("/")
    return to_mb(used), to_mb(limit), float(d["CPUPerc"].strip("%"))


class Sampler(threading.Thread):
    """Lay mau docker stats lien tuc cho toi khi bi dung (moi mau mat khoang 1-2 giay)."""

    def __init__(self, container):
        super().__init__(daemon=True)
        self.container, self.samples, self.stop_evt = container, [], threading.Event()

    def run(self):
        while not self.stop_evt.is_set():
            s = docker_stats(self.container)
            if s:
                self.samples.append(s)


def summarize(samples):
    if not samples:
        return 0, 0.0, 0.0, 0.0, 0.0, 0.0
    ram, cpu = [s[0] for s in samples], [s[2] for s in samples]
    return len(samples), sum(ram) / len(ram), max(ram), sum(cpu) / len(cpu), max(cpu), samples[-1][1]


def git_commit():
    try:
        r = sh(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], timeout=10)
        return r.stdout.strip() or "n/a"
    except Exception:
        return "n/a"


def read_runs():
    if not CSV_PATH.exists():
        return []
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def sql_val(k, v):
    if v in ("", None):
        return "NULL"
    if k in TEXT_FIELDS:
        return "'" + str(v).replace("'", "''") + "'"
    return str(v)


def save_to_postgres(rec, container, user, db):
    cols = [k for k in FIELDS if k != "run_no"]
    sql = DDL + f"INSERT INTO ai_benchmark_runs ({', '.join(cols)}) VALUES " \
                f"({', '.join(sql_val(k, rec[k]) for k in cols)});"
    r = sh(["docker", "exec", "-i", container, "psql", "-U", user, "-d", db, "-v", "ON_ERROR_STOP=1", "-q"], stdin=sql, timeout=60)
    return r.returncode == 0, (r.stderr or r.stdout).strip()


def f(x, nd=1):
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return "-"


def write_report(runs):
    L = ["# Báo cáo benchmark AI Local (Anomaly Engine Service)", "",
         "File này được **tự sinh lại sau mỗi lần chạy** `scripts/benchmark_ai.py`; dữ liệu gốc từng lần nằm ở "
         "`benchmark/ai_benchmark_runs.csv` và bảng PostgreSQL `ai_benchmark_runs`.", "",
         "- **RAM nền**: RAM container AI khi đang nhận dữ liệu thật từ MQTT (đo bằng `docker stats`).",
         "- **RAM tải nặng**: RAM container khi bắt suy luận liên tục (probe chạy trong container).",
         "- **CPU**: phần trăm của 1 nhân CPU (100 % = dùng hết 1 nhân).",
         "- **Độ trễ**: thời gian xử lý 1 mẫu = chuẩn hóa + dự đoán + chấm điểm (đúng như AI engine).",
         "- **Độ chính xác**: đo trên tập kiểm thử độc lập (mô hình chưa từng thấy khi huấn luyện).", "",
         "## Lịch sử từng lần chạy", "",
         "| Lần | Thời gian | Ghi chú | Commit | RAM nền TB (MB) | RAM tải nặng tối đa (MB) | CPU tải nặng TB (%) | "
         "Độ trễ TB (ms) | p95 (ms) | Mẫu/giây | ROC-AUC | Báo động giả (%) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        L.append(f"| {r['run_no']} | {r['run_at']} | {r['label']} | {r['git_commit']} | {f(r['ram_idle_avg_mb'])} | "
                 f"{f(r['ram_burst_max_mb'])} | {f(r['cpu_burst_avg_pct'])} | {f(r['latency_mean_ms'], 3)} | "
                 f"{f(r['latency_p95_ms'], 3)} | {f(r['throughput_per_s'], 0)} | {f(r['roc_auc'], 4)} | {f(r['fpr_pct'], 2)} |")
    if runs:
        r = runs[-1]
        L += ["", f"## Chi tiết lần chạy gần nhất (lần {r['run_no']})", "",
              "### Bộ nhớ", "",
              "| Thời điểm | RAM (MB) |", "|---|---|",
              f"| Tiến trình probe sau khi nạp thư viện | {f(r['rss_after_imports_mb'])} |",
              f"| Sau khi nạp mô hình Isolation Forest ({f(r['model_file_kb'])} KB, {r['n_estimators']} cây) | {f(r['rss_after_model_mb'])} |",
              f"| Đỉnh của tiến trình probe | {f(r['rss_peak_mb'])} |",
              f"| Container, nền, trung bình / tối đa | {f(r['ram_idle_avg_mb'])} / {f(r['ram_idle_max_mb'])} |",
              f"| Container, tải nặng, trung bình / tối đa | {f(r['ram_burst_avg_mb'])} / {f(r['ram_burst_max_mb'])} |",
              f"| Giới hạn RAM của container | {f(r['mem_limit_mb'], 0)} |", "",
              "### Độ chính xác theo từng loại sự cố (tập kiểm thử độc lập)", "",
              "| Sự cố | Tỉ lệ phát hiện (recall) |", "|---|---|",
              f"| Quá tải động cơ (OVERLOAD) | {f(r['recall_overload_pct'])} % |",
              f"| Lệch pha áp/dòng (PHASE_UNBALANCE) | {f(r['recall_unbalance_pct'])} % |",
              f"| Sóng hài cao + PF thấp (LOW_PF_HARMONIC) | {f(r['recall_harmonic_pct'])} % |",
              f"| Sụt áp (VOLTAGE_SAG) | {f(r['recall_sag_pct'])} % |",
              f"| Mòn ổ trục, lỗi tinh vi (BEARING_WEAR) | {f(r['recall_bearing_pct'])} % |",
              f"| Khởi động động cơ hợp lệ, báo nhầm (INRUSH_NORMAL) | {f(r['inrush_false_alarm_pct'])} % |", ""]
        if len(runs) >= 2:
            p = runs[-2]
            L += [f"### So với lần {p['run_no']}", "", "| Chỉ số | Lần trước | Lần này | Chênh lệch |", "|---|---|---|---|"]
            for name, key, nd in [("RAM nền TB (MB)", "ram_idle_avg_mb", 1), ("RAM tải nặng tối đa (MB)", "ram_burst_max_mb", 1),
                                  ("CPU tải nặng TB (%)", "cpu_burst_avg_pct", 1), ("Độ trễ TB (ms)", "latency_mean_ms", 3),
                                  ("Mẫu/giây", "throughput_per_s", 0), ("ROC-AUC", "roc_auc", 4)]:
                try:
                    a, b = float(p[key]), float(r[key])
                    L.append(f"| {name} | {a:.{nd}f} | {b:.{nd}f} | {b - a:+.{nd}f} |")
                except (TypeError, ValueError):
                    pass
            L.append("")
    MD_PATH.write_text("\n".join(L) + "\n", encoding="utf-8")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Benchmark RAM/CPU/toc do/do chinh xac cua container AI, luu tung lan.")
    ap.add_argument("--label", default="", help="ghi chu cho lan chay nay (vd: 'Truoc khi toi uu')")
    ap.add_argument("--container", default="edge_ai_engine")
    ap.add_argument("--pg-container", default="edge_postgres")
    ap.add_argument("--idle-seconds", type=float, default=10.0, help="thoi gian do pha nen")
    ap.add_argument("--burst-seconds", type=float, default=15.0, help="thoi gian suy luan lien tuc o pha tai nang")
    ap.add_argument("--no-db", action="store_true", help="khong ghi vao PostgreSQL")
    a = ap.parse_args()

    if docker_stats(a.container) is None:
        sys.exit(f"[LOI] Khong doc duoc container '{a.container}'. Hay chay 'docker compose up -d' truoc.")

    print(f"[1/3] Do pha NEN ({a.idle_seconds:.0f}s): AI engine dang nhan du lieu that ...")
    idle = Sampler(a.container)
    idle.start()
    time.sleep(a.idle_seconds)
    idle.stop_evt.set()
    idle.join()

    print(f"[2/3] Do pha TAI NANG ({a.burst_seconds:.0f}s): suy luan lien tuc trong container + do do chinh xac ...")
    burst = Sampler(a.container)
    burst.start()
    r = sh(["docker", "exec", "-i", "-e", f"PROBE_SECONDS={a.burst_seconds}", a.container, "python", "-"],
           stdin=PROBE_PATH.read_text(encoding="utf-8"), timeout=int(a.burst_seconds) + 180)
    burst.stop_evt.set()
    burst.join()
    if r.returncode != 0:
        sys.exit(f"[LOI] Probe that bai:\n{r.stderr[-1500:]}")
    p = json.loads(r.stdout.strip().splitlines()[-1])
    acc, ev = p["accuracy"], p["accuracy"]["per_event"]

    n_i, i_avg, i_max, ic_avg, _, limit = summarize(idle.samples)
    n_b, b_avg, b_max, bc_avg, bc_max, limit_b = summarize(burst.samples)
    runs = read_runs()
    rec = {
        "run_no": len(runs) + 1, "run_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "label": a.label,
        "git_commit": git_commit(), "python": p["python"], "sklearn": p["sklearn"], "mem_limit_mb": round(limit or limit_b, 0),
        "idle_samples": n_i, "ram_idle_avg_mb": round(i_avg, 2), "ram_idle_max_mb": round(i_max, 2), "cpu_idle_avg_pct": round(ic_avg, 2),
        "burst_samples": n_b, "ram_burst_avg_mb": round(b_avg, 2), "ram_burst_max_mb": round(b_max, 2),
        "cpu_burst_avg_pct": round(bc_avg, 2), "cpu_burst_max_pct": round(bc_max, 2),
        "rss_after_imports_mb": p["rss_after_imports_mb"], "rss_after_model_mb": p["rss_after_model_mb"],
        "rss_peak_mb": p["rss_peak_mb"], "model_file_kb": p["model_file_kb"], "n_estimators": p["n_estimators"],
        "latency_mean_ms": p["latency_mean_ms"], "latency_p95_ms": p["latency_p95_ms"], "latency_p99_ms": p["latency_p99_ms"],
        "throughput_per_s": p["throughput_per_s"], "batch_throughput_per_s": p["batch_throughput_per_s"],
        "test_samples": acc["test_samples"], "accuracy_pct": acc["accuracy_pct"], "precision_pct": acc["precision_pct"],
        "recall_pct": acc["recall_pct"], "f1_pct": acc["f1_pct"], "fpr_pct": acc["fpr_pct"], "roc_auc": acc["roc_auc"],
        "recall_overload_pct": ev.get("OVERLOAD", {}).get("recall_pct", ""),
        "recall_unbalance_pct": ev.get("PHASE_UNBALANCE", {}).get("recall_pct", ""),
        "recall_harmonic_pct": ev.get("LOW_PF_HARMONIC", {}).get("recall_pct", ""),
        "recall_bearing_pct": ev.get("BEARING_WEAR", {}).get("recall_pct", ""),
        "recall_sag_pct": ev.get("VOLTAGE_SAG", {}).get("recall_pct", ""),
        "inrush_false_alarm_pct": ev.get("INRUSH_NORMAL", {}).get("false_alarm_pct", ""),
    }

    print("[3/3] Luu ket qua ...")
    OUT_DIR.mkdir(exist_ok=True)
    new_file = not CSV_PATH.exists()
    with open(CSV_PATH, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        w.writerow(rec)
    print(f"   - CSV       : {CSV_PATH}")
    if not a.no_db:
        ok, msg = save_to_postgres(rec, a.pg_container, os.getenv("PG_USER", "edge_admin"), os.getenv("PG_DB", "energy_management"))
        print("   - PostgreSQL: " + ("da ghi vao bang ai_benchmark_runs" if ok else f"KHONG ghi duoc ({msg[:200]})"))
    write_report(read_runs())
    print(f"   - Bao cao   : {MD_PATH}")

    print("\n================ KET QUA LAN CHAY SO %d ================" % rec["run_no"])
    print(f"RAM container (nen)      : TB {rec['ram_idle_avg_mb']:.1f} MB | toi da {rec['ram_idle_max_mb']:.1f} MB  (gioi han {rec['mem_limit_mb']:.0f} MB)")
    print(f"RAM container (tai nang) : TB {rec['ram_burst_avg_mb']:.1f} MB | toi da {rec['ram_burst_max_mb']:.1f} MB")
    print(f"CPU container            : nen {rec['cpu_idle_avg_pct']:.1f}% | tai nang TB {rec['cpu_burst_avg_pct']:.1f}% (toi da {rec['cpu_burst_max_pct']:.1f}%)")
    print(f"RAM tien trinh probe     : sau nap thu vien {rec['rss_after_imports_mb']} MB -> sau nap mo hinh {rec['rss_after_model_mb']} MB (dinh {rec['rss_peak_mb']} MB)")
    print(f"Do tre 1 mau             : TB {rec['latency_mean_ms']:.3f} ms | p95 {rec['latency_p95_ms']:.3f} ms | p99 {rec['latency_p99_ms']:.3f} ms  (~{rec['throughput_per_s']:.0f} mau/giay)")
    print(f"Do chinh xac (tap test {rec['test_samples']} mau): accuracy {rec['accuracy_pct']}% | precision {rec['precision_pct']}% | recall {rec['recall_pct']}% | F1 {rec['f1_pct']}% | bao dong gia {rec['fpr_pct']}% | ROC-AUC {rec['roc_auc']}")
    print(f"Recall theo su co        : qua tai {rec['recall_overload_pct']}% | lech pha {rec['recall_unbalance_pct']}% | song hai/PF thap {rec['recall_harmonic_pct']}% | sut ap {rec['recall_sag_pct']}% | mon o bi {rec['recall_bearing_pct']}%")

    all_runs = read_runs()
    if len(all_runs) > 1:
        print("\n---- 5 lan chay gan nhat ----")
        print(f"{'Lan':>3} {'Thoi gian':<19} {'RAM nen':>8} {'RAM max':>8} {'CPU%':>6} {'ms/mau':>7} {'ROC-AUC':>8}  Ghi chu")
        for x in all_runs[-5:]:
            print(f"{x['run_no']:>3} {x['run_at']:<19} {f(x['ram_idle_avg_mb']):>8} {f(x['ram_burst_max_mb']):>8} "
                  f"{f(x['cpu_burst_avg_pct']):>6} {f(x['latency_mean_ms'], 3):>7} {f(x['roc_auc'], 4):>8}  {x['label']}")


if __name__ == "__main__":
    main()

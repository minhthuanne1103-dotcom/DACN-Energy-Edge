"""Thong ke RAM/CPU LIEN TUC cho ca 6 container cua ha tang Edge.

- Moi vong lay 1 mau bang `docker stats`, ghi vao InfluxDB (measurement "container_stats") de Grafana ve
  dashboard http://localhost:3000/d/ha-tang-edge
- Khi dung (het --seconds hoac Ctrl+C) in bang nho nhat / trung binh / lon nhat va luu:
      benchmark/THONG_KE_RAM.md, benchmark/thong_ke_ram.csv

Chay:  python scripts/resource_monitor.py                 (chay den khi Ctrl+C)
       python scripts/resource_monitor.py --seconds 60    (do 60 giay roi xuat bao cao)

Chay tren may chu, KHONG gan docker.sock vao container (gan vao la cho container toan quyen tren may).
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTAINERS = ["edge_mosquitto", "edge_modbus_gateway", "edge_ai_engine",
              "edge_influxdb", "edge_postgres", "edge_grafana"]
WARN_PCT = 80.0
_UNITS = {"b": 1, "kb": 1e3, "kib": 1024, "mb": 1e6, "mib": 1024 ** 2, "gb": 1e9, "gib": 1024 ** 3}


def load_env(path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def to_mb(text):
    m = re.match(r"\s*([\d.]+)\s*([A-Za-z]+)", text)
    return float(m.group(1)) * _UNITS[m.group(2).lower()] / 1024 ** 2 if m else 0.0


def parse_stats(output):
    """Doi dau ra JSON tung dong cua docker stats thanh {container: so do}. Bo qua container da tat."""
    rows = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        used, _, limit = d["MemUsage"].partition("/")
        ram, lim = to_mb(used), to_mb(limit)
        if lim <= 0:
            continue
        rows[d["Name"]] = {"ram_mb": ram, "limit_mb": lim, "ram_pct": 100.0 * ram / lim,
                           "cpu_pct": float(d["CPUPerc"].strip("%"))}
    return rows


def running_containers(wanted):
    r = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "docker ps that bai")
    alive = set(r.stdout.split())
    return [c for c in wanted if c in alive]


def sample(wanted):
    names = running_containers(wanted)
    if not names:
        return {}
    r = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{json .}}", *names],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "docker stats that bai")
    return parse_stats(r.stdout)


def to_line_protocol(rows):
    return "\n".join(
        f"container_stats,container={name} " + ",".join(f"{k}={v:.3f}" for k, v in s.items())
        for name, s in rows.items())


def write_influx(url, org, bucket, token, rows):
    q = urllib.parse.urlencode({"org": org, "bucket": bucket, "precision": "s"})
    req = urllib.request.Request(f"{url}/api/v2/write?{q}", data=to_line_protocol(rows).encode(),
                                 headers={"Authorization": f"Token {token}"}, method="POST")
    urllib.request.urlopen(req, timeout=5).close()


def summarize(history):
    """{container: [mau]} -> danh sach dong thong ke, sap theo RAM trung binh giam dan."""
    out = []
    for name, s in history.items():
        ram, cpu = [x["ram_mb"] for x in s], [x["cpu_pct"] for x in s]
        limit = s[-1]["limit_mb"]
        out.append({"container": name, "so_mau": len(s), "gioi_han_mb": round(limit, 1),
                    "ram_min_mb": round(min(ram), 1), "ram_tb_mb": round(sum(ram) / len(ram), 1),
                    "ram_max_mb": round(max(ram), 1), "ram_max_pct": round(max(x["ram_pct"] for x in s), 1),
                    "cpu_tb_pct": round(sum(cpu) / len(cpu), 2), "cpu_max_pct": round(max(cpu), 2)})
    return sorted(out, key=lambda r: -r["ram_tb_mb"])


def report_markdown(rows, history, started, ended):
    # Dinh cua TONG tai cung mot thoi diem (khong cong cac dinh rieng le, vi chung khong xay ra cung luc)
    totals = {}
    for s in history.values():
        for x in s:
            totals.setdefault(x["t"], []).append(x["ram_mb"])
    full = [sum(v) for v in totals.values() if len(v) == len(history)]
    lines = ["# Thống kê RAM/CPU của hạ tầng Edge", "",
             f"Đo từ {started:%Y-%m-%d %H:%M:%S} đến {ended:%H:%M:%S} bằng `docker stats` "
             "(sinh tự động bởi `scripts/resource_monitor.py`). CPU 100 % = dùng hết 1 nhân.", "",
             "| Container | Giới hạn (MB) | RAM nhỏ nhất | RAM trung bình | RAM lớn nhất | Lớn nhất / giới hạn | CPU TB (%) | CPU max (%) | Số mẫu |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        flag = " ⚠" if r["ram_max_pct"] >= WARN_PCT else ""
        lines.append(f"| {r['container']} | {r['gioi_han_mb']:.0f} | {r['ram_min_mb']} | {r['ram_tb_mb']} | {r['ram_max_mb']} | "
                     f"{r['ram_max_pct']} %{flag} | {r['cpu_tb_pct']} | {r['cpu_max_pct']} | {r['so_mau']} |")
    lines += ["", f"Tổng RAM trung bình: **{sum(r['ram_tb_mb'] for r in rows):.0f} MB** trên tổng giới hạn "
                  f"{sum(r['gioi_han_mb'] for r in rows):.0f} MB."]
    if full:
        lines.append(f"Tổng RAM cao nhất tại một thời điểm: **{max(full):.0f} MB**.")
    lines += ["", f"⚠ = đỉnh RAM từ {WARN_PCT:.0f} % giới hạn trở lên, nên tăng `mem_limit`.", ""]
    return "\n".join(lines)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    load_env(ROOT / ".env")
    ap = argparse.ArgumentParser(description="Thong ke RAM/CPU lien tuc cua cac container Edge.")
    ap.add_argument("--seconds", type=float, default=0, help="thoi gian do; 0 = chay den khi Ctrl+C")
    ap.add_argument("--interval", type=float, default=5.0, help="khoang cach giua hai lan do (giay)")
    ap.add_argument("--containers", nargs="+", default=CONTAINERS)
    ap.add_argument("--influx-url", default="http://localhost:8086")
    ap.add_argument("--out-dir", type=Path, default=ROOT / "benchmark")
    a = ap.parse_args()
    org, bucket = os.getenv("INFLUX_ORG", "industrial_org"), os.getenv("INFLUX_BUCKET", "energy_bucket")
    token = os.getenv("EDGE_INFLUX_TOKEN") or os.getenv("INFLUX_TOKEN", "my-super-secret-edge-token-2026")

    history, started, t0 = {}, datetime.now(), time.monotonic()
    try:
        while not a.seconds or time.monotonic() - t0 < a.seconds:
            tick = time.monotonic()
            try:
                rows = sample(a.containers)
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
                print(f"[LOI] Khong doc duoc docker stats: {e}")
                rows = {}
            for name, s in rows.items():
                history.setdefault(name, []).append({**s, "t": tick})
            if rows:
                try:
                    write_influx(a.influx_url, org, bucket, token, rows)
                except OSError as e:
                    print(f"[CANH BAO] Chua ghi duoc InfluxDB: {e}")
                print(f"{datetime.now():%H:%M:%S} | TONG {sum(s['ram_mb'] for s in rows.values()):6.0f} MB | " +
                      " | ".join(f"{n.replace('edge_', '')} {s['ram_mb']:.0f}MB ({s['ram_pct']:.0f}%)" for n, s in rows.items()))
                for n, s in rows.items():
                    if s["ram_pct"] >= WARN_PCT:
                        print(f"   [CANH BAO RAM] {n} dung {s['ram_pct']:.0f}% gioi han {s['limit_mb']:.0f} MB")
            else:
                print("Khong thay container nao dang chay. Hay chay docker compose up -d.")
            time.sleep(max(0.0, a.interval - (time.monotonic() - tick)))
    except KeyboardInterrupt:
        pass

    if not history:
        sys.exit("[LOI] Khong co mau nao, khong tao bao cao.")
    rows = summarize(history)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    with open(a.out_dir / "thong_ke_ram.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    md = report_markdown(rows, history, started, datetime.now())
    (a.out_dir / "THONG_KE_RAM.md").write_text(md, encoding="utf-8")
    print("\n" + md)


if __name__ == "__main__":
    main()

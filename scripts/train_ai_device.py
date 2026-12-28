"""Cho AI HOC LAI tu SO DO cua chinh mot thiet bi (mac dinh DEV_003 = ESP32 + PZEM-004T).

1. Bat he thong, de thiet bi chay BINH THUONG (khong tiem loi) - toi thieu 1 gio, nen vai ngay.
2. python scripts/train_ai_device.py --hours 24
3. docker compose restart ai_engine

Script lay so do tu InfluxDB, bo mau khong dung duoc (may tat, vuot nguong, vua bat may), hoc tren 80 % dau,
kiem tra tren 20 % cuoi. Chi luu model khi ty le bao nham du thap.

So do mo phong (esp32_sim.py) bi bo qua, tru khi them --mo-phong. Khong bao gio tron that voi mo phong.
"""
import argparse
import io
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ai-service"))
from ai_device import DEVICE_RATING, FEATURE_COLS, WINDOW, compute_features  # noqa: E402

RAW_COLS = ["voltage", "vuf_pct", "current", "current_max", "power_factor", "thd_v_pct", "power_w",
            "leakage_ma", "latched_trip", "simulated"]
REQUIRED = ["voltage", "current", "power_factor", "power_w"]
DEFAULTS = {"vuf_pct": 0.0, "thd_v_pct": 2.0, "leakage_ma": 0.0, "latched_trip": 0, "simulated": 0}
SIM_ONLY = {"DEV_001", "DEV_002"}     # hai may nay hien do modbus_sim_server.py sinh ra
MAX_FALSE_ALARM = 0.02                # tren 2 % mau binh thuong bi canh bao thi khong luu
GAP_SEC = 5.0
CONSEC = 3                            # giong app.py: 3 mau lien tiep moi canh bao


# --- Lay so do -------------------------------------------------------------------------------------------
def load_env(path):
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def fetch_influx(url, org, bucket, token, device, start, stop):
    fields = " or ".join(f'r._field == "{c}"' for c in RAW_COLS)
    flux = (f'from(bucket: "{bucket}") |> range(start: {start}, stop: {stop}) '
            f'|> filter(fn: (r) => r._measurement == "power_metrics" and r.device_id == "{device}") '
            f'|> filter(fn: (r) => {fields}) |> toFloat() '
            f'|> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value") '
            f'|> group() |> drop(columns: ["_start", "_stop", "_measurement", "zone", "priority", "evn_tier"]) '
            f'|> sort(columns: ["_time"])')
    req = urllib.request.Request(f"{url}/api/v2/query?{urllib.parse.urlencode({'org': org})}", data=flux.encode(),
                                 headers={"Authorization": f"Token {token}", "Content-Type": "application/vnd.flux",
                                          "Accept": "application/csv"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        text = r.read().decode("utf-8")
    if not text.strip():
        return pd.DataFrame(columns=["time"] + RAW_COLS)
    return pd.read_csv(io.StringIO(text)).rename(columns={"_time": "time"})


def normalize(df):
    """Dua ve dung cot, dung kieu, theo thu tu thoi gian."""
    missing = [c for c in ["time"] + REQUIRED if c not in df.columns]
    if missing:
        raise SystemExit(f"[LOI] Du lieu thieu cot: {', '.join(missing)}")
    df = df.copy()
    df["time"] = pd.to_datetime(df["time"], utc=True, format="ISO8601")
    if "current_max" not in df:
        df["current_max"] = df["current"]
    for c, v in DEFAULTS.items():
        df[c] = df[c].fillna(v) if c in df else v
    df["current_max"] = df["current_max"].fillna(df["current"])
    df = df[["time"] + RAW_COLS]
    return df.dropna().sort_values("time").reset_index(drop=True)


# --- Chon mau binh thuong ----------------------------------------------------------------------------------
def pick_min_current(df):
    """Duoi muc nay coi nhu may dang tat. Tai nho (bong den) chi vai chuc mA nen khong the co dinh 0.5 A."""
    on = df.loc[df["current"] > 0.02, "current"]
    if on.empty:
        raise SystemExit("[LOI] Khong co mau nao co dong dien. Kiem tra tai da bat va day cam bien.")
    return round(max(0.02, 0.2 * float(on.median())), 4)


def usable_mask(df, rated, min_current, leak_limit=30.0):
    """Tra ve (mat na mau dung duoc, {ly do: so mau bi bo})."""
    v = df["voltage"] / 220.0
    rules = [
        ("may dang tat / khong tai", df["current"] < min_current),
        ("relay dang khoa", df["latched_trip"] > 0),
        ("dien ap ngoai 0.90-1.10 pu", (v < 0.90) | (v > 1.10)),
        ("dong vuot 1.15 x Ie", df["current_max"] / rated > 1.15),
        ("dong ro vuot nguong", df["leakage_ma"] >= leak_limit),
    ]
    bad = pd.Series(False, index=df.index)
    dropped = {}
    for name, m in rules:
        dropped[name] = int((m & ~bad).sum())
        bad |= m
    # Ngay sau khi bat may / su co / mat so do, cua so truot con dinh gia tri cu
    gap = df["time"].diff().dt.total_seconds() > GAP_SEC
    trigger = (bad.shift(1, fill_value=False) & ~bad) | gap
    trigger.iloc[0] = True
    settle = trigger.rolling(WINDOW, min_periods=1).max().astype(bool) & ~bad
    dropped[f"{WINDOW} mau dau sau khi bat may / mat so do"] = int(settle.sum())
    return ~(bad | settle), dropped


def build_features(df, rated, phase):
    win = SimpleNamespace(prev_i_ratio=0.0, i_window=deque(maxlen=WINDOW), pf_window=deque(maxlen=WINDOW))
    cols = ["voltage", "vuf_pct", "current", "current_max", "power_factor", "thd_v_pct", "power_w"]
    rows = [list(compute_features(win, *r, rated, phase).values()) for r in df[cols].to_numpy(float)]
    return np.array(rows).reshape(-1, len(FEATURE_COLS))


# --- Hoc va kiem tra ---------------------------------------------------------------------------------------
def alarms(flags):
    """True tai mau ma app.py se phat canh bao (tu mau bat thuong lien tiep thu 3)."""
    out, run = np.zeros(len(flags), bool), 0
    for k, f in enumerate(flags):
        run = run + 1 if f else 0
        out[k] = run >= CONSEC
    return out


def fit(X):
    scaler = StandardScaler().fit(X)
    model = IsolationForest(n_estimators=150, max_samples=256, contamination=0.015, random_state=42, n_jobs=1)
    model.fit(scaler.transform(X))
    return model, scaler


def is_anomaly(model, scaler, X):
    return model.predict(scaler.transform(X)) == -1


def inject(seg, kind):
    s = seg.copy()
    if kind == "dong tang 50 %":
        s[["current", "current_max", "power_w"]] *= 1.5
    elif kind == "cos phi giam 0.2":
        k = (s["power_factor"] - 0.2) / s["power_factor"]
        s["power_factor"] -= 0.2
        s["power_w"] *= k
    elif kind == "dong giat +-30 %":
        k = np.where(np.arange(len(s)) % 2, 1.3, 0.7)
        for c in ("current", "current_max", "power_w"):
            s[c] = s[c] * k
    elif kind == "sut ap 15 %":
        s["voltage"] *= 0.85
        s["power_w"] *= 0.85
    return s


FAULTS = ["dong tang 50 %", "cos phi giam 0.2", "dong giat +-30 %", "sut ap 15 %"]


def test_faults(model, scaler, df, ok, rated, phase, events=20, length=20):
    """Chen loi NHAN TAO vao doan kiem tra roi dem so su kien bat duoc."""
    n, pre = len(df), WINDOW
    okv = ok.to_numpy()
    starts = [s for s in np.linspace(pre, max(pre, n - length), events * 5).astype(int)
              if s + length <= n and okv[s - pre:s + length].all()]
    starts = [starts[i] for i in np.linspace(0, len(starts) - 1, min(events, len(starts))).astype(int)] if starts else []
    result = {}
    for kind in FAULTS:
        hit = 0
        for s in starts:
            seg = pd.concat([df.iloc[s - pre:s], inject(df.iloc[s:s + length], kind)])
            hit += alarms(is_anomaly(model, scaler, build_features(seg, rated, phase)[pre:])).any()
        result[kind] = [int(hit), len(starts)]
    return result


def train(df, device, min_samples=3600, source="do that"):
    """Tra ve (bundle, bao cao). Khong ghi tep."""
    rated, phase = DEVICE_RATING.get(device, (15.0, "1P2W"))
    min_current = pick_min_current(df)
    ok, dropped = usable_mask(df, rated, min_current, 30.0 if phase == "1P2W" else 300.0)
    good = np.flatnonzero(ok.to_numpy())
    if len(good) < min_samples:
        ly_do = "; ".join(f"{k}: {v}" for k, v in dropped.items() if v)
        raise SystemExit(f"[LOI] Chi co {len(good)} mau dung duoc / {len(df)} mau, can it nhat {min_samples}. "
                         f"Bi bo: {ly_do or 'khong'}. Hay de thiet bi chay them.")
    cut = good[int(len(good) * 0.8)]                 # cat theo THOI GIAN, khong tron ngau nhien
    X = build_features(df, rated, phase)
    okv = ok.to_numpy()
    tr, te = okv & (np.arange(len(df)) < cut), okv & (np.arange(len(df)) >= cut)
    model, scaler = fit(X[tr])
    flags = np.zeros(len(df), bool)
    flags[te] = is_anomaly(model, scaler, X[te])
    warn = alarms(flags)
    test_df, test_ok = df.iloc[cut:].reset_index(drop=True), ok.iloc[cut:].reset_index(drop=True)
    span_h = (df["time"].iloc[good[-1]] - df["time"].iloc[good[0]]).total_seconds() / 3600
    meta = {
        "device_id": device, "data_source": source, "trained_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "from": df["time"].iloc[good[0]].isoformat(), "to": df["time"].iloc[good[-1]].isoformat(),
        "span_hours": round(span_h, 2), "total_samples": len(df), "dropped": dropped,
        "train_samples": int(tr.sum()), "test_samples": int(te.sum()),
        "min_current_a": min_current, "median_current_a": round(float(df.loc[ok, "current"].median()), 4),
        "false_flag_rate": round(float(flags[te].mean()), 4), "false_alarm_rate": round(float(warn[te].mean()), 4),
        "injected_faults": test_faults(model, scaler, test_df, test_ok, rated, phase),
        "algorithm": "IsolationForest", "features": FEATURE_COLS, "sklearn_version": sklearn.__version__,
    }
    return {"model": model, "scaler": scaler, "meta": meta}


def print_report(m):
    print(f"\n=== {m['device_id']} | nguon: {m['data_source'].upper()} | {m['span_hours']} gio ===")
    print(f"Tong {m['total_samples']} mau -> hoc {m['train_samples']}, kiem tra {m['test_samples']}")
    for k, v in m["dropped"].items():
        if v:
            print(f"  bo {v:>7} mau: {k}")
    print(f"Dong binh thuong (trung vi) {m['median_current_a']} A; duoi {m['min_current_a']} A coi nhu tat may")
    print(f"Bao nham tren 20 % cuoi: {m['false_flag_rate']:.2%} mau le, {m['false_alarm_rate']:.2%} sau luat {CONSEC} mau lien tiep")
    print("Loi NHAN TAO chen vao so do (khong phai hong hoc that):")
    for k, (hit, n) in m["injected_faults"].items():
        print(f"  {k:<20} bat duoc {hit}/{n}")
    print("  (Sut ap va qua tai lon da co luat IEC o lop 1 lo, AI bat kem sut ap la binh thuong.)")
    if m["span_hours"] < 24:
        print("[!] Chua du 24 gio: AI chua thay het cac che do chay, de bao nham. Nen thu them roi hoc lai.")


def save(bundle, df, out_dir, data_dir):
    meta, device = bundle["meta"], bundle["meta"]["device_id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    snap = data_dir / f"{device}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    df.to_csv(snap, index=False)
    path, tmp = out_dir / f"{device}.joblib", out_dir / f"{device}.tmp"
    joblib.dump(bundle, tmp)
    if path.exists():
        shutil.copy2(path, out_dir / f"{device}.joblib.cu")
    os.replace(tmp, path)
    (out_dir / f"{device}.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return path, snap


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    load_env(ROOT / ".env")
    iso = lambda s: datetime.fromisoformat(s).astimezone(timezone.utc)
    ap = argparse.ArgumentParser(description="Cho AI hoc lai tu so do cua chinh mot thiet bi.")
    ap.add_argument("--device", default="DEV_003")
    ap.add_argument("--hours", type=float, default=24, help="lay so do trong bao nhieu gio gan day")
    ap.add_argument("--tu", type=iso, help='gio bat dau, vd "2027-01-05 08:00" (thay cho --hours)')
    ap.add_argument("--den", type=iso, help='gio ket thuc, vd "2027-01-07 17:00"')
    ap.add_argument("--csv", type=Path, help="doc tu tep CSV thay vi InfluxDB")
    ap.add_argument("--mo-phong", action="store_true", help="dung so do MO PHONG (chi de tap quy trinh)")
    ap.add_argument("--chi-thu", action="store_true", help="chi in ket qua, khong luu model")
    ap.add_argument("--van-luu", action="store_true", help="luu ca khi bao nham cao")
    ap.add_argument("--min-samples", type=int, default=3600)
    ap.add_argument("--influx-url", default=os.getenv("INFLUX_URL_LOCALHOST", "http://localhost:8086"))
    ap.add_argument("--out-dir", type=Path, default=ROOT / "ai-service" / "models" / "devices")
    ap.add_argument("--data-dir", type=Path, default=ROOT / "dataset" / "real")
    a = ap.parse_args()
    if not a.device.replace("_", "").isalnum():
        raise SystemExit("[LOI] Ten thiet bi chi gom chu, so va dau _")

    if a.csv:
        raw = pd.read_csv(a.csv)
    else:
        stop = a.den or datetime.now(timezone.utc)
        start = a.tu or stop - timedelta(hours=a.hours)
        try:
            raw = fetch_influx(a.influx_url, os.getenv("INFLUX_ORG", "industrial_org"),
                               os.getenv("INFLUX_BUCKET", "energy_bucket"),
                               os.getenv("EDGE_INFLUX_TOKEN", "my-super-secret-edge-token-2026"), a.device,
                               start.strftime("%Y-%m-%dT%H:%M:%SZ"), stop.strftime("%Y-%m-%dT%H:%M:%SZ"))
        except urllib.error.HTTPError as e:
            raise SystemExit(f"[LOI] InfluxDB tu choi ({e.code}): {e.read().decode(errors='replace')[:200]}")
        except OSError as e:
            raise SystemExit(f"[LOI] Khong ket noi duoc InfluxDB {a.influx_url} ({e}). He thong da bat chua?")
    if raw.empty:
        raise SystemExit(f"[LOI] Khong co so do nao cua {a.device} trong khoang nay.")
    df = normalize(raw)
    sim = df["simulated"] > 0
    if a.device in SIM_ONLY and not a.csv:
        sim = pd.Series(True, index=df.index)
    keep = sim if a.mo_phong else ~sim
    if not keep.any():
        raise SystemExit("[LOI] Tat ca so do trong khoang nay la MO PHONG. Muon tap quy trinh thi them --mo-phong."
                         if not a.mo_phong else "[LOI] Khong co so do mo phong trong khoang nay.")
    if (~keep).any():
        print(f"Bo {int((~keep).sum())} mau {'do that' if a.mo_phong else 'mo phong'} de khong tron hai nguon.")
    df = df[keep].reset_index(drop=True)

    bundle = train(df, a.device, a.min_samples, "mo phong" if a.mo_phong else "do that")
    print_report(bundle["meta"])
    if a.chi_thu:
        print("\n--chi-thu: khong luu model.")
        return
    if bundle["meta"]["false_alarm_rate"] > MAX_FALSE_ALARM and not a.van_luu:
        raise SystemExit(f"\n[KHONG LUU] Bao nham vuot {MAX_FALSE_ALARM:.0%}. Thu them so do du moi che do chay roi hoc lai "
                         "(hoac --van-luu neu chap nhan).")
    path, snap = save(bundle, df, a.out_dir, a.data_dir)
    print(f"\n[OK] Model: {path}\n[OK] So do da dung: {snap}\nDe AI dung model moi:  docker compose restart ai_engine")


if __name__ == "__main__":
    main()

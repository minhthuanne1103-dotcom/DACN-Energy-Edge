"""
Industrial Edge Hybrid Safety, Local AI Anomaly Detection & ISO 50001 Energy Optimization Engine
================================================================================================
Architecture (Defense-in-Depth):
  - Layer 1: Deterministic Safety Protection Rules (IEC 60947-4-1 Thermal I^2*t, IEC 60947-2 Short-Circuit,
             IEEE 1159 / IEC 61000-4-30 Sag/Swell with 2% Hysteresis, NEMA MG1 / TT 39/2015 VUF > 5%,
             IEC 60364-4-41/42 Earth Leakage 30mA/300mA, IEC 60204-1 Latched Trip & Manual Reset ONLY).
  - Layer 2: Local AI Isolation Forest (Liu et al., IEEE ICDM 2008) on 10 normalized sliding-window features
             for Early Warning / Predictive Maintenance (catches subtle bearing drag before IEC trip).
  - Layer 3: Industrial Energy Optimization (ISO 50001:2018 15-min Demand Control & Automated Load Shedding
             on SHEDDABLE auxiliary loads; EVN 3-Tier TOU Cost per QD 14/2025/QD-TTg & QD 963/QD-BCT;
             Reactive Power Penalty & Capacitor Bank Qc Sizing per TT 39/2015/TT-BCT; Idle Power Waste).
"""

import os
import ssl
import json
import math
import time
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta

import joblib
import numpy as np
import pandas as pd
import paho.mqtt.client as mqtt
import pg8000.dbapi
from influxdb_client import InfluxDBClient, Point
from influxdb_client.client.write_api import SYNCHRONOUS
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

from ai_device import DEFAULT_MIN_CURRENT, DEVICE_RATING, FEATURE_COLS, WINDOW, compute_features, load_device_models
from ai_explain import explain_anomaly, format_reasons

logging.basicConfig(level=logging.INFO, format="%(asctime)s - [HYBRID AI EDGE] - %(message)s")

# --- Environment Config ---
MQTT_BROKER = os.getenv("MQTT_BROKER", "mosquitto")
MQTT_PORT = int(os.getenv("MQTT_PORT", "8883"))
MQTT_USER = os.getenv("MQTT_USER", "ai_engine")
MQTT_PASS = os.getenv("MQTT_PASS", "AiEdge@2026!")
CA_CERT = os.getenv("CA_CERT", "/app/certs/ca.crt")

INFLUX_URL = os.getenv("INFLUX_URL", "http://influxdb:8086")
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN", "my-super-secret-edge-token-2026")
INFLUX_ORG = os.getenv("INFLUX_ORG", "industrial_org")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET", "energy_bucket")

PG_HOST = os.getenv("PG_HOST", "postgres")
PG_DB = os.getenv("PG_DB", "energy_management")
PG_USER = os.getenv("PG_USER", "edge_admin")
PG_PASS = os.getenv("PG_PASS", "edge_password123")

# Energy Optimization Config (ISO 50001 + EVN QD 963/QD-BCT + TT 39/2015/TT-BCT)
PLANT_DEMAND_LIMIT_KW = float(os.getenv("PLANT_DEMAND_LIMIT_KW", "19.5"))
DEMAND_WINDOW_SEC = int(os.getenv("DEMAND_WINDOW_SEC", "60"))
EVN_RATE_PEAK = float(os.getenv("EVN_RATE_PEAK_VND", "3151"))
EVN_RATE_NORMAL = float(os.getenv("EVN_RATE_NORMAL_VND", "1738"))
EVN_RATE_OFFPEAK = float(os.getenv("EVN_RATE_OFFPEAK_VND", "1133"))
PF_MIN_LIMIT = float(os.getenv("PF_MIN_LIMIT", "0.90"))
PF_TARGET = float(os.getenv("PF_TARGET", "0.95"))
LEAKAGE_TRIP_IND = float(os.getenv("LEAKAGE_TRIP_MA_INDUSTRIAL", "300.0"))
LEAKAGE_TRIP_PER = float(os.getenv("LEAKAGE_TRIP_MA_PERSONNEL", "30.0"))

VN_TZ = timezone(timedelta(hours=7))


# --- Auto-healing AI Model Loader (Immune to Host vs Container Python/Sklearn mismatch) ---
def load_or_train_ai_model():
    model_path = "./models/iso_forest.joblib"
    scaler_path = "./models/scaler.joblib"
    dataset_path = "/app/dataset/energy_training_data.csv"

    try:
        m = joblib.load(model_path)
        s = joblib.load(scaler_path)
        # Smoke test inference with 10 features
        test_vec = np.array([[1.0, 0.3, 0.78, 0.79, 0.94, 2.4, 0.73, 0.02, 0.94, 0.01]])
        _ = m.decision_function(s.transform(test_vec))
        logging.info("[AI MODEL] Da tai thanh cong IsolationForest + StandardScaler (10 features).")
        return m, s
    except Exception as e:
        logging.warning(f"[AI MODEL] Khong the tai model san co ({e}). Tu dong huan luyen lai trong container...")
        df = pd.read_csv(dataset_path)
        train_df = df[df["split"] == "train"]
        X_train = train_df[FEATURE_COLS].values
        s = StandardScaler()
        X_scaled = s.fit_transform(X_train)
        m = IsolationForest(n_estimators=150, max_samples=256, contamination=0.015, random_state=42, n_jobs=-1)
        m.fit(X_scaled)
        os.makedirs("./models", exist_ok=True)
        joblib.dump(m, model_path)
        joblib.dump(s, scaler_path)
        logging.info("[AI MODEL] Da tu huan luyen lai IsolationForest trong Docker container thanh cong!")
        return m, s


model, scaler = load_or_train_ai_model()
# Model hoc tu so do cua chinh tung may (scripts/train_ai_device.py). May nao khong co thi dung model chung.
device_models = load_device_models()


# --- Per-Device Profiles & State Isolation ---
@dataclass
class DeviceProfile:
    device_id: str
    device_name: str
    priority: str          # CRITICAL | SHEDDABLE
    rated_current: float   # Ie (A)
    phase_mode: str        # 3P4W | 1P2W
    leak_limit_ma: float   # 300mA (IEC 60364-4-42) or 30mA (IEC 60364-4-41)


@dataclass
class DeviceRuntimeState:
    prev_i_ratio: float = 0.0
    i_window: deque = field(default_factory=lambda: deque(maxlen=WINDOW))
    pf_window: deque = field(default_factory=lambda: deque(maxlen=WINDOW))
    run_samples: int = 0           # so mau lien tiep may dang chay
    thermal_pct: float = 0.0       # IEC 60947-4-1 I^2*t Thermal Capacity (0..100%)
    sag_active: bool = False       # IEC 61000-4-30 Hysteresis state
    swell_active: bool = False
    sag_sec: int = 0
    swell_sec: int = 0
    unbalance_sec: int = 0
    low_pf_sec: int = 0
    idle_waste_sec: int = 0
    ai_consec_sec: int = 0
    latched_trip: bool = False     # IEC 60204-1 Latching (NO auto-restore!)
    shed_active: bool = False      # ISO 50001 Load Shedding active
    last_power_kw: float = 0.0
    last_log_ts: dict = field(default_factory=dict)


DEFAULT_PROFILES = {
    "DEV_001": DeviceProfile("DEV_001", "Tu dien May Phay CNC 01", "CRITICAL", *DEVICE_RATING["DEV_001"], LEAKAGE_TRIP_IND),
    "DEV_002": DeviceProfile("DEV_002", "Tu dien HVAC & Quat hut Xuong 01", "SHEDDABLE", *DEVICE_RATING["DEV_002"], LEAKAGE_TRIP_IND),
    "DEV_003": DeviceProfile("DEV_003", "Tai Demo IoT (PZEM-004T / ESP32)", "SHEDDABLE", *DEVICE_RATING["DEV_003"], LEAKAGE_TRIP_PER),
}
device_states: dict[str, DeviceRuntimeState] = {}

# Plant-wide sliding demand window (ISO 50001)
plant_demand_window: deque = deque(maxlen=max(10, DEMAND_WINDOW_SEC))
demand_over_sec = 0
total_cost_vnd_session = 0.0


# --- Database Helpers (Auto-reconnecting PostgreSQL + InfluxDB) ---
influx_client = InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG)
write_api = influx_client.write_api(write_options=SYNCHRONOUS)


class PostgresManager:
    def __init__(self):
        self.conn = None
        self.connect()
        self.ensure_schema()

    def connect(self):
        while True:
            try:
                self.conn = pg8000.dbapi.connect(
                    host=PG_HOST, port=5432, database=PG_DB, user=PG_USER, password=PG_PASS
                )
                logging.info("[POSTGRES] Da ket noi thanh cong toi co so du lieu PostgreSQL.")
                return
            except Exception as e:
                logging.warning(f"[POSTGRES] Doi khoi dong... ({e})")
                time.sleep(3)

    def ensure_schema(self):
        """Tu dong nang cap bang/cot neu dung lai volume PostgreSQL cu (idempotent migration)."""
        ddl_statements = [
            "ALTER TABLE devices ADD COLUMN IF NOT EXISTS priority VARCHAR(20) DEFAULT 'CRITICAL'",
            "ALTER TABLE devices ADD COLUMN IF NOT EXISTS protocol VARCHAR(40) DEFAULT 'MODBUS_TCP_PAC3200'",
            "ALTER TABLE devices ADD COLUMN IF NOT EXISTS phase_mode VARCHAR(10) DEFAULT '3P4W'",
            "ALTER TABLE devices ADD COLUMN IF NOT EXISTS rated_current_a FLOAT DEFAULT 18.0",
            "ALTER TABLE devices ADD COLUMN IF NOT EXISTS leakage_limit_ma FLOAT DEFAULT 300.0",
            "ALTER TABLE anomaly_logs ADD COLUMN IF NOT EXISTS detection_layer VARCHAR(30) DEFAULT 'IEC_SAFETY'",
            "ALTER TABLE anomaly_logs ADD COLUMN IF NOT EXISTS standard_ref VARCHAR(60)",
            "ALTER TABLE anomaly_logs ADD COLUMN IF NOT EXISTS severity VARCHAR(20) DEFAULT 'WARNING'",
            "ALTER TABLE anomaly_logs ADD COLUMN IF NOT EXISTS vuf_pct FLOAT DEFAULT 0.0",
            "ALTER TABLE anomaly_logs ADD COLUMN IF NOT EXISTS thermal_pct FLOAT DEFAULT 0.0",
            "ALTER TABLE anomaly_logs ADD COLUMN IF NOT EXISTS leakage_ma FLOAT DEFAULT 0.0",
            "ALTER TABLE anomaly_logs ADD COLUMN IF NOT EXISTS detail TEXT",
            """
            CREATE TABLE IF NOT EXISTS relay_events (
                event_id SERIAL PRIMARY KEY,
                device_id VARCHAR(50) REFERENCES devices(device_id),
                event_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                command VARCHAR(30) NOT NULL,
                source VARCHAR(40),
                standard_ref VARCHAR(60),
                latched_state BOOLEAN DEFAULT FALSE,
                reason TEXT
            )
            """,
            """
            INSERT INTO devices (device_id, device_name, zone, priority, protocol, phase_mode, rated_current_a, leakage_limit_ma, modbus_slave_id, relay_topic)
            VALUES
                ('DEV_001', 'Tu dien May Phay CNC 01 (3-Pha 380V)', 'Xuong_CNC_01', 'CRITICAL', 'MODBUS_TCP_PAC3200', '3P4W', 18.0, 300.0, 1, 'factory/zone1/DEV_001/relay/cmd'),
                ('DEV_002', 'Tu dien HVAC & Quat hut Xuong 01 (3-Pha)', 'Xuong_CNC_01', 'SHEDDABLE', 'MODBUS_RTU_PAC3200', '3P4W', 15.0, 300.0, 2, 'factory/zone1/DEV_002/relay/cmd'),
                ('DEV_003', 'Tai Demo IoT Phan cung that (ESP32 + PZEM)', 'Xuong_Demo_IoT', 'SHEDDABLE', 'ESP32_PZEM004T_TLS', '1P2W', 10.0, 30.0, 1, 'factory/zone1/DEV_003/relay/cmd')
            ON CONFLICT (device_id) DO NOTHING
            """,
        ]
        try:
            cur = self.conn.cursor()
            for stmt in ddl_statements:
                cur.execute(stmt)
            self.conn.commit()
            cur.close()
            logging.info("[POSTGRES] Da kiem tra & dong bo luoc do bang thanh cong.")
        except Exception as e:
            logging.warning(f"[POSTGRES] Canh bao ensure_schema: {e}")

    def execute(self, sql: str, params: tuple):
        for attempt in range(2):
            try:
                cur = self.conn.cursor()
                cur.execute(sql, params)
                self.conn.commit()
                cur.close()
                return
            except Exception as e:
                logging.warning(f"[POSTGRES] Loi ghi DB (lan {attempt + 1}): {e}. Thu ket noi lai...")
                try:
                    self.conn.close()
                except Exception:
                    pass
                self.connect()


pg_db = PostgresManager()


def get_evn_tou_tier(now_vn: datetime):
    """
    Khung gio dien san xuat 3 gia EVN theo Quyet dinh 14/2025/QD-TTg & Quyet dinh 963/QD-BCT (tu 04/2026):
      - Gio cao diem (T2-T7): 17:30 - 22:30 (Chu nhat khong co gio cao diem)
      - Gio thap diem (Moi ngay): 00:00 - 06:00
      - Gio binh thuong: Cac khung gio con lai
    """
    weekday = now_vn.weekday()  # 0=Mon .. 6=Sun
    hm = now_vn.hour * 60 + now_vn.minute

    if 0 <= hm < 360:  # 00:00 - 06:00
        return "THAP_DIEM", EVN_RATE_OFFPEAK, 1
    if weekday < 6 and (1050 <= hm < 1350):  # 17:30 - 22:30 Mon-Sat
        return "CAO_DIEM", EVN_RATE_PEAK, 3
    return "BINH_THUONG", EVN_RATE_NORMAL, 2


def calc_capacitor_kvar(p_kw: float, pf_current: float, pf_target: float = PF_TARGET) -> float:
    """Tinh dung luong tu bu Qc = P * (tan(phi1) - tan(phi2)) de nang he so cong suat (TT 39/2015)."""
    pf_c = min(0.999, max(0.10, pf_current))
    pf_t = min(0.999, max(pf_c, pf_target))
    tan1 = math.tan(math.acos(pf_c))
    tan2 = math.tan(math.acos(pf_t))
    return round(max(0.0, p_kw * (tan1 - tan2)), 2)


def process_rss_mb() -> float:
    """RAM thuc (VmRSS) cua chinh tien trinh AI Engine, doc tu /proc cua container Linux."""
    try:
        with open("/proc/self/status", encoding="ascii") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 0.0


def should_log_event(st: DeviceRuntimeState, key: str, cooldown_sec: float = 5.0) -> bool:
    now = time.time()
    if now - st.last_log_ts.get(key, 0.0) >= cooldown_sec:
        st.last_log_ts[key] = now
        return True
    return False


def log_incident_pg(device_id, layer, standard_ref, severity, v, i, p_w, pf, vuf, thermal, leak_ma, ai_score, action, detail):
    pg_db.execute(
        """
        INSERT INTO anomaly_logs (
            device_id, detection_layer, standard_ref, severity,
            voltage, current, power_w, power_factor,
            vuf_pct, thermal_pct, leakage_ma, anomaly_score,
            action_taken, detail
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (device_id, layer, standard_ref, severity, v, i, p_w, pf, vuf, thermal, leak_ma, ai_score, action, detail),
    )


def log_relay_pg(device_id, command, source, standard_ref, latched_state, reason):
    pg_db.execute(
        """
        INSERT INTO relay_events (device_id, command, source, standard_ref, latched_state, reason)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (device_id, command, source, standard_ref, latched_state, reason),
    )


def issue_trip(client, device_id: str, st: DeviceRuntimeState, standard_ref: str, reason: str, ts: str):
    if st.latched_trip:
        return
    st.latched_trip = True
    cmd = {
        "device_id": device_id,
        "command": "TRIP_OFF",
        "latched": True,
        "standard_ref": standard_ref,
        "reason": reason,
        "source": "IEC_SAFETY_ENGINE",
        "timestamp": ts,
    }
    client.publish(f"factory/zone1/{device_id}/relay/cmd", json.dumps(cmd), qos=1)
    log_relay_pg(device_id, "TRIP_OFF", "IEC_SAFETY_ENGINE", standard_ref, True, reason)
    logging.critical(f"[IEC TRIP + LATCH] {device_id} | {standard_ref} | {reason} (Chi Reset thu cong theo IEC 60204-1!)")


def handle_relay_cmd_audit(payload: dict):
    """Dong bo trang thai LATCHED khi Ky su van hanh bam MANUAL_RESET (IEC 60204-1)."""
    device_id = payload.get("device_id")
    cmd = payload.get("command")
    if not device_id:
        return
    st = device_states.setdefault(device_id, DeviceRuntimeState())
    if cmd == "MANUAL_RESET":
        st.latched_trip = False
        st.shed_active = False
        st.thermal_pct = 0.0
        st.sag_sec = 0
        st.swell_sec = 0
        st.unbalance_sec = 0
        st.ai_consec_sec = 0
        log_relay_pg(
            device_id, "MANUAL_RESET", payload.get("source", "OPERATOR_CLI"),
            "IEC 60204-1", False, payload.get("reason", "Manual safety verification & reset")
        )
        logging.info(f"[IEC 60204-1 MANUAL RESET] Da mo khoa LATCH cho {device_id} boi {payload.get('source', 'OPERATOR')}.")
    elif cmd == "RESTORE_SHED":
        st.shed_active = False
        log_relay_pg(
            device_id, "RESTORE_SHED", payload.get("source", "ENERGY_OPT_ENGINE"),
            "ISO 50001:2018", False, payload.get("reason", "Plant demand normalized")
        )


def process_telemetry(client, data: dict):
    global demand_over_sec, total_cost_vnd_session

    device_id = data["device_id"]
    zone = data.get("zone", "Xuong_CNC_01")
    ts = data.get("timestamp", datetime.now(timezone.utc).isoformat())

    profile = DEFAULT_PROFILES.get(
        device_id,
        DeviceProfile(device_id, device_id, "SHEDDABLE", 15.0, data.get("phase_mode", "3P4W"), LEAKAGE_TRIP_IND),
    )
    st = device_states.setdefault(device_id, DeviceRuntimeState())

    va = float(data.get("va", data.get("voltage", 220.0)))
    vb = float(data.get("vb", va if profile.phase_mode == "3P4W" else 0.0))
    vc = float(data.get("vc", va if profile.phase_mode == "3P4W" else 0.0))
    v_avg = float(data.get("voltage", va))
    vuf_pct = float(data.get("vuf_pct", 0.0))

    ia = float(data.get("ia", data.get("current", 0.0)))
    ib = float(data.get("ib", 0.0))
    ic = float(data.get("ic", 0.0))
    i_avg = float(data.get("current", ia))
    i_max = float(data.get("current_max", max(ia, ib, ic)))

    p_w = float(data.get("power_w", 0.0))
    q_var = float(data.get("reactive_var", 0.0))
    s_va = float(data.get("apparent_va", v_avg * i_avg))
    pf = float(data.get("power_factor", 1.0))
    freq = float(data.get("frequency_hz", 50.0))
    thd_v = float(data.get("thd_v_pct", 2.0))
    leak_ma = float(data.get("leakage_ma", 0.0))
    energy_kwh = float(data.get("energy_kwh", 0.0))

    p_kw = p_w / 1000.0
    st.last_power_kw = p_kw

    # --- Normalized 10-feature vector for Layer 2 AI ---
    features = compute_features(st, v_avg, vuf_pct, i_avg, i_max, pf, thd_v, p_w, profile.rated_current, profile.phase_mode)
    v_pu = features["v_pu"]
    i_load_ratio = features["i_load_ratio"]
    i_max_ratio = features["i_max_ratio"]
    i_rolling_std = features["i_rolling_std"]

    # =========================================================================
    # LAYER 1: DETERMINISTIC IEC / IEEE / TT-BCT SAFETY PROTECTION ENGINE
    # =========================================================================
    iec_fault = False
    iec_std = "NONE"
    iec_severity = "NORMAL"
    action_taken = "NONE"

    # 1.1 IEC 60364-4-41 / 60364-4-42 Earth Leakage Protection (30mA / 300mA)
    if leak_ma >= profile.leak_limit_ma:
        iec_fault = True
        iec_std = "IEC 60364-4-42" if profile.leak_limit_ma >= 100 else "IEC 60364-4-41"
        iec_severity = "CRITICAL"
        action_taken = "IEC_TRIP_LATCHED"
        reason = f"Earth Leakage I_delta={leak_ma:.1f}mA >= {profile.leak_limit_ma:.0f}mA"
        issue_trip(client, device_id, st, iec_std, reason, ts)
        if should_log_event(st, "LEAK", 3.0):
            log_incident_pg(device_id, "IEC_SAFETY", iec_std, "CRITICAL", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, 0.0, action_taken, reason)

    # 1.2 IEC 60947-2 Instantaneous Short-Circuit & IEC 60947-4-1 Inverse-Time Thermal Overload (I^2*t)
    if i_max_ratio >= 8.0:
        st.thermal_pct = 100.0
        iec_fault = True
        iec_std = "IEC 60947-2"
        iec_severity = "CRITICAL"
        action_taken = "IEC_TRIP_LATCHED"
        reason = f"Short-Circuit I_max={i_max:.1f}A ({i_max_ratio:.1f}x Ie)"
        issue_trip(client, device_id, st, iec_std, reason, ts)
        if should_log_event(st, "SC", 3.0):
            log_incident_pg(device_id, "IEC_SAFETY", iec_std, "CRITICAL", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, 0.0, action_taken, reason)
    elif i_max_ratio > 1.15:
        # Tich luy nhiet nghich dao thoi gian: cho phep Inrush 4.2x trong 2s (~71%), nhung cat qua tai 2.5x sau ~10s!
        st.thermal_pct = min(100.0, st.thermal_pct + ((i_max_ratio ** 2) - (1.15 ** 2)) * 2.2)
        if st.thermal_pct >= 100.0:
            iec_fault = True
            iec_std = "IEC 60947-4-1"
            iec_severity = "CRITICAL"
            action_taken = "IEC_TRIP_LATCHED"
            reason = f"Thermal Overload 100% (I_max={i_max:.1f}A, {i_max_ratio:.2f}x Ie)"
            issue_trip(client, device_id, st, iec_std, reason, ts)
            if should_log_event(st, "OV_TRIP", 4.0):
                log_incident_pg(device_id, "IEC_SAFETY", iec_std, "CRITICAL", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, 0.0, action_taken, reason)
        elif st.thermal_pct >= 50.0 and i_max_ratio >= 3.2:
            # Ghi nhan dong khoi dong Inrush hop le -> KHONG cat nham!
            action_taken = "INRUSH_ABSORBED"
            logging.info(f"[IEC 60947-4-1 INRUSH] {device_id} dong khoi dong {i_max:.1f}A ({i_max_ratio:.1f}x Ie), Thermal={st.thermal_pct:.1f}% < 100% -> Cho phep khoi dong!")
        elif st.thermal_pct >= 75.0:
            iec_severity = "WARNING"
            action_taken = "THERMAL_WARNING"
            if should_log_event(st, "OV_WARN", 4.0):
                log_incident_pg(device_id, "IEC_SAFETY", "IEC 60947-4-1", "WARNING", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, 0.0, action_taken, f"Thermal capacity {st.thermal_pct:.1f}% (I={i_max:.1f}A)")
    else:
        st.thermal_pct = max(0.0, st.thermal_pct - 8.0)

    # 1.3 NEMA MG1 & TT 39/2015 (Dieu 6) 3-Phase Voltage Unbalance / Phase Loss
    if profile.phase_mode == "3P4W" and not st.latched_trip:
        phase_loss = min(va, vb, vc) < 50.0
        if vuf_pct > 5.0 or phase_loss:
            st.unbalance_sec += 1
            if st.unbalance_sec >= 2:
                iec_fault = True
                iec_std = "NEMA MG1 / TT39-2015"
                iec_severity = "CRITICAL"
                action_taken = "IEC_TRIP_LATCHED"
                reason = f"Phase Unbalance VUF={vuf_pct:.2f}% (>5% limit) V=({va:.1f},{vb:.1f},{vc:.1f})V"
                issue_trip(client, device_id, st, iec_std, reason, ts)
                if should_log_event(st, "VUF", 4.0):
                    log_incident_pg(device_id, "IEC_SAFETY", iec_std, "CRITICAL", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, 0.0, action_taken, reason)
        else:
            st.unbalance_sec = 0
            if vuf_pct >= 2.0 and should_log_event(st, "VUF_W", 10.0):
                log_incident_pg(device_id, "IEC_SAFETY", "NEMA MG1", "WARNING", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, 0.0, "DERATING_WARNING", f"VUF={vuf_pct:.2f}% >= 2% (can giam tai dong co)")

    # 1.4 IEEE 1159 / IEC 61000-4-30 Voltage Sag & Swell with 2% Hysteresis
    if not st.sag_active and v_pu < 0.90:
        st.sag_active = True
    elif st.sag_active and v_pu >= 0.92:
        st.sag_active = False
        st.sag_sec = 0

    if st.sag_active and not st.latched_trip:
        st.sag_sec += 1
        if v_pu < 0.85 and st.sag_sec >= 4:
            iec_fault = True
            iec_std = "IEEE 1159 / IEC 61000-4-30"
            iec_severity = "CRITICAL"
            action_taken = "IEC_TRIP_LATCHED"
            reason = f"Sustained Severe Voltage Sag V={v_avg:.1f}V ({v_pu:.2f} pu) for {st.sag_sec}s"
            issue_trip(client, device_id, st, iec_std, reason, ts)
            if should_log_event(st, "SAG", 4.0):
                log_incident_pg(device_id, "IEC_SAFETY", iec_std, "CRITICAL", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, 0.0, action_taken, reason)

    if not st.swell_active and v_pu > 1.10:
        st.swell_active = True
    elif st.swell_active and v_pu <= 1.08:
        st.swell_active = False
        st.swell_sec = 0

    if st.swell_active and not st.latched_trip:
        st.swell_sec += 1
        if v_pu > 1.15 and st.swell_sec >= 4:
            iec_fault = True
            iec_std = "IEEE 1159 / IEC 61000-4-30"
            iec_severity = "CRITICAL"
            action_taken = "IEC_TRIP_LATCHED"
            reason = f"Sustained Severe Voltage Swell V={v_avg:.1f}V ({v_pu:.2f} pu) for {st.swell_sec}s"
            issue_trip(client, device_id, st, iec_std, reason, ts)
            if should_log_event(st, "SWELL", 4.0):
                log_incident_pg(device_id, "IEC_SAFETY", iec_std, "CRITICAL", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, 0.0, action_taken, reason)

    # =========================================================================
    # LAYER 2: LOCAL AI ANOMALY DETECTION (ISOLATION FOREST - EARLY WARNING)
    # =========================================================================
    ai_anomaly = 0
    ai_score = 0.15
    ai_infer_ms = None   # None = mau nay AI khong chay (may da ngat / dang khoi dong)
    # Chi chay AI khi may dang van hanh (khong bi ngat dien) va khong phai luc khoi dong Inrush
    own = device_models.get(device_id)
    ai_model, ai_scaler = (own["model"], own["scaler"]) if own else (model, scaler)
    running = i_avg > (own["meta"]["min_current_a"] if own else DEFAULT_MIN_CURRENT)
    st.run_samples = st.run_samples + 1 if running else 0
    # Model rieng khong hoc luc vua bat may, nen cho cua so truot day roi moi cham diem
    settled = own is None or st.run_samples > WINDOW
    if running and settled and not st.latched_trip and action_taken != "INRUSH_ABSORBED":
        feat = np.array([[features[c] for c in FEATURE_COLS]])
        t_infer = time.perf_counter()
        feat_scaled = ai_scaler.transform(feat)
        pred = int(ai_model.predict(feat_scaled)[0])
        ai_score = float(ai_model.decision_function(feat_scaled)[0])
        ai_infer_ms = (time.perf_counter() - t_infer) * 1000.0
        if pred == -1:
            st.ai_consec_sec += 1
            if st.ai_consec_sec >= 3:
                ai_anomaly = 1
                if not iec_fault:
                    action_taken = "AI_EARLY_WARNING"
                    if should_log_event(st, "AI_WARN", 5.0):
                        reasons = format_reasons(explain_anomaly(ai_model, feat_scaled, FEATURE_COLS))
                        detail = (
                            f"AI phat hien bat thuong. Ly do chinh: {reasons}. (Score={ai_score:.3f}, "
                            f"I_std={i_rolling_std:.3f}, PF={pf:.2f}, THD={thd_v:.1f}%) -> Canh bao bao tri du doan"
                        )
                        log_incident_pg(device_id, "AI_ISOLATION_FOREST", "Liu et al. ICDM 2008", "WARNING", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, round(ai_score, 4), action_taken, detail)
                        logging.warning(f"[AI EARLY WARNING] {device_id} | {detail}")
        else:
            st.ai_consec_sec = 0
    else:
        st.ai_consec_sec = 0

    # =========================================================================
    # LAYER 3: INDUSTRIAL ENERGY OPTIMIZATION (ISO 50001 + EVN TOU + TT 39/2015)
    # =========================================================================
    now_vn = datetime.now(VN_TZ)
    evn_tier, evn_rate_vnd, evn_tier_code = get_evn_tou_tier(now_vn)
    cost_vnd_per_hr = p_kw * evn_rate_vnd
    total_cost_vnd_session += cost_vnd_per_hr / 3600.0

    # 3.1 Kiem soat he so cong suat cos(phi) >= 0.90 (Thong tu 39/2015/TT-BCT) & tinh tu bu Qc
    pf_penalty_risk = 0
    recommended_kvar = 0.0
    if i_load_ratio >= 0.20 and pf < PF_MIN_LIMIT and not st.latched_trip:
        st.low_pf_sec += 1
        pf_penalty_risk = 1
        recommended_kvar = calc_capacitor_kvar(p_kw, pf, PF_TARGET)
        if st.low_pf_sec >= 4 and not iec_fault and should_log_event(st, "PF_PEN", 8.0):
            detail = (
                f"cos(phi)={pf:.2f} < {PF_MIN_LIMIT} (Nguy co phat cong suat phan khang TT 39/2015). "
                f"De xuat dong tu bu APFC +{recommended_kvar:.2f} kVAr (KHONG ngat may san xuat!)."
            )
            log_incident_pg(device_id, "ENERGY_OPT", "TT 39/2015/TT-BCT", "ADVISORY", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, round(ai_score, 4), "APFC_COMPENSATE_ADVISORY", detail)
            client.publish(f"factory/zone1/{device_id}/energy/advisory", json.dumps({"device_id": device_id, "type": "PF_PENALTY_RISK", "pf": pf, "recommended_kvar": recommended_kvar, "standard": "TT 39/2015/TT-BCT"}), qos=1)
            logging.warning(f"[ENERGY OPT - TT 39/2015] {device_id} | {detail}")
    else:
        st.low_pf_sec = 0

    # 3.2 Phat hien song hai dien ap THD_V > 6.5% (TT 39/2015 Dieu 7) / > 8% (IEEE 519-2022)
    if thd_v > 6.5 and not st.latched_trip and should_log_event(st, "THD", 10.0):
        std = "IEEE 519-2022" if thd_v > 8.0 else "TT 39/2015/TT-BCT (Dieu 7)"
        log_incident_pg(device_id, "ENERGY_OPT", std, "WARNING", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, round(ai_score, 4), "HARMONIC_FILTER_ADVISORY", f"THD_V={thd_v:.2f}% vuot nguong {std}")

    # 3.3 Phat hien lang phi chay khong tai (Idle Power Waste - ISO 50001)
    if 0.15 <= i_load_ratio <= 0.36 and pf < 0.68 and i_rolling_std < 0.05 and not st.latched_trip:
        st.idle_waste_sec += 1
        if st.idle_waste_sec >= 6 and should_log_event(st, "IDLE", 10.0):
            waste_vnd_hr = round(cost_vnd_per_hr, 0)
            detail = f"May chay khong tai keo dai ({p_kw:.2f}kW, PF={pf:.2f}, lang phi ~{waste_vnd_hr:,.0f} VND/gio khung {evn_tier}) -> De xuat dua ve che do Standby."
            log_incident_pg(device_id, "ENERGY_OPT", "ISO 50001:2018", "ADVISORY", v_avg, i_avg, p_w, pf, vuf_pct, st.thermal_pct, leak_ma, round(ai_score, 4), "IDLE_WASTE_ADVISORY", detail)
            logging.warning(f"[ISO 50001 IDLE WASTE] {device_id} | {detail}")
    else:
        st.idle_waste_sec = 0

    # 3.4 Kiem soat Cong suat dinh cua so truot 15 phut & Tu dong Cat tai phu tro (Load Shedding)
    # Cap nhat tong cong suat toan nha may khi nhan ban tin tu thiet bi chinh DEV_001 (1 lan/giay)
    plant_instant_kw = sum(s.last_power_kw for s in device_states.values())
    if device_id == "DEV_001" or len(device_states) == 1:
        plant_demand_window.append(plant_instant_kw)
    plant_demand_kw = float(np.mean(plant_demand_window)) if plant_demand_window else plant_instant_kw

    if plant_demand_kw > PLANT_DEMAND_LIMIT_KW:
        demand_over_sec += 1
        if demand_over_sec >= 4:
            # Chi cat tai SHEDDABLE (VD: DEV_002 HVAC), GIU NGUYEN tai CRITICAL (DEV_001 CNC)!
            for shed_id, shed_prof in DEFAULT_PROFILES.items():
                if shed_prof.priority == "SHEDDABLE" and shed_id in device_states:
                    shed_st = device_states[shed_id]
                    if not shed_st.shed_active and not shed_st.latched_trip and shed_st.last_power_kw > 0.5:
                        shed_st.shed_active = True
                        reason = f"Plant Demand {plant_demand_kw:.2f}kW > Limit {PLANT_DEMAND_LIMIT_KW:.1f}kW ({evn_tier}) -> Cat tai phu tro bao ve dinh 15 phut!"
                        cmd = {
                            "device_id": shed_id,
                            "command": "SHED_LOAD",
                            "latched": False,
                            "standard_ref": "ISO 50001:2018",
                            "reason": reason,
                            "source": "ENERGY_OPT_ENGINE",
                            "timestamp": ts,
                        }
                        client.publish(f"factory/zone1/{shed_id}/relay/cmd", json.dumps(cmd), qos=1)
                        log_relay_pg(shed_id, "SHED_LOAD", "ENERGY_OPT_ENGINE", "ISO 50001:2018", False, reason)
                        log_incident_pg(shed_id, "ENERGY_OPT", "ISO 50001:2018", "WARNING", v_avg, i_avg, plant_demand_kw * 1000.0, pf, vuf_pct, shed_st.thermal_pct, leak_ma, 0.0, "AUTO_LOAD_SHEDDING", reason)
                        logging.critical(f"[ISO 50001 LOAD SHEDDING] Cat tai phu tro {shed_id} | {reason}")
    else:
        demand_over_sec = 0

    # =========================================================================
    # WRITE TIME-SERIES METRICS TO INFLUXDB 2.7
    # =========================================================================
    point = (
        Point("power_metrics")
        .tag("device_id", device_id)
        .tag("zone", zone)
        .tag("priority", profile.priority)
        .tag("evn_tier", evn_tier)
        .field("va", va).field("vb", vb).field("vc", vc)
        .field("voltage", v_avg).field("vuf_pct", vuf_pct)
        .field("ia", ia).field("ib", ib).field("ic", ic)
        .field("current", i_avg).field("current_max", i_max)
        .field("power_w", p_w).field("power_kw", round(p_kw, 3))
        .field("reactive_var", q_var).field("apparent_va", s_va)
        .field("power_factor", pf).field("frequency_hz", freq)
        .field("thd_v_pct", thd_v).field("leakage_ma", leak_ma)
        .field("energy_kwh", energy_kwh)
        .field("thermal_pct", round(st.thermal_pct, 2))
        .field("latched_trip", 1 if st.latched_trip else 0)
        .field("ai_anomaly", ai_anomaly)
        .field("ai_score", round(ai_score, 4))
        .field("plant_demand_kw", round(plant_demand_kw, 3))
        .field("demand_limit_kw", PLANT_DEMAND_LIMIT_KW)
        .field("cost_vnd_per_hr", round(cost_vnd_per_hr, 1))
        .field("evn_tier_code", evn_tier_code)
        .field("pf_penalty_risk", pf_penalty_risk)
        .field("recommended_kvar", recommended_kvar)
        .field("simulated", 1 if data.get("simulated") else 0)   # de khong lan so do mo phong voi so do that
        .field("ai_rss_mb", round(process_rss_mb(), 1))
    )
    if ai_infer_ms is not None:
        point = point.field("ai_infer_ms", round(ai_infer_ms, 3))
    write_api.write(bucket=INFLUX_BUCKET, org=INFLUX_ORG, record=point)

    if not iec_fault and ai_anomaly == 0:
        logging.info(
            f"[OK | {device_id}] V={v_avg:.1f}V (VUF={vuf_pct:.1f}%) | I={i_avg:.1f}A (Therm={st.thermal_pct:.0f}%) | "
            f"P={p_kw:.2f}kW | PF={pf:.2f} | PlantDem={plant_demand_kw:.2f}/{PLANT_DEMAND_LIMIT_KW}kW | "
            f"EVN={evn_tier} | AI={ai_score:.3f}"
        )


def on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
        if msg.topic.endswith("/telemetry"):
            process_telemetry(client, payload)
        elif msg.topic.endswith("/relay/cmd"):
            handle_relay_cmd_audit(payload)
    except Exception as e:
        logging.error(f"Loi xu ly ban tin ({msg.topic}): {e}")


def main():
    mqtt_client = mqtt.Client(client_id="Docker_Edge_Hybrid_AI_Engine")
    mqtt_client.username_pw_set(MQTT_USER, MQTT_PASS)
    # Xac thuc TLS chat che (KHONG dung tls_insecure_set(True)!)
    mqtt_client.tls_set(ca_certs=CA_CERT, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLSv1_2)
    mqtt_client.will_set("factory/engine/status", json.dumps({"status": "OFFLINE"}), qos=1, retain=True)
    mqtt_client.on_message = on_message

    def on_connect(c, userdata, flags, rc):
        if rc == 0:
            c.publish("factory/engine/status", json.dumps({"status": "ONLINE"}), qos=1, retain=True)
            c.subscribe("factory/+/+/telemetry", qos=1)
            c.subscribe("factory/+/+/relay/cmd", qos=1)
            logging.info("Hybrid AI & IEC Safety Engine da ket noi MQTT TLS (verified CA + Auth) va san sang!")
        else:
            logging.error(f"Ket noi MQTT that bai (rc={rc})")

    mqtt_client.on_connect = on_connect

    while True:
        try:
            mqtt_client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
            break
        except Exception as e:
            logging.warning(f"Doi MQTT Broker ({MQTT_BROKER}:{MQTT_PORT})... ({e})")
            time.sleep(3)

    mqtt_client.loop_forever()


if __name__ == "__main__":
    main()

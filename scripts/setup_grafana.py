"""
Grafana Auto-Provisioning Script (InfluxDB 2.7 + PostgreSQL 15)
- 6 Top-Row Color-Coded Status Cards (Xanh / Vang / Do) de nhin phat hieu ngay khi thuyet trinh
- 6 Time-Series Charts voi duong ke nguong ngang (Threshold Lines) & truc Y kep ro rang
- 2 PostgreSQL Audit Tables (Nhat ky Bao ve IEC/AI/ISO 50001 & Lich su Relay Manual Reset)
"""

import os
import json
import time
import base64
import urllib.request
import urllib.error


def load_env(path=".env"):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


load_env()

GRAFANA_URL = "http://localhost:3000"
GF_USER = os.getenv("GRAFANA_USER", "admin")
GF_PASS = os.getenv("GRAFANA_PASS", "admin")
AUTH = base64.b64encode(f"{GF_USER}:{GF_PASS}".encode("utf-8")).decode("utf-8")
HEADERS = {"Content-Type": "application/json", "Authorization": f"Basic {AUTH}"}

INFLUX_ORG = os.getenv("INFLUX_ORG", "industrial_org")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET", "energy_bucket")
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN", "my-super-secret-edge-token-2026")
PG_DB = os.getenv("PG_DB", "energy_management")
PG_USER = os.getenv("PG_USER", "edge_admin")
PG_PASS = os.getenv("PG_PASS", "edge_password123")


def wait_for_grafana(timeout_sec: int = 45):
    start = time.time()
    while time.time() - start < timeout_sec:
        try:
            with urllib.request.urlopen(f"{GRAFANA_URL}/api/health", timeout=3) as res:
                if res.status == 200:
                    return True
        except Exception:
            time.sleep(2)
    return False


def api_call(path, method="POST", data=None):
    req = urllib.request.Request(f"{GRAFANA_URL}{path}", method=method, headers=HEADERS)
    if data is not None:
        req.data = json.dumps(data).encode("utf-8")
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        try:
            return json.loads(body)
        except Exception:
            return {"error": body, "status": e.code}


def flux_last_field(field_name: str, device_id: str = "DEV_001") -> str:
    return (
        f'from(bucket: "{INFLUX_BUCKET}")\n'
        '  |> range(start: -5m)\n'
        f'  |> filter(fn: (r) => r["_measurement"] == "power_metrics" and r["device_id"] == "{device_id}")\n'
        f'  |> filter(fn: (r) => r["_field"] == "{field_name}")\n'
        '  |> last()'
    )


def build_dashboard_payload() -> dict:
    panels = [
        # =====================================================================
        # HANG 1 (y=0, h=4): 6 O TRANG THAI XANH / VANG / DO DE DOC NHANH
        # =====================================================================
        {
            "id": 101,
            "title": "Trang thai Relay CNC (IEC 60204-1)",
            "type": "stat",
            "gridPos": {"h": 4, "w": 4, "x": 0, "y": 0},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{"refId": "A", "query": flux_last_field("latched_trip")}],
            "options": {
                "colorMode": "background",
                "graphMode": "none",
                "textMode": "value",
                "reduceOptions": {"calcs": ["lastNotNull"]},
            },
            "fieldConfig": {
                "defaults": {
                    "mappings": [
                        {
                            "type": "value",
                            "options": {
                                "0": {"text": "AN TOAN (CLOSED)", "color": "green"},
                                "1": {"text": "NGAT & KHOA LATCH!", "color": "red"},
                            },
                        }
                    ],
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "green", "value": None},
                            {"color": "red", "value": 1},
                        ],
                    },
                },
                "overrides": [],
            },
        },
        {
            "id": 102,
            "title": "Nhiet Dong co CNC (IEC 60947)",
            "type": "gauge",
            "gridPos": {"h": 4, "w": 4, "x": 4, "y": 0},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{"refId": "A", "query": flux_last_field("thermal_pct")}],
            "options": {
                "showThresholdLabels": True,
                "showThresholdMarkers": True,
                "reduceOptions": {"calcs": ["lastNotNull"]},
            },
            "fieldConfig": {
                "defaults": {
                    "unit": "percent",
                    "min": 0,
                    "max": 100,
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "green", "value": None},
                            {"color": "orange", "value": 75},
                            {"color": "red", "value": 100},
                        ],
                    },
                },
                "overrides": [],
            },
        },
        {
            "id": 103,
            "title": "Lech ap 3 pha VUF (NEMA MG1)",
            "type": "stat",
            "gridPos": {"h": 4, "w": 4, "x": 8, "y": 0},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{"refId": "A", "query": flux_last_field("vuf_pct")}],
            "options": {
                "colorMode": "background",
                "graphMode": "none",
                "reduceOptions": {"calcs": ["lastNotNull"]},
            },
            "fieldConfig": {
                "defaults": {
                    "unit": "percent",
                    "decimals": 1,
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "green", "value": None},
                            {"color": "orange", "value": 2},
                            {"color": "red", "value": 5},
                        ],
                    },
                },
                "overrides": [],
            },
        },
        {
            "id": 104,
            "title": "He so cong suat cos(phi) (TT 39)",
            "type": "stat",
            "gridPos": {"h": 4, "w": 4, "x": 12, "y": 0},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{"refId": "A", "query": flux_last_field("power_factor")}],
            "options": {
                "colorMode": "background",
                "graphMode": "none",
                "reduceOptions": {"calcs": ["lastNotNull"]},
            },
            "fieldConfig": {
                "defaults": {
                    "decimals": 2,
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "red", "value": None},
                            {"color": "orange", "value": 0.80},
                            {"color": "green", "value": 0.90},
                        ],
                    },
                },
                "overrides": [],
            },
        },
        {
            "id": 105,
            "title": "Dong ro dat I_delta (IEC 60364)",
            "type": "stat",
            "gridPos": {"h": 4, "w": 4, "x": 16, "y": 0},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{"refId": "A", "query": flux_last_field("leakage_ma")}],
            "options": {
                "colorMode": "background",
                "graphMode": "none",
                "reduceOptions": {"calcs": ["lastNotNull"]},
            },
            "fieldConfig": {
                "defaults": {
                    "unit": "mA",
                    "decimals": 0,
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "green", "value": None},
                            {"color": "orange", "value": 100},
                            {"color": "red", "value": 300},
                        ],
                    },
                },
                "overrides": [],
            },
        },
        {
            "id": 106,
            "title": "Canh bao AI Local (iForest)",
            "type": "stat",
            "gridPos": {"h": 4, "w": 4, "x": 20, "y": 0},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{"refId": "A", "query": flux_last_field("ai_anomaly")}],
            "options": {
                "colorMode": "background",
                "graphMode": "none",
                "textMode": "value",
                "reduceOptions": {"calcs": ["lastNotNull"]},
            },
            "fieldConfig": {
                "defaults": {
                    "mappings": [
                        {
                            "type": "value",
                            "options": {
                                "0": {"text": "BINH THUONG", "color": "green"},
                                "1": {"text": "AI BAT THUONG!", "color": "red"},
                            },
                        }
                    ],
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "green", "value": None},
                            {"color": "red", "value": 1},
                        ],
                    },
                },
                "overrides": [],
            },
        },

        # =====================================================================
        # HANG 2 (y=4, h=8): DIEN AP 3 PHA & DONG DIEN / NHIET DONG CO
        # =====================================================================
        {
            "id": 1,
            "title": "1. Dien ap 3 pha Va, Vb, Vc (V) - Vach Vang 198V / Vach Do 187V (IEEE 1159 & TT 39)",
            "type": "timeseries",
            "gridPos": {"h": 8, "w": 12, "x": 0, "y": 4},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{
                "refId": "A",
                "query": (
                    f'from(bucket: "{INFLUX_BUCKET}")\n'
                    '  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
                    '  |> filter(fn: (r) => r["_measurement"] == "power_metrics" and r["device_id"] == "DEV_001")\n'
                    '  |> filter(fn: (r) => r["_field"] == "va" or r["_field"] == "vb" or r["_field"] == "vc")\n'
                    '  |> aggregateWindow(every: 2s, fn: mean, createEmpty: false)'
                ),
            }],
            "fieldConfig": {
                "defaults": {
                    "unit": "volt",
                    "min": 155,
                    "max": 250,
                    "custom": {
                        "lineWidth": 2,
                        "thresholdsStyle": {"mode": "line"},
                    },
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "red", "value": None},
                            {"color": "orange", "value": 187},
                            {"color": "green", "value": 198},
                            {"color": "orange", "value": 231},
                            {"color": "red", "value": 242},
                        ],
                    },
                },
                "overrides": [],
            },
        },
        {
            "id": 2,
            "title": "2. Dong dien 3 pha (A) & Dung luong Nhiet % (Truc phai - Vach Do 100% IEC 60947-4-1)",
            "type": "timeseries",
            "gridPos": {"h": 8, "w": 12, "x": 12, "y": 4},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{
                "refId": "A",
                "query": (
                    f'from(bucket: "{INFLUX_BUCKET}")\n'
                    '  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
                    '  |> filter(fn: (r) => r["_measurement"] == "power_metrics" and r["device_id"] == "DEV_001")\n'
                    '  |> filter(fn: (r) => r["_field"] == "ia" or r["_field"] == "ib" or r["_field"] == "ic" or r["_field"] == "thermal_pct")\n'
                    '  |> aggregateWindow(every: 2s, fn: mean, createEmpty: false)'
                ),
            }],
            "fieldConfig": {
                "defaults": {
                    "unit": "amp",
                    "min": 0,
                    "custom": {"lineWidth": 2},
                },
                "overrides": [
                    {
                        "matcher": {"id": "byRegexp", "options": ".*thermal_pct.*"},
                        "properties": [
                            {"id": "displayName", "value": "Nhiet dong co (%)"},
                            {"id": "unit", "value": "percent"},
                            {"id": "min", "value": 0},
                            {"id": "max", "value": 105},
                            {"id": "custom.axisPlacement", "value": "right"},
                            {"id": "custom.lineWidth", "value": 3},
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "red"}},
                            {"id": "custom.thresholdsStyle", "value": {"mode": "line"}},
                            {
                                "id": "thresholds",
                                "value": {
                                    "mode": "absolute",
                                    "steps": [
                                        {"color": "green", "value": None},
                                        {"color": "orange", "value": 75},
                                        {"color": "red", "value": 100},
                                    ],
                                },
                            },
                        ],
                    }
                ],
            },
        },

        # =====================================================================
        # HANG 3 (y=12, h=8): DINH DEMAND ISO 50001 & HE SO CONG SUAT TT 39
        # =====================================================================
        {
            "id": 3,
            "title": "3. Cong suat tung may (kW) & Dinh Demand Nha may vs Duong Do Net Dut Cat tai (ISO 50001)",
            "type": "timeseries",
            "gridPos": {"h": 8, "w": 12, "x": 0, "y": 12},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{
                "refId": "A",
                "query": (
                    f'from(bucket: "{INFLUX_BUCKET}")\n'
                    '  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
                    '  |> filter(fn: (r) => r["_measurement"] == "power_metrics")\n'
                    '  |> filter(fn: (r) => r["_field"] == "power_kw" or (r["device_id"] == "DEV_001" and (r["_field"] == "plant_demand_kw" or r["_field"] == "demand_limit_kw")))\n'
                    '  |> aggregateWindow(every: 2s, fn: last, createEmpty: false)'
                ),
            }],
            "fieldConfig": {
                "defaults": {
                    "unit": "kwatt",
                    "min": 0,
                    "custom": {"lineWidth": 2},
                },
                "overrides": [
                    {
                        "matcher": {"id": "byRegexp", "options": ".*demand_limit_kw.*"},
                        "properties": [
                            {"id": "displayName", "value": "NGUONG TRAN DEMAND (Cat HVAC)"},
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "red"}},
                            {"id": "custom.lineWidth", "value": 3},
                            {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 5]}},
                        ],
                    },
                    {
                        "matcher": {"id": "byRegexp", "options": ".*plant_demand_kw.*"},
                        "properties": [
                            {"id": "displayName", "value": "Tong Demand Nha may (kW)"},
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "orange"}},
                            {"id": "custom.lineWidth", "value": 3},
                        ],
                    },
                ],
            },
        },
        {
            "id": 4,
            "title": "4. He so cong suat cos(phi) (Vach Do 0.90 TT 39/2015) & Tu bu de xuat Qc (kVAr - Truc phai)",
            "type": "timeseries",
            "gridPos": {"h": 8, "w": 12, "x": 12, "y": 12},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{
                "refId": "A",
                "query": (
                    f'from(bucket: "{INFLUX_BUCKET}")\n'
                    '  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
                    '  |> filter(fn: (r) => r["_measurement"] == "power_metrics" and r["device_id"] == "DEV_001")\n'
                    '  |> filter(fn: (r) => r["_field"] == "power_factor" or r["_field"] == "recommended_kvar")\n'
                    '  |> aggregateWindow(every: 2s, fn: mean, createEmpty: false)'
                ),
            }],
            "fieldConfig": {
                "defaults": {
                    "min": 0.4,
                    "max": 1.02,
                    "custom": {
                        "lineWidth": 2,
                        "thresholdsStyle": {"mode": "line"},
                    },
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "red", "value": None},
                            {"color": "green", "value": 0.90},
                        ],
                    },
                },
                "overrides": [
                    {
                        "matcher": {"id": "byRegexp", "options": ".*recommended_kvar.*"},
                        "properties": [
                            {"id": "displayName", "value": "Tu bu de xuat Qc (kVAr)"},
                            {"id": "unit", "value": "kvar"},
                            {"id": "min", "value": 0},
                            {"id": "max", "value": 15},
                            {"id": "custom.axisPlacement", "value": "right"},
                            {"id": "custom.drawStyle", "value": "bars"},
                            {"id": "custom.fillOpacity", "value": 40},
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "purple"}},
                            {"id": "custom.thresholdsStyle", "value": {"mode": "off"}},
                        ],
                    }
                ],
            },
        },

        # =====================================================================
        # HANG 4 (y=20, h=7): DONG RO / SONG HAI & DIEM AI / CHI PHI EVN
        # =====================================================================
        {
            "id": 5,
            "title": "5. Dong ro dat I_delta (Vach Do 300mA IEC 60364-4-42) & Song hai THD_V% (Truc phai)",
            "type": "timeseries",
            "gridPos": {"h": 7, "w": 12, "x": 0, "y": 20},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{
                "refId": "A",
                "query": (
                    f'from(bucket: "{INFLUX_BUCKET}")\n'
                    '  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
                    '  |> filter(fn: (r) => r["_measurement"] == "power_metrics" and r["device_id"] == "DEV_001")\n'
                    '  |> filter(fn: (r) => r["_field"] == "leakage_ma" or r["_field"] == "thd_v_pct")\n'
                    '  |> aggregateWindow(every: 2s, fn: max, createEmpty: false)'
                ),
            }],
            "fieldConfig": {
                "defaults": {
                    "unit": "mA",
                    "min": 0,
                    "custom": {
                        "lineWidth": 2,
                        "thresholdsStyle": {"mode": "line"},
                    },
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "green", "value": None},
                            {"color": "orange", "value": 100},
                            {"color": "red", "value": 300},
                        ],
                    },
                },
                "overrides": [
                    {
                        "matcher": {"id": "byRegexp", "options": ".*thd_v_pct.*"},
                        "properties": [
                            {"id": "displayName", "value": "Song hai THD_V (%)"},
                            {"id": "unit", "value": "percent"},
                            {"id": "min", "value": 0},
                            {"id": "max", "value": 12},
                            {"id": "custom.axisPlacement", "value": "right"},
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "yellow"}},
                            {"id": "custom.thresholdsStyle", "value": {"mode": "off"}},
                        ],
                    }
                ],
            },
        },
        {
            "id": 6,
            "title": "6. Diem AI Isolation Forest (Duoi vach Do 0.0 = Bat thuong) & Chi phi dien EVN (VND/h - Truc phai)",
            "type": "timeseries",
            "gridPos": {"h": 7, "w": 12, "x": 12, "y": 20},
            "datasource": {"type": "influxdb", "uid": "edge_influxdb_uid"},
            "targets": [{
                "refId": "A",
                "query": (
                    f'from(bucket: "{INFLUX_BUCKET}")\n'
                    '  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
                    '  |> filter(fn: (r) => r["_measurement"] == "power_metrics" and r["device_id"] == "DEV_001")\n'
                    '  |> filter(fn: (r) => r["_field"] == "ai_score" or r["_field"] == "cost_vnd_per_hr")\n'
                    '  |> aggregateWindow(every: 2s, fn: last, createEmpty: false)'
                ),
            }],
            "fieldConfig": {
                "defaults": {
                    "min": -0.35,
                    "max": 0.30,
                    "custom": {
                        "lineWidth": 2,
                        "thresholdsStyle": {"mode": "line+area"},
                    },
                    "thresholds": {
                        "mode": "absolute",
                        "steps": [
                            {"color": "red", "value": None},
                            {"color": "green", "value": 0},
                        ],
                    },
                },
                "overrides": [
                    {
                        "matcher": {"id": "byRegexp", "options": ".*cost_vnd_per_hr.*"},
                        "properties": [
                            {"id": "displayName", "value": "Chi phi dien EVN (VND/gio)"},
                            {"id": "unit", "value": "short"},
                            {"id": "min", "value": 0},
                            {"id": "custom.axisPlacement", "value": "right"},
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "blue"}},
                            {"id": "custom.thresholdsStyle", "value": {"mode": "off"}},
                        ],
                    }
                ],
            },
        },

        # =====================================================================
        # HANG 5 & 6 (y=27 & y=36): BANG NHAT KY POSTGRESQL CO TO MAU MUC DO
        # =====================================================================
        {
            "id": 7,
            "title": "7. Nhat ky Bao ve IEC, Canh bao som AI & Khuyen nghi Toi uu Nang luong (PostgreSQL)",
            "type": "table",
            "gridPos": {"h": 9, "w": 24, "x": 0, "y": 27},
            "datasource": {"type": "grafana-postgresql-datasource", "uid": "edge_postgres_uid"},
            "targets": [{
                "refId": "A",
                "rawSql": (
                    'SELECT detected_at AS "Thoi gian", device_id AS "Thiet bi", '
                    'detection_layer AS "Lop phat hien", standard_ref AS "Tieu chuan", '
                    'severity AS "Muc do", ROUND(voltage::numeric,1) AS "V(V)", '
                    'ROUND(current::numeric,1) AS "I(A)", ROUND(power_factor::numeric,2) AS "PF", '
                    'ROUND(vuf_pct::numeric,1) AS "VUF%", ROUND(thermal_pct::numeric,0) AS "Nhiet%", '
                    'ROUND(leakage_ma::numeric,0) AS "Ro(mA)", action_taken AS "Hanh dong", detail AS "Chi tiet" '
                    'FROM anomaly_logs ORDER BY detected_at DESC LIMIT 25;'
                ),
                "format": "table",
            }],
            "fieldConfig": {
                "defaults": {},
                "overrides": [
                    {
                        "matcher": {"id": "byName", "options": "Muc do"},
                        "properties": [
                            {"id": "custom.cellOptions", "value": {"type": "color-background"}},
                            {
                                "id": "mappings",
                                "value": [
                                    {
                                        "type": "value",
                                        "options": {
                                            "CRITICAL": {"color": "red", "text": "CRITICAL"},
                                            "WARNING": {"color": "orange", "text": "WARNING"},
                                            "ADVISORY": {"color": "blue", "text": "ADVISORY"},
                                        },
                                    }
                                ],
                            },
                        ],
                    }
                ],
            },
        },
        {
            "id": 8,
            "title": "8. Lich su Dong/Ngat IoT Relay, Cat tai ISO 50001 & Manual Reset IEC 60204-1 (PostgreSQL)",
            "type": "table",
            "gridPos": {"h": 7, "w": 24, "x": 0, "y": 36},
            "datasource": {"type": "grafana-postgresql-datasource", "uid": "edge_postgres_uid"},
            "targets": [{
                "refId": "A",
                "rawSql": (
                    'SELECT event_at AS "Thoi gian", device_id AS "Thiet bi", '
                    'command AS "Lenh Relay", source AS "Nguon lenh", '
                    'standard_ref AS "Tieu chuan", latched_state AS "Khoa LATCH", reason AS "Ly do" '
                    'FROM relay_events ORDER BY event_at DESC LIMIT 20;'
                ),
                "format": "table",
            }],
            "fieldConfig": {
                "defaults": {},
                "overrides": [
                    {
                        "matcher": {"id": "byName", "options": "Lenh Relay"},
                        "properties": [
                            {"id": "custom.cellOptions", "value": {"type": "color-background"}},
                            {
                                "id": "mappings",
                                "value": [
                                    {
                                        "type": "value",
                                        "options": {
                                            "TRIP_OFF": {"color": "red", "text": "TRIP_OFF (NGAT KHAN CAP)"},
                                            "SHED_LOAD": {"color": "orange", "text": "SHED_LOAD (CAT TAI PHU)"},
                                            "MANUAL_RESET": {"color": "green", "text": "MANUAL_RESET (DA MO KHOA)"},
                                            "RESTORE_SHED": {"color": "green", "text": "RESTORE_SHED"},
                                        },
                                    }
                                ],
                            },
                        ],
                    }
                ],
            },
        },
        # =====================================================================
        # HANG 7 (y=43): THONG KE BENCHMARK AI LOCAL (RAM / CPU / TOC DO / DO CHINH XAC) TUNG LAN CHAY
        # Du lieu do bang: python scripts/benchmark_ai.py --label "ghi chu"
        # =====================================================================
        {
            "id": 9,
            "title": "9. RAM container AI qua tung lan benchmark (MB)",
            "type": "barchart",
            "gridPos": {"h": 8, "w": 10, "x": 0, "y": 43},
            "datasource": {"type": "grafana-postgresql-datasource", "uid": "edge_postgres_uid"},
            "targets": [{
                "refId": "A",
                "rawSql": (
                    'SELECT run_id::text AS "Lan chay", ram_idle_avg_mb AS "RAM nen (TB)", '
                    'ram_burst_max_mb AS "RAM tai nang (toi da)" '
                    'FROM (SELECT * FROM ai_benchmark_runs ORDER BY run_id DESC LIMIT 12) t ORDER BY run_id;'
                ),
                "format": "table",
            }],
            "options": {"xField": "Lan chay", "legend": {"displayMode": "list", "placement": "bottom"}, "showValue": "auto"},
            "fieldConfig": {"defaults": {"unit": "none", "decimals": 1, "noValue": "Chua co du lieu - chay scripts/benchmark_ai.py"}, "overrides": []},
        },
        {
            "id": 10,
            "title": "10. Lich su benchmark AI Local: RAM, CPU, toc do xu ly, do chinh xac (PostgreSQL)",
            "type": "table",
            "gridPos": {"h": 8, "w": 14, "x": 10, "y": 43},
            "datasource": {"type": "grafana-postgresql-datasource", "uid": "edge_postgres_uid"},
            "targets": [{
                "refId": "A",
                "rawSql": (
                    'SELECT run_id AS "Lan", run_at AS "Thoi gian", label AS "Ghi chu", '
                    'ROUND(ram_idle_avg_mb::numeric,1) AS "RAM nen(MB)", ROUND(ram_burst_max_mb::numeric,1) AS "RAM max(MB)", '
                    'ROUND(cpu_burst_avg_pct::numeric,1) AS "CPU%", ROUND(latency_mean_ms::numeric,3) AS "ms/mau", '
                    'ROUND(throughput_per_s::numeric,0) AS "Mau/giay", ROUND(roc_auc::numeric,4) AS "ROC-AUC", '
                    'ROUND(recall_pct::numeric,1) AS "Recall%", ROUND(fpr_pct::numeric,2) AS "Bao gia%" '
                    'FROM ai_benchmark_runs ORDER BY run_id DESC LIMIT 10;'
                ),
                "format": "table",
            }],
            "fieldConfig": {"defaults": {"noValue": "Chua co du lieu - chay scripts/benchmark_ai.py"}, "overrides": []},
        },
    ]

    return {
        "dashboard": {
            "uid": "industrial-energy-ai",
            "title": "Giam sat An toan Dien (IEC), AI Anomaly & Toi uu Nang luong (ISO 50001 / EVN)",
            "refresh": "5s",
            "time": {"from": "now-10m", "to": "now"},
            "panels": panels,
        },
        "overwrite": True,
    }


def main():
    print("Dang doi Grafana khoi dong san sang tai http://localhost:3000 ...")
    if not wait_for_grafana():
        print("[LOI] Grafana chua san sang sau 45s. Vui long kiem tra 'docker logs edge_grafana'.")
        return

    # 1. Provision InfluxDB Datasource
    influx_payload = {
        "uid": "edge_influxdb_uid",
        "name": "InfluxDB_Edge",
        "type": "influxdb",
        "access": "proxy",
        "url": "http://influxdb:8086",
        "jsonData": {
            "version": "Flux",
            "organization": INFLUX_ORG,
            "defaultBucket": INFLUX_BUCKET,
            "httpMode": "POST",
            "tlsSkipVerify": True,
        },
        "secureJsonData": {"token": INFLUX_TOKEN},
    }
    api_call("/api/datasources/uid/edge_influxdb_uid", "DELETE")
    r1 = api_call("/api/datasources", "POST", influx_payload)
    print(f"[OK] InfluxDB Datasource: {r1.get('message', r1)}")

    # 2. Provision PostgreSQL Datasource
    pg_payload = {
        "uid": "edge_postgres_uid",
        "name": "Postgres_Edge",
        "type": "grafana-postgresql-datasource",
        "access": "proxy",
        "url": "postgres:5432",
        "database": PG_DB,
        "user": PG_USER,
        "jsonData": {
            "database": PG_DB,
            "sslmode": "disable",
            "postgresVersion": 1500,
            "timescaledb": False,
        },
        "secureJsonData": {"password": PG_PASS},
    }
    api_call("/api/datasources/uid/edge_postgres_uid", "DELETE")
    r2 = api_call("/api/datasources", "POST", pg_payload)
    print(f"[OK] PostgreSQL Datasource: {r2.get('message', r2)}")

    # 3. Provision Upgraded Visual Dashboard (6 Status Cards + 6 Threshold Charts + 2 Color Tables)
    r3 = api_call("/api/dashboards/db", "POST", build_dashboard_payload())
    print(f"[OK] Grafana Visual Dashboard (14 Panels): {r3.get('status', r3)}")


if __name__ == "__main__":
    main()

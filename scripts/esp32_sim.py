"""
ESP32 + PZEM-004T MO PHONG (DEV_003) - thay the phan cung that khi chua co mach.
- Gia lap dung hanh vi cua hardware/esp32_iot_relay/esp32_relay_pzem.ino:
    * Publish telemetry 1 pha moi 1 giay len factory/zone1/DEV_003/telemetry (MQTT TLS 8883, user iot_relay).
    * Nhan relay/cmd (TRIP_OFF, SHED_LOAD, RESTORE_SHED, MANUAL_RESET), tra relay/state, dong/cat "contactor" ao.
    * LWT bao OFFLINE khi tat script.
- Phim (go roi Enter) de tiem loi cho tai 1 pha:
    o = qua tai 15 s   l = ro dien 6 s   s = sut ap 10 s   p = cos phi thap 15 s   r = reset (MANUAL_RESET)   q = thoat
- DAY LA DU LIEU MO PHONG, khong phai do that. Bao cao phai ghi ro.

Chay:  python scripts\\esp32_sim.py     (can he thong run_all.bat dang chay)
"""

import os
import ssl
import json
import math
import random
import threading
import time
import logging
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

logging.basicConfig(level=logging.INFO, format="%(asctime)s - [ESP32 SIM DEV_003] - %(message)s")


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
BROKER = os.getenv("MQTT_BROKER_LOCALHOST", "localhost")
PORT = int(os.getenv("MQTT_PORT", "8883"))
USER = os.getenv("MQTT_USER_RELAY", "iot_relay")
PASS = os.getenv("MQTT_PASS_RELAY", "RelayEdge@2026!")
DEV = "DEV_003"
T_TELEM = f"factory/zone1/{DEV}/telemetry"
T_CMD = f"factory/zone1/{DEV}/relay/cmd"
T_STATE = f"factory/zone1/{DEV}/relay/state"

IE = 10.0  # dong dinh muc (A), khop database/init.sql
state = {"closed": True, "latched": False, "shed": False}
fault = {"name": None, "until": 0.0}
energy = [12.0]


def publish_state(client, event):
    msg = {"device_id": DEV, "contactor": "CLOSED" if state["closed"] else "OPEN",
           "latched_trip": state["latched"], "load_shed": state["shed"], "last_event": event,
           "timestamp": datetime.now(timezone.utc).isoformat()}
    client.publish(T_STATE, json.dumps(msg), qos=1, retain=True)


def on_message(client, userdata, msg):
    try:
        p = json.loads(msg.payload.decode())
        if p.get("device_id") != DEV:
            return
        cmd = p.get("command")
        if cmd == "TRIP_OFF":
            state.update(closed=False, latched=True)
            publish_state(client, "ESP32_HW_TRIP_LATCHED")
            logging.critical("TRIP_OFF -> relay MO, LATCHED. Chi MANUAL_RESET moi dong lai. Ly do: %s", p.get("reason", ""))
        elif cmd == "SHED_LOAD" and not state["latched"]:
            state.update(closed=False, shed=True)
            publish_state(client, "ESP32_LOAD_SHED")
            logging.warning("SHED_LOAD -> tam cat tai. Ly do: %s", p.get("reason", ""))
        elif cmd == "RESTORE_SHED":
            if state["latched"]:
                logging.warning("Tu choi RESTORE_SHED vi dang LATCHED")
            else:
                state.update(closed=True, shed=False)
                publish_state(client, "ESP32_RESTORE_SHED")
        elif cmd == "MANUAL_RESET":
            state.update(closed=True, latched=False, shed=False)
            fault["name"] = None
            publish_state(client, "ESP32_MANUAL_RESET_REMOTE")
            logging.info("MANUAL_RESET -> dong relay lai")
    except Exception as e:
        logging.error("Loi lenh: %s", e)


def measure():
    """Tra ve (V, I, leakage_mA, pf) theo kich ban dang tiem."""
    t = time.time()
    v = 220 + 1.5 * math.sin(t / 7) + random.gauss(0, 0.4)
    i = 4.5 + 0.4 * math.sin(t / 5) + random.gauss(0, 0.05)
    pf, leak = 0.92 + random.gauss(0, 0.005), random.uniform(0.2, 1.2)
    f = fault["name"] if time.time() < fault["until"] else None
    if f == "overload":
        i = IE * 1.6 + random.gauss(0, 0.2)
    elif f == "leakage":
        leak = 45 + random.gauss(0, 2)  # > 30 mA (nguong DEV_003)
    elif f == "sag":
        v = 170 + random.gauss(0, 1)
    elif f == "lowpf":
        pf = 0.62 + random.gauss(0, 0.01)
    if not state["closed"]:
        i, leak = 0.0, 0.0
    return v, i, leak, pf


def telemetry_loop(client):
    while True:
        v, i, leak, pf = measure()
        p = v * i * pf
        s = v * i
        q = math.sqrt(max(s * s - p * p, 0))
        energy[0] += p / 3600.0 / 1000.0
        doc = {"device_id": DEV, "zone": "Xuong_Demo_IoT", "simulated": True, "protocol": "ESP32_PZEM004T_TLS", "phase_mode": "1P2W",
               "timestamp": datetime.now(timezone.utc).isoformat(),
               "va": round(v, 2), "voltage": round(v, 2), "vuf_pct": 0.0,
               "ia": round(i, 3), "current": round(i, 3), "current_max": round(i, 3),
               "power_w": round(p, 1), "reactive_var": round(q, 1), "apparent_va": round(s, 1),
               "power_factor": round(pf, 3), "frequency_hz": round(50 + random.gauss(0, 0.02), 2),
               "thd_v_pct": 2.1, "leakage_ma": round(leak, 2), "energy_kwh": round(energy[0], 4)}
        client.publish(T_TELEM, json.dumps(doc), qos=0)
        time.sleep(1)


def keyboard_loop(client):
    menu = {"o": ("overload", 15), "l": ("leakage", 6), "s": ("sag", 10), "p": ("lowpf", 15)}
    while True:
        try:
            k = input().strip().lower()
        except EOFError:
            return
        if k in menu:
            fault["name"], d = menu[k]
            fault["until"] = time.time() + d
            logging.warning("TIEM LOI: %s (%d s)", fault["name"], d)
        elif k == "r":
            on_message(client, None, type("M", (), {"payload": json.dumps({"device_id": DEV, "command": "MANUAL_RESET"}).encode()})())
        elif k == "q":
            os._exit(0)


def main():
    if not PASS:
        raise SystemExit("Thieu MQTT_PASS_RELAY trong .env (chay tu thu muc co file .env)")
    client = mqtt.Client(client_id="ESP32_Relay_DEV003_SIM")
    client.username_pw_set(USER, PASS)
    client.tls_set(ca_certs="./certs/ca.crt", cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLSv1_2)
    client.will_set(T_STATE, json.dumps({"device_id": DEV, "status": "RELAY_OFFLINE"}), qos=1, retain=True)
    client.on_message = on_message

    def on_connect(c, userdata, flags, rc):
        if rc == 0:
            c.subscribe(T_CMD, qos=1)
            publish_state(c, "ESP32_BOOT_READY")
            logging.info("ESP32 mo phong da ket noi MQTT TLS. Phim: o=qua tai l=ro dien s=sut ap p=cos phi thap r=reset q=thoat")
        else:
            logging.error("MQTT tu choi (rc=%s)", rc)

    client.on_connect = on_connect
    while True:
        try:
            client.connect(BROKER, PORT, 60)
            break
        except Exception as e:
            logging.warning("Doi MQTT Broker... (%s)", e)
            time.sleep(3)
    client.loop_start()
    threading.Thread(target=telemetry_loop, args=(client,), daemon=True).start()
    keyboard_loop(client)


if __name__ == "__main__":
    main()

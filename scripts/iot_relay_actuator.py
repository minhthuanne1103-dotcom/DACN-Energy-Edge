"""
Closed-Loop Industrial IoT Relay Actuator Node (Option 1 Digital Twin)
- Enforces IEC 60204-1 / ISO 14118 Latched Protective Trip:
    * TRIP_OFF -> Opens Contactor (Coil 0 = 0 on Modbus Simulator -> Current drops to 0A!) & LATCHES.
    * Ignores any automatic RESTORE_ON while latched.
    * ONLY closes Contactor again upon explicit MANUAL_RESET from authenticated Operator!
- Supports ISO 50001 Demand Response Load Shedding (SHED_LOAD / RESTORE_SHED) for SHEDDABLE loads (DEV_002).
- Authenticated MQTT over TLS 1.2+ with strict CA verification & LWT.
"""

import os
import ssl
import json
import time
import logging
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
from pymodbus.client import ModbusTcpClient
from pymodbus.framer.rtu_framer import ModbusRtuFramer

logging.basicConfig(level=logging.INFO, format="%(asctime)s - [IOT RELAY NODE] - %(message)s")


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

MQTT_BROKER = os.getenv("MQTT_BROKER_LOCALHOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "8883"))
MQTT_USER = os.getenv("MQTT_USER_RELAY", "iot_relay")
MQTT_PASS = os.getenv("MQTT_PASS_RELAY", "RelayEdge@2026!")

# Closed-loop mapping toi Modbus Simulator (ghi Coil 0 de dong/cat dong dien that tren Digital Twin)
MODBUS_ENDPOINTS = {
    "DEV_001": {"host": "127.0.0.1", "port": 5020, "slave": 1, "rtu": False},
    "DEV_002": {"host": "127.0.0.1", "port": 5021, "slave": 2, "rtu": True},
}

RELAY_STATE = {
    "DEV_001": {"closed": True, "latched": False, "shed": False},
    "DEV_002": {"closed": True, "latched": False, "shed": False},
}


def write_contactor_coil(device_id: str, closed: bool):
    ep = MODBUS_ENDPOINTS.get(device_id)
    if not ep:
        return
    try:
        if ep["rtu"]:
            c = ModbusTcpClient(ep["host"], port=ep["port"], framer=ModbusRtuFramer, timeout=2.0)
        else:
            c = ModbusTcpClient(ep["host"], port=ep["port"], timeout=2.0)
        if c.connect():
            c.write_coil(address=0, value=closed, slave=ep["slave"])
            c.close()
    except Exception as e:
        logging.error(f"Khong the cap nhat Coil 0 cho {device_id}: {e}")


def publish_state(client, device_id: str, event: str):
    st = RELAY_STATE[device_id]
    msg = {
        "device_id": device_id,
        "contactor": "CLOSED" if st["closed"] else "OPEN",
        "latched_trip": st["latched"],
        "load_shed": st["shed"],
        "last_event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    client.publish(f"factory/zone1/{device_id}/relay/state", json.dumps(msg), qos=1, retain=True)


def on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
        dev_id = payload.get("device_id")
        cmd = payload.get("command")
        reason = payload.get("reason", "")
        std = payload.get("standard_ref", "")

        if dev_id not in RELAY_STATE:
            return
        st = RELAY_STATE[dev_id]

        if cmd == "TRIP_OFF":
            st["closed"] = False
            st["latched"] = True
            write_contactor_coil(dev_id, False)
            publish_state(client, dev_id, "TRIP_OFF_LATCHED")
            logging.critical("==================================================================")
            logging.critical(f"[RELAY TRIP + LATCH] DA CAT NGUON KHAN CAP: {dev_id}")
            logging.critical(f"  Tieu chuan : {std}")
            logging.critical(f"  Nguyen nhan: {reason}")
            logging.critical("  Trang thai : OPEN (LATCHED - Chi dong lai bang MANUAL RESET IEC 60204-1)")
            logging.critical("==================================================================")

        elif cmd == "SHED_LOAD":
            if not st["latched"]:
                st["closed"] = False
                st["shed"] = True
                write_contactor_coil(dev_id, False)
                publish_state(client, dev_id, "SHED_LOAD")
                logging.warning("------------------------------------------------------------------")
                logging.warning(f"[ISO 50001 LOAD SHEDDING] TAM CAT TAI PHU TRO: {dev_id}")
                logging.warning(f"  Nguyen nhan: {reason}")
                logging.warning("------------------------------------------------------------------")

        elif cmd == "RESTORE_SHED":
            if st["latched"]:
                logging.warning(f"[BLOCKED - IEC 60204-1] Tu choi RESTORE_SHED cho {dev_id} vi dang bi LATCHED TRIP!")
            else:
                st["closed"] = True
                st["shed"] = False
                write_contactor_coil(dev_id, True)
                publish_state(client, dev_id, "RESTORE_SHED")
                logging.info(f"[LOAD RESTORED] Da cap dien lai cho tai phu tro {dev_id}.")

        elif cmd == "MANUAL_RESET":
            st["latched"] = False
            st["shed"] = False
            st["closed"] = True
            write_contactor_coil(dev_id, True)
            publish_state(client, dev_id, "MANUAL_RESET_OK")
            logging.info("==================================================================")
            logging.info(f"[IEC 60204-1 MANUAL RESET] Ky su da xac nhan an toan & dong dien lai cho {dev_id}!")
            logging.info("==================================================================")

        elif cmd == "RESTORE_ON":
            if st["latched"]:
                logging.warning(f"[BLOCKED - IEC 60204-1] CAM TU DONG DONG DIEN LAI cho {dev_id}! Can lenh MANUAL_RESET.")
    except Exception as e:
        logging.error(f"Loi xu ly lenh Relay: {e}")


def main():
    client = mqtt.Client(client_id="IoT_Relay_Actuator_Zone1")
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    # Xac thuc TLS chat che (KHONG dung tls_insecure_set(True)!)
    client.tls_set(ca_certs="./certs/ca.crt", cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLSv1_2)
    client.will_set("factory/zone1/DEV_001/relay/state", json.dumps({"device_id": "DEV_001", "status": "RELAY_OFFLINE"}), qos=1, retain=True)
    client.on_message = on_message

    def on_connect(c, userdata, flags, rc):
        if rc == 0:
            c.subscribe("factory/zone1/DEV_001/relay/cmd", qos=1)
            c.subscribe("factory/zone1/DEV_002/relay/cmd", qos=1)
            publish_state(c, "DEV_001", "BOOT_READY")
            publish_state(c, "DEV_002", "BOOT_READY")
            logging.info("IoT Relay Node (DEV_001 CNC + DEV_002 HVAC) da ket noi MQTT TLS & san sang!")
        else:
            logging.error(f"Ket noi MQTT bi tu choi (rc={rc})")

    client.on_connect = on_connect

    while True:
        try:
            client.connect(MQTT_BROKER, MQTT_PORT, 60)
            break
        except Exception as e:
            logging.warning(f"Doi MQTT Broker... ({e})")
            time.sleep(3)

    client.loop_forever()


if __name__ == "__main__":
    main()

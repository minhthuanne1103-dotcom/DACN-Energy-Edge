"""
Docker Edge Industrial Modbus-to-MQTT Gateway
- Supports BOTH Option 1 (Modbus TCP + Modbus RTU-over-TCP Digital Twin)
  AND Option 2 (Real Hardware: PZEM-004T RTU, Eastron SDM630 RTU, Siemens PAC3200 TCP)
- Decodes IEEE 754 Float32 Big-Endian 3-phase registers
- Secure MQTT over TLS 1.2+ with strict CA + Hostname verification & Auth (IEC 62443)
- Local SQLite Store-and-Forward buffer for zero data loss during broker/network outage
"""

import os
import ssl
import time
import json
import math
import struct
import sqlite3
import logging
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
from pymodbus.client import ModbusTcpClient, ModbusSerialClient
from pymodbus.framer.rtu_framer import ModbusRtuFramer

logging.basicConfig(level=logging.INFO, format="%(asctime)s - [EDGE GATEWAY] - %(message)s")

# --- Config ---
MQTT_BROKER = os.getenv("MQTT_BROKER", "mosquitto")
MQTT_PORT = int(os.getenv("MQTT_PORT", "8883"))
MQTT_USER = os.getenv("MQTT_USER", "edge_gateway")
MQTT_PASS = os.getenv("MQTT_PASS", "GwEdge@2026!")
CA_CERT = os.getenv("CA_CERT", "/app/certs/ca.crt")

MODBUS_TCP_HOST = os.getenv("MODBUS_TCP_HOST", "host.docker.internal")
MODBUS_TCP_PORT = int(os.getenv("MODBUS_TCP_PORT", "5020"))
MODBUS_RTU_TCP_HOST = os.getenv("MODBUS_RTU_TCP_HOST", "host.docker.internal")
MODBUS_RTU_TCP_PORT = int(os.getenv("MODBUS_RTU_TCP_PORT", "5021"))
POLL_INTERVAL = float(os.getenv("MODBUS_POLL_INTERVAL_SEC", "1.0"))

# Option 2: Real Hardware Meter config
REAL_METER_ENABLED = os.getenv("REAL_METER_ENABLED", "false").lower() == "true"
REAL_METER_DRIVER = os.getenv("REAL_METER_DRIVER", "PZEM004T_RTU").upper()
REAL_METER_DEVICE_ID = os.getenv("REAL_METER_DEVICE_ID", "DEV_003")
REAL_METER_ZONE = os.getenv("REAL_METER_ZONE", "Xuong_Demo_IoT")
REAL_METER_SERIAL_PORT = os.getenv("REAL_METER_SERIAL_PORT", "COM3")
REAL_METER_BAUDRATE = int(os.getenv("REAL_METER_BAUDRATE", "9600"))
REAL_METER_SLAVE_ID = int(os.getenv("REAL_METER_SLAVE_ID", "1"))
REAL_METER_TCP_HOST = os.getenv("REAL_METER_TCP_HOST", "192.168.1.50")
REAL_METER_TCP_PORT = int(os.getenv("REAL_METER_TCP_PORT", "502"))

SIM_ENABLED = os.getenv("SIM_ENABLED", "true").lower() == "true"
BUFFER_DB_PATH = os.getenv("BUFFER_DB_PATH", "/app/data/edge_buffer.db")


def regs_to_float(hi: int, lo: int) -> float:
    return struct.unpack(">f", struct.pack(">HH", hi & 0xFFFF, lo & 0xFFFF))[0]


class StoreAndForwardBuffer:
    """Bo dem cuc bo SQLite chong mat du lieu khi Edge mat ket noi MQTT Broker."""

    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS queue (id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT, payload TEXT)"
        )
        self.conn.commit()

    def push(self, topic: str, payload: str):
        self.conn.execute("INSERT INTO queue (topic, payload) VALUES (?, ?)", (topic, payload))
        self.conn.commit()

    def flush(self, mqtt_client: mqtt.Client, max_batch: int = 50):
        rows = self.conn.execute("SELECT id, topic, payload FROM queue ORDER BY id ASC LIMIT ?", (max_batch,)).fetchall()
        if not rows:
            return 0
        sent_ids = []
        for row_id, topic, payload in rows:
            info = mqtt_client.publish(topic, payload, qos=1)
            if info.rc == mqtt.MQTT_ERR_SUCCESS:
                sent_ids.append((row_id,))
            else:
                break
        if sent_ids:
            self.conn.executemany("DELETE FROM queue WHERE id = ?", sent_ids)
            self.conn.commit()
            logging.info(f"[STORE-AND-FORWARD] Da day bu {len(sent_ids)} ban tin tu bo dem SQLite len MQTT.")
        return len(sent_ids)

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM queue").fetchone()[0]


class Pac3200ThreePhaseReader:
    """Doc 18 thong so 3 pha chuan Float32 Big-Endian (tuong thich Siemens PAC3200 & Digital Twin)."""

    def __init__(self, client, slave_id: int, device_id: str, zone: str, protocol_name: str):
        self.client = client
        self.slave_id = slave_id
        self.device_id = device_id
        self.zone = zone
        self.protocol_name = protocol_name

    def read(self):
        if not self.client.connected:
            self.client.connect()
        res = self.client.read_holding_registers(address=0, count=36, slave=self.slave_id)
        if res is None or res.isError():
            raise RuntimeError(f"Loi doc Modbus ({self.protocol_name}) tu {self.device_id}: {res}")
        r = res.registers
        vals = [regs_to_float(r[idx], r[idx + 1]) for idx in range(0, 36, 2)]
        va, vb, vc, vab, vbc, vca, ia, ib, ic, p_w, q_var, s_va, pf, freq, thd_v, i_leak_ma, e_kwh, e_kvarh = vals

        v_avg = (va + vb + vc) / 3.0
        i_avg = (ia + ib + ic) / 3.0
        vuf_pct = (max(abs(va - v_avg), abs(vb - v_avg), abs(vc - v_avg)) / v_avg * 100.0) if v_avg > 1.0 else 0.0

        return {
            "device_id": self.device_id,
            "zone": self.zone,
            "protocol": self.protocol_name,
            "phase_mode": "3P4W",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "va": round(va, 2), "vb": round(vb, 2), "vc": round(vc, 2),
            "vab": round(vab, 2), "vbc": round(vbc, 2), "vca": round(vca, 2),
            "voltage": round(v_avg, 2),
            "vuf_pct": round(vuf_pct, 2),
            "ia": round(ia, 2), "ib": round(ib, 2), "ic": round(ic, 2),
            "current": round(i_avg, 2),
            "current_max": round(max(ia, ib, ic), 2),
            "power_w": round(p_w, 1),
            "reactive_var": round(q_var, 1),
            "apparent_va": round(s_va, 1),
            "power_factor": round(pf, 3),
            "frequency_hz": round(freq, 2),
            "thd_v_pct": round(thd_v, 2),
            "leakage_ma": round(i_leak_ma, 1),
            "energy_kwh": round(e_kwh, 4),
            "reactive_kvarh": round(e_kvarh, 4),
        }


class Pzem004tRtuReader:
    """Driver phan cung that (Phuong an 2): Peacefair PZEM-004T v3.0 (Modbus RTU, FC 04, 0x0000..0x0009)."""

    def __init__(self, serial_port: str, baudrate: int, slave_id: int, device_id: str, zone: str):
        self.client = ModbusSerialClient(port=serial_port, baudrate=baudrate, bytesize=8, parity="N", stopbits=1, timeout=1.0)
        self.slave_id = slave_id
        self.device_id = device_id
        self.zone = zone

    def read(self):
        if not self.client.connected:
            self.client.connect()
        res = self.client.read_input_registers(address=0x0000, count=10, slave=self.slave_id)
        if res is None or res.isError():
            raise RuntimeError(f"Loi doc PZEM-004T RTU ({self.device_id}): {res}")
        r = res.registers
        v = r[0] * 0.1
        i = ((r[2] << 16) | r[1]) * 0.001
        p_w = ((r[4] << 16) | r[3]) * 0.1
        e_kwh = ((r[6] << 16) | r[5]) * 0.001
        freq = r[7] * 0.1
        pf = r[8] * 0.01
        s_va = v * i
        q_var = math.sqrt(max(0.0, s_va * s_va - p_w * p_w))

        return {
            "device_id": self.device_id,
            "zone": self.zone,
            "protocol": "MODBUS_RTU_PZEM004T",
            "phase_mode": "1P2W",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "va": round(v, 2), "vb": 0.0, "vc": 0.0,
            "vab": round(v, 2), "vbc": 0.0, "vca": 0.0,
            "voltage": round(v, 2),
            "vuf_pct": 0.0,
            "ia": round(i, 3), "ib": 0.0, "ic": 0.0,
            "current": round(i, 3),
            "current_max": round(i, 3),
            "power_w": round(p_w, 1),
            "reactive_var": round(q_var, 1),
            "apparent_va": round(s_va, 1),
            "power_factor": round(pf, 3),
            "frequency_hz": round(freq, 2),
            "thd_v_pct": 2.0,
            "leakage_ma": 0.0,
            "energy_kwh": round(e_kwh, 4),
            "reactive_kvarh": 0.0,
        }


class Sdm630RtuReader:
    """Driver phan cung that (Phuong an 2/3): Eastron SDM630-Modbus 3-Phase (RS-485 RTU, FC 04 Float32)."""

    def __init__(self, serial_port: str, baudrate: int, slave_id: int, device_id: str, zone: str):
        self.client = ModbusSerialClient(port=serial_port, baudrate=baudrate, bytesize=8, parity="N", stopbits=1, timeout=1.0)
        self.slave_id = slave_id
        self.device_id = device_id
        self.zone = zone

    def _read_f32(self, addr: int) -> float:
        res = self.client.read_input_registers(address=addr, count=2, slave=self.slave_id)
        if res is None or res.isError():
            raise RuntimeError(f"Loi doc SDM630 addr={addr}")
        return regs_to_float(res.registers[0], res.registers[1])

    def read(self):
        if not self.client.connected:
            self.client.connect()
        va, vb, vc = self._read_f32(0x0000), self._read_f32(0x0002), self._read_f32(0x0004)
        ia, ib, ic = self._read_f32(0x0006), self._read_f32(0x0008), self._read_f32(0x000A)
        p_w = self._read_f32(0x0034)
        s_va = self._read_f32(0x0038)
        q_var = self._read_f32(0x003C)
        pf = abs(self._read_f32(0x003E))
        freq = self._read_f32(0x0046)
        e_kwh = self._read_f32(0x0156)
        thd_v = self._read_f32(0x00F8)
        v_avg = (va + vb + vc) / 3.0
        i_avg = (ia + ib + ic) / 3.0
        vuf_pct = (max(abs(va - v_avg), abs(vb - v_avg), abs(vc - v_avg)) / v_avg * 100.0) if v_avg > 1.0 else 0.0
        return {
            "device_id": self.device_id,
            "zone": self.zone,
            "protocol": "MODBUS_RTU_SDM630",
            "phase_mode": "3P4W",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "va": round(va, 2), "vb": round(vb, 2), "vc": round(vc, 2),
            "vab": round(v_avg * 1.732, 2), "vbc": round(v_avg * 1.732, 2), "vca": round(v_avg * 1.732, 2),
            "voltage": round(v_avg, 2),
            "vuf_pct": round(vuf_pct, 2),
            "ia": round(ia, 2), "ib": round(ib, 2), "ic": round(ic, 2),
            "current": round(i_avg, 2),
            "current_max": round(max(ia, ib, ic), 2),
            "power_w": round(p_w, 1),
            "reactive_var": round(q_var, 1),
            "apparent_va": round(s_va, 1),
            "power_factor": round(pf, 3),
            "frequency_hz": round(freq, 2),
            "thd_v_pct": round(thd_v, 2),
            "leakage_ma": 0.0,
            "energy_kwh": round(e_kwh, 4),
            "reactive_kvarh": 0.0,
        }


def build_readers():
    readers = []
    if SIM_ENABLED:
        # 1. Modbus TCP (DEV_001 - CNC)
        tcp_client = ModbusTcpClient(MODBUS_TCP_HOST, port=MODBUS_TCP_PORT, timeout=2.0)
        readers.append(Pac3200ThreePhaseReader(tcp_client, 1, "DEV_001", "Xuong_CNC_01", "MODBUS_TCP_PAC3200"))

        # 2. Modbus RTU-over-TCP with CRC-16 Framer (DEV_002 - HVAC)
        rtu_client = ModbusTcpClient(MODBUS_RTU_TCP_HOST, port=MODBUS_RTU_TCP_PORT, framer=ModbusRtuFramer, timeout=2.0)
        readers.append(Pac3200ThreePhaseReader(rtu_client, 2, "DEV_002", "Xuong_CNC_01", "MODBUS_RTU_PAC3200"))

    if REAL_METER_ENABLED:
        if REAL_METER_DRIVER == "PZEM004T_RTU":
            readers.append(Pzem004tRtuReader(REAL_METER_SERIAL_PORT, REAL_METER_BAUDRATE, REAL_METER_SLAVE_ID, REAL_METER_DEVICE_ID, REAL_METER_ZONE))
        elif REAL_METER_DRIVER == "SDM630_RTU":
            readers.append(Sdm630RtuReader(REAL_METER_SERIAL_PORT, REAL_METER_BAUDRATE, REAL_METER_SLAVE_ID, REAL_METER_DEVICE_ID, REAL_METER_ZONE))
        elif REAL_METER_DRIVER == "PAC3200_TCP":
            real_tcp = ModbusTcpClient(REAL_METER_TCP_HOST, port=REAL_METER_TCP_PORT, timeout=2.0)
            readers.append(Pac3200ThreePhaseReader(real_tcp, REAL_METER_SLAVE_ID, REAL_METER_DEVICE_ID, REAL_METER_ZONE, "MODBUS_TCP_PAC3200_REAL"))
        logging.info(f"[OPTION 2] Da kich hoat driver phan cung that: {REAL_METER_DRIVER} ({REAL_METER_DEVICE_ID})")

    return readers


def main():
    buffer = StoreAndForwardBuffer(BUFFER_DB_PATH)
    mqtt_connected = {"state": False}

    client = mqtt.Client(client_id="Docker_Edge_Modbus_Gateway")
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    # Xac thuc TLS chat che (KHONG dung tls_insecure_set(True)!)
    client.tls_set(ca_certs=CA_CERT, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLSv1_2)
    client.will_set("factory/gateway/status", json.dumps({"status": "OFFLINE"}), qos=1, retain=True)

    def on_connect(c, userdata, flags, rc):
        if rc == 0:
            mqtt_connected["state"] = True
            c.publish("factory/gateway/status", json.dumps({"status": "ONLINE"}), qos=1, retain=True)
            logging.info(f"Da ket noi MQTT TLS ({MQTT_BROKER}:{MQTT_PORT}) voi xac thuc CA + User='{MQTT_USER}'!")
        else:
            logging.error(f"Ket noi MQTT bi tu choi (rc={rc}). Kiem tra mat khau/ACL.")

    def on_disconnect(c, userdata, rc):
        mqtt_connected["state"] = False
        logging.warning(f"Mat ket noi MQTT (rc={rc}). Du lieu se duoc dem vao SQLite Store-and-Forward.")

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect

    while True:
        try:
            client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
            client.loop_start()
            break
        except Exception as e:
            logging.warning(f"Doi MQTT Broker ({MQTT_BROKER}:{MQTT_PORT})... ({e})")
            time.sleep(3)

    readers = build_readers()
    logging.info(f"Edge Gateway dang poll {len(readers)} thiet bi Modbus moi {POLL_INTERVAL}s...")

    while True:
        if mqtt_connected["state"] and buffer.count() > 0:
            buffer.flush(client)

        for reader in readers:
            try:
                payload = reader.read()
                topic = f"factory/zone1/{payload['device_id']}/telemetry"
                raw = json.dumps(payload)

                if mqtt_connected["state"]:
                    info = client.publish(topic, raw, qos=1)
                    if info.rc != mqtt.MQTT_ERR_SUCCESS:
                        buffer.push(topic, raw)
                    else:
                        logging.info(
                            f"[{payload['protocol']}] {payload['device_id']} -> "
                            f"V={payload['voltage']}V (VUF={payload['vuf_pct']}%) | "
                            f"I={payload['current']}A | P={payload['power_w']}W | PF={payload['power_factor']}"
                        )
                else:
                    buffer.push(topic, raw)
                    logging.warning(f"[BUFFERED] Luu tam ban tin {payload['device_id']} (tong dem: {buffer.count()})")
            except Exception as e:
                logging.error(f"Loi poll {reader.device_id}: {e}")
                try:
                    reader.client.close()
                except Exception:
                    pass

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()

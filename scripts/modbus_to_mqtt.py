"""
Wrapper chay Edge Gateway tren may Host Windows (dung cho Phuong an 2 khi cam cong COM3/RS-485
truc tiep vao Windows de doc PZEM-004T / SDM630, trong khi Phuong an 1 da chay trong Docker Edge).
"""

import os
import sys


def load_env(path=".env"):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


if __name__ == "__main__":
    load_env()
    os.environ["MQTT_BROKER"] = os.getenv("MQTT_BROKER_LOCALHOST", "localhost")
    os.environ["CA_CERT"] = "./certs/ca.crt"
    os.environ["BUFFER_DB_PATH"] = "./edge-gateway/data/host_edge_buffer.db"
    os.environ["MQTT_USER"] = os.getenv("MQTT_USER_GATEWAY", "edge_gateway")
    os.environ["MQTT_PASS"] = os.getenv("MQTT_PASS_GATEWAY", "GwEdge@2026!")
    os.environ["MODBUS_TCP_HOST"] = "127.0.0.1"
    os.environ["MODBUS_RTU_TCP_HOST"] = "127.0.0.1"
    # Khi chay tren Host cho Phuong an 2 (COM port), tat SIM neu Docker Gateway da poll SIM
    if os.getenv("REAL_METER_ENABLED", "false").lower() == "true":
        os.environ["SIM_ENABLED"] = "false"

    sys.path.insert(0, os.path.abspath("./edge-gateway"))
    import gateway
    gateway.main()

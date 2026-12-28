"""
Operator Control & Standards-Backed Thesis Demo Console
- Writes clean scenario codes to Modbus Simulator Holding Registers 100-101 (ZERO race conditions!)
- Sends authenticated IEC 60204-1 MANUAL_RESET & ISO 50001 RESTORE_SHED commands over verified MQTT TLS
"""

import os
import ssl
import json
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
from pymodbus.client import ModbusTcpClient
from pymodbus.framer.rtu_framer import ModbusRtuFramer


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
MQTT_USER = os.getenv("MQTT_USER_OPERATOR", "operator_cli")
MQTT_PASS = os.getenv("MQTT_PASS_OPERATOR", "OperEdge@2026!")


def set_scenario(device_id: str, scenario_code: int, duration_sec: int):
    if device_id == "DEV_001":
        c = ModbusTcpClient("127.0.0.1", port=5020, timeout=2.0)
        slave = 1
    else:
        c = ModbusTcpClient("127.0.0.1", port=5021, framer=ModbusRtuFramer, timeout=2.0)
        slave = 2

    if not c.connect():
        print(f"[LOI] Khong ket noi duoc toi Modbus Simulator cua {device_id}!")
        return
    c.write_registers(address=100, values=[scenario_code, duration_sec], slave=slave)
    c.close()
    print(f"[OK] Da kich hoat Kich ban #{scenario_code} tren {device_id} trong {duration_sec} giay.")


def send_operator_mqtt(device_id: str, command: str, reason: str):
    client = mqtt.Client(client_id="Operator_Control_Console")
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs="./certs/ca.crt", cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLSv1_2)
    client.connect(MQTT_BROKER, MQTT_PORT, 30)
    client.loop_start()
    payload = {
        "device_id": device_id,
        "command": command,
        "source": "OPERATOR_CLI",
        "reason": reason,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    info = client.publish(f"factory/zone1/{device_id}/relay/cmd", json.dumps(payload), qos=1)
    info.wait_for_publish(timeout=5)
    time.sleep(0.3)
    client.loop_stop()
    client.disconnect()
    print(f"[OK] Da gui lenh '{command}' toi {device_id} qua MQTT TLS (User='{MQTT_USER}').")


def main():
    while True:
        print("\n===========================================================================")
        print("   BANG DIEU KHIEN VAN HANH & DEMO BAO VE DO AN (CHUAN IEC / IEEE / ISO)")
        print("===========================================================================")
        print(" [NHOM 1: AN TOAN DIEN CONG NGHIEP - LOP 1 IEC / IEEE / NEMA]")
        print("  1. Khoi dong CNC co dong Inrush 4.2x (2s)  -> IEC 60947-4-1: KHONG CAT NHAM")
        print("  2. Qua tai nhiet dong co keo dai (15s)     -> IEC 60947-4-1: Tich luy I^2*t -> TRIP + LATCH")
        print("  3. Sut ap luoi sau 168V (10s)              -> IEEE 1159 / IEC 61000-4-30 -> TRIP + LATCH")
        print("  4. Mat pha / Lech ap 3 pha > 5% (8s)       -> NEMA MG1 / TT 39/2015 -> TRIP + LATCH")
        print("  5. Dong ro dat 380mA (6s)                  -> IEC 60364-4-42 -> TRIP TUC THOI chong chay")
        print("---------------------------------------------------------------------------")
        print(" [NHOM 2: AI LOCAL ANOMALY DETECTION - LOP 2 ISOLATION FOREST]")
        print("  6. Loi tinh vi: Ket o bi truc chinh (15s)  -> Dong < Ie, AI bat som (AI_EARLY_WARNING)")
        print("---------------------------------------------------------------------------")
        print(" [NHOM 3: TOI UU NANG LUONG NHA MAY - LOP 3 ISO 50001 & TT 39/2015]")
        print("  7. Hong tu bu / cos(phi)=0.68 (15s)        -> TT 39/2015: CANH BAO + Tinh Qc (kVAr), KHONG cat CNC")
        print("  8. Lang phi chay khong tai keo dai (15s)   -> ISO 50001: Canh bao Idle Waste (VND/gio)")
        print("  9. Tang tai cao diem vuot Peak Demand (20s)-> ISO 50001: Tu dong CAT TAI HVAC (DEV_002), GIU CNC")
        print("---------------------------------------------------------------------------")
        print(" [NHOM 4: VAN HANH AN TOAN - IEC 60204-1 MANUAL RESET]")
        print(" 10. MANUAL RESET & Dong dien lai DEV_001 (May Phay CNC 01)")
        print(" 11. MANUAL RESET / Dong lai tai phu tro DEV_002 (HVAC) & DEV_003 (ESP32)")
        print(" 12. Xoa kich ban su co (dua tat ca ve van hanh binh thuong)")
        print("  0. Thoat")
        print("===========================================================================")

        choice = input("Chon kich ban (0-12): ").strip()

        if choice == "1":
            set_scenario("DEV_001", 1, 2)
        elif choice == "2":
            set_scenario("DEV_001", 2, 15)
        elif choice == "3":
            set_scenario("DEV_001", 3, 10)
        elif choice == "4":
            set_scenario("DEV_001", 4, 8)
        elif choice == "5":
            set_scenario("DEV_001", 5, 6)
        elif choice == "6":
            set_scenario("DEV_001", 7, 15)
        elif choice == "7":
            set_scenario("DEV_001", 6, 15)
        elif choice == "8":
            set_scenario("DEV_001", 8, 15)
        elif choice == "9":
            # Cua so Peak Demand la trung binh 60s (DEMAND_WINDOW_SEC) -> tai dinh phai keo dai >50s moi vuot 19.5kW
            set_scenario("DEV_001", 9, 75)
            set_scenario("DEV_002", 9, 75)
        elif choice == "10":
            set_scenario("DEV_001", 0, 0)
            send_operator_mqtt("DEV_001", "MANUAL_RESET", "Ky su da kiem tra hien truong va xac nhan an toan (IEC 60204-1)")
        elif choice == "11":
            set_scenario("DEV_002", 0, 0)
            send_operator_mqtt("DEV_002", "MANUAL_RESET", "Khoi phuc tai phu tro HVAC sau khi giam dinh cong suat")
            send_operator_mqtt("DEV_003", "MANUAL_RESET", "Manual Reset cho thiet bi ESP32 that (Phuong an 2)")
        elif choice == "12":
            set_scenario("DEV_001", 0, 0)
            set_scenario("DEV_002", 0, 0)
        elif choice == "0":
            break
        else:
            print("Lua chon khong hop le!")


def run_once(choice: str):
    """Chay dung 1 lua chon roi thoat (khong can go phim): python scripts/fault_injector.py --run 6
    Dung cho scripts/tiem.ps1; tranh loi BOM khi truyen so qua duong ong (pipe) cua PowerShell."""
    import builtins
    answers = iter([choice, "0"])
    builtins.input = lambda prompt="": next(answers)
    main()


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 3 and sys.argv[1] == "--run":
        run_once(sys.argv[2])
    else:
        main()

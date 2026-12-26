"""
Industrial 3-Phase Modbus Field Simulator (Option 1 - Digital Twin)
- Emulates Siemens SENTRON PAC3200-compatible IEEE 754 Float32 Register Map (Big-Endian ABCD)
- Runs TWO simultaneous field buses:
    1) Modbus TCP (Port 5020)          -> DEV_001 (Tu dien May Phay CNC 01 - CRITICAL, 3P4W 380V/220V, Ie=18A)
    2) Modbus RTU-over-TCP (Port 5021) -> DEV_002 (Tu dien HVAC / Quat hut - SHEDDABLE, 3P4W 380V/220V, Ie=15A)
- Closed-loop Relay Feedback via Coil 0 (1=CLOSED, 0=OPEN -> currents drop to 0A)
- Race-condition-free Scenario Control via Holding Registers 100 (code) & 101 (duration_sec)
"""

import asyncio
import math
import random
import struct
import logging
from pymodbus.server import StartAsyncTcpServer
from pymodbus.framer.rtu_framer import ModbusRtuFramer
from pymodbus.datastore import ModbusSequentialDataBlock, ModbusSlaveContext, ModbusServerContext

logging.basicConfig(level=logging.INFO, format="%(asctime)s - [MODBUS FIELD SIM] - %(message)s")


def float_to_regs(val: float):
    """Pack float32 Big-Endian (IEEE 754 ABCD) into 2 x uint16 Modbus registers."""
    hi, lo = struct.unpack(">HH", struct.pack(">f", float(val)))
    return [hi, lo]


class ThreePhaseLoadModel:
    """Mo hinh vat ly tai 3 pha 380V/220V (3P4W, 50Hz) cho thiet bi cong nghiep."""

    def __init__(self, device_id: str, slave_id: int, rated_current: float, base_current: float, base_pf: float):
        self.device_id = device_id
        self.slave_id = slave_id
        self.rated_current = rated_current
        self.base_current = base_current
        self.base_pf = base_pf

        self.tick = 0
        self.energy_kwh = 1250.0 if slave_id == 1 else 840.0
        self.reactive_kvarh = 310.0 if slave_id == 1 else 260.0
        self.current_smooth = base_current
        self.prev_relay_closed = True
        self.real_rows = []   # danh sach (V, I, PF) that, nap bang load_real_rows()
        self.real_idx = 0

    def load_real_rows(self, path: str, start_date: str, days: int):
        """Nap du lieu that UCI Household Power Consumption (1 dong/phut) -> phat lai 1 dong/giay.
        - Dien ap: chuan hoa ve 220 V danh dinh (luoi Phap 240 V -> 220 V).
        - Dong dien: quy doi ty le de dinh (cao nhat) = 0.9 * dong dinh muc Ie cua may.
        - PF: tinh that tu P va Q do duoc: PF = P / sqrt(P^2 + Q^2)."""
        from datetime import datetime, timedelta
        d0 = datetime.strptime(start_date, "%Y-%m-%d")
        wanted = set()
        for k in range(days):   # file UCI ghi ngay khong co so 0 dau: 2/3/2009
            d = d0 + timedelta(days=k)
            wanted.add(f"{d.day}/{d.month}/{d.year}")
        rows = []
        with open(path, "r", encoding="utf-8") as f:
            next(f)
            for line in f:
                p = line.split(";")
                if p[0] not in wanted or "?" in line:
                    continue
                rows.append((float(p[4]), float(p[5]), float(p[2]), float(p[3])))
        if not rows:
            raise SystemExit(f"Khong co du lieu that cho ngay {start_date}")
        vs = sorted(r[0] for r in rows)
        is_ = sorted(r[1] for r in rows)
        v_med = vs[len(vs) // 2]
        i_p99 = is_[-1]
        k_i = 0.9 * self.rated_current / i_p99
        self.real_rows = [
            (v * 220.0 / v_med, i * k_i, p / math.sqrt(p * p + q * q) if (p > 0 or q > 0) else 1.0)
            for v, i, p, q in rows
        ]
        logging.info(f"[{self.device_id}] Nap {len(rows)} dong du lieu THAT ({start_date}, {days} ngay), "
                     f"he so ti le dong = {k_i:.2f}")

    def step(self, relay_closed: bool, scenario: int):
        self.tick += 1

        # Dien ap pha danh dinh 220V +-1.5% (TT 39/2015/TT-BCT: +-5%)
        va = 220.5 + random.uniform(-1.5, 1.5)
        vb = 220.2 + random.uniform(-1.5, 1.5)
        vc = 219.8 + random.uniform(-1.5, 1.5)
        freq = 50.0 + random.uniform(-0.05, 0.05)
        thd_v = 2.4 + random.uniform(-0.3, 0.4)
        i_leak_ma = 8.0 + random.uniform(-2.0, 3.0)  # Dong ro nen binh thuong ~8mA

        # Neu Relay da NGAT (OPEN) -> vong lap khep kin: dong dien va cong suat ve 0!
        if not relay_closed:
            if self.prev_relay_closed:
                logging.warning(f"[{self.device_id}] Tiep diem Relay = OPEN -> Dong dien va cong suat da ve 0A / 0W.")
            self.prev_relay_closed = False
            self.current_smooth = 0.0
            ia = ib = ic = 0.0
            p_total = q_total = s_total = 0.0
            pf = 1.0
            i_leak_ma = 0.0
        else:
            self.prev_relay_closed = True
            # Chu ky gia cong binh thuong (dao dong muot theo sin + nhieu nho)
            cycle_wave = math.sin(self.tick / 18.0) * 1.8
            target_i = self.base_current + cycle_wave + random.uniform(-0.35, 0.35)
            self.current_smooth = 0.7 * self.current_smooth + 0.3 * target_i if self.current_smooth > 0 else target_i
            ia = max(0.5, self.current_smooth + random.uniform(-0.25, 0.25))
            ib = max(0.5, self.current_smooth + random.uniform(-0.25, 0.25))
            ic = max(0.5, self.current_smooth + random.uniform(-0.25, 0.25))
            pf = min(0.98, max(0.90, self.base_pf + random.uniform(-0.015, 0.015)))

            # --- Che do DU LIEU THAT (--real): thay nen binh thuong bang so do that moi giay ---
            if self.real_rows:
                v_r, i_r, pf_r = self.real_rows[self.real_idx % len(self.real_rows)]
                self.real_idx += 1
                va, vb, vc = v_r + random.uniform(-0.3, 0.3), v_r + random.uniform(-0.3, 0.3), v_r + random.uniform(-0.3, 0.3)
                self.current_smooth = i_r
                ia = ib = ic = max(0.3, i_r)
                pf = pf_r

            # --- Xu ly cac kich ban su co / toi uu nang luong chuan cong nghiep ---
            if scenario == 1:
                # Kich ban 1: Dong khoi dong Inrush (4.2x Ie trong 2s) - IEC 60947-4-1 KHONG duoc cat nham
                inrush = self.rated_current * random.uniform(3.8, 4.4)
                ia, ib, ic = inrush, inrush * 0.99, inrush * 1.01
                va, vb, vc = va - 6.0, vb - 6.0, vc - 6.0
                pf = 0.65
            elif scenario == 2:
                # Kich ban 2: Qua tai nhiet keo dai (2.4x Ie) - IEC 60947-4-1 tich luy I^2*t -> TRIP + LATCH
                ov = self.rated_current * random.uniform(2.3, 2.6)
                ia, ib, ic = ov, ov * 1.02, ov * 0.98
                va, vb, vc = 213.0 + random.uniform(-1, 1), 212.5 + random.uniform(-1, 1), 212.0 + random.uniform(-1, 1)
                pf = 0.78
                thd_v = 5.2
            elif scenario == 3:
                # Kich ban 3: Sut ap luoi sau (Voltage Sag ~0.76 pu = 168V) - IEEE 1159 / IEC 61000-4-30
                va = 168.0 + random.uniform(-2.0, 2.0)
                vb = 169.0 + random.uniform(-2.0, 2.0)
                vc = 167.5 + random.uniform(-2.0, 2.0)
                sag_i = self.rated_current * 1.32
                ia, ib, ic = sag_i, sag_i * 1.01, sag_i * 0.99
                pf = 0.79
            elif scenario == 4:
                # Kich ban 4: Lech pha / Mat pha 3 pha (VUF > 8%) - NEMA MG1 (>5% cam van hanh)
                va = 221.0 + random.uniform(-1, 1)
                vb = 219.5 + random.uniform(-1, 1)
                vc = 178.0 + random.uniform(-2, 2)  # Pha C sut manh -> VUF ~ 13%
                ia = self.rated_current * 1.45
                ib = self.rated_current * 1.35
                ic = self.rated_current * 0.45
                pf = 0.74
            elif scenario == 5:
                # Kich ban 5: Dong ro dat nguy hiem >= 350mA - IEC 60364-4-42 (Chong chay no tu dien >= 300mA)
                i_leak_ma = random.uniform(340.0, 410.0)
            elif scenario == 6:
                # Kich ban 6: Hong tu bu / cos(phi) thap ~0.68 - TT 39/2015/TT-BCT (CANH BAO PHAT + TINH Qc, KHONG CAT CNC)
                pf = random.uniform(0.65, 0.70)
                ia = self.base_current * 1.25
                ib = self.base_current * 1.24
                ic = self.base_current * 1.26
                thd_v = 7.4  # Kem song hai cao hon nguong 6.5% TT 39/2015
            elif scenario == 7:
                # Kich ban 7: Su co tinh vi ket o bi truc chinh / rung co hoc (dong VAN DUOI nguong qua tai IEC!)
                # AI Isolation Forest se phat hien som nho tuong quan bat thuong (PF, THD, bien thien dong manh)
                jitter = random.choice([-4.2, 4.5])
                ia = self.base_current + 3.2 + jitter
                ib = self.base_current + 2.8 - jitter * 0.5
                ic = self.base_current + 3.0 + jitter * 0.3
                pf = random.uniform(0.76, 0.82)
                thd_v = random.uniform(5.8, 6.4)
            elif scenario == 8:
                # Kich ban 8: Lang phi chay khong tai keo dai (Idle Power Waste - ISO 50001)
                ia = self.rated_current * 0.30 + random.uniform(-0.1, 0.1)
                ib = self.rated_current * 0.30 + random.uniform(-0.1, 0.1)
                ic = self.rated_current * 0.30 + random.uniform(-0.1, 0.1)
                pf = random.uniform(0.55, 0.62)
            elif scenario == 9:
                # Kich ban 9: Tang tai cao diem gay vuot Peak Demand nha may -> kich hoat Load Shedding cat HVAC (DEV_002)
                peak_i = self.rated_current * 1.02
                ia = peak_i + random.uniform(-0.2, 0.2)
                ib = peak_i + random.uniform(-0.2, 0.2)
                ic = peak_i + random.uniform(-0.2, 0.2)
                pf = 0.93

            # Tinh cong suat 3 pha chuan vat ly: S = Va*Ia + Vb*Ib + Vc*Ic
            s_total = va * ia + vb * ib + vc * ic
            p_total = s_total * pf
            sin_phi = math.sqrt(max(0.0, 1.0 - pf * pf))
            q_total = s_total * sin_phi

            # Tich luy dien nang moi giay (Wh -> kWh)
            self.energy_kwh += (p_total / 1000.0) / 3600.0
            self.reactive_kvarh += (q_total / 1000.0) / 3600.0

        # Dien ap day L-L ~ sqrt(3) * trung binh 2 pha
        vab = math.sqrt(va * va + vb * vb + va * vb)
        vbc = math.sqrt(vb * vb + vc * vc + vb * vc)
        vca = math.sqrt(vc * vc + va * va + vc * va)

        values = [
            va, vb, vc,
            vab, vbc, vca,
            ia, ib, ic,
            p_total, q_total, s_total,
            pf, freq, thd_v, i_leak_ma,
            self.energy_kwh, self.reactive_kvarh,
        ]
        regs = []
        for val in values:
            regs.extend(float_to_regs(val))
        return regs, {
            "va": va, "vb": vb, "vc": vc,
            "ia": ia, "ib": ib, "ic": ic,
            "p_kw": p_total / 1000.0, "pf": pf,
            "i_leak_ma": i_leak_ma, "relay": "CLOSED" if relay_closed else "OPEN",
        }


async def simulation_loop(context: ModbusServerContext, model: ThreePhaseLoadModel, proto_label: str):
    slave_ctx = context[model.slave_id]
    # Mac dinh khi khoi dong: Coil 0 = 1 (CLOSED / Dang cap dien)
    slave_ctx.setValues(1, 0, [1])
    slave_ctx.setValues(3, 100, [0, 0])

    while True:
        relay_closed = bool(slave_ctx.getValues(1, 0, count=1)[0])
        ctrl = slave_ctx.getValues(3, 100, count=2)
        scenario, remaining = int(ctrl[0]), int(ctrl[1])

        if scenario != 0 and remaining <= 0:
            scenario = 0
            slave_ctx.setValues(3, 100, [0, 0])
        elif scenario != 0 and remaining > 0:
            slave_ctx.setValues(3, 101, [remaining - 1])

        regs, summary = model.step(relay_closed=relay_closed, scenario=scenario)
        # Ghi 36 thanh ghi Holding Registers (0..35) theo chuan Float32 Big-Endian
        slave_ctx.setValues(3, 0, regs)

        logging.info(
            f"[{proto_label} | {model.device_id}] Relay={summary['relay']} | Scen={scenario} | "
            f"V=({summary['va']:.1f},{summary['vb']:.1f},{summary['vc']:.1f})V | "
            f"I=({summary['ia']:.1f},{summary['ib']:.1f},{summary['ic']:.1f})A | "
            f"P={summary['p_kw']:.2f}kW | PF={summary['pf']:.2f} | I_leak={summary['i_leak_ma']:.1f}mA"
        )
        await asyncio.sleep(1.0)


async def main():
    # --- Server 1: Modbus TCP (Port 5020) cho DEV_001 (May Phay CNC 01, Slave ID 1) ---
    cnc_store = ModbusSlaveContext(
        co=ModbusSequentialDataBlock(0, [1] + [0] * 15),
        hr=ModbusSequentialDataBlock(0, [0] * 120),
    )
    cnc_context = ModbusServerContext(slaves={1: cnc_store}, single=False)
    cnc_model = ThreePhaseLoadModel("DEV_001", slave_id=1, rated_current=18.0, base_current=14.2, base_pf=0.94)

    # --- Server 2: Modbus RTU-over-TCP (Port 5021, ModbusRtuFramer CRC-16) cho DEV_002 (HVAC, Slave ID 2) ---
    hvac_store = ModbusSlaveContext(
        co=ModbusSequentialDataBlock(0, [1] + [0] * 15),
        hr=ModbusSequentialDataBlock(0, [0] * 120),
    )
    hvac_context = ModbusServerContext(slaves={2: hvac_store}, single=False)
    hvac_model = ThreePhaseLoadModel("DEV_002", slave_id=2, rated_current=15.0, base_current=11.5, base_pf=0.92)

    import argparse
    from datetime import datetime, timedelta
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="Phat lai du lieu THAT thay cho nen mo phong")
    ap.add_argument("--real-file", default="dataset/real/household_power_consumption.txt")
    ap.add_argument("--real-start", default="2009-03-02", help="Ngay bat dau (YYYY-MM-DD)")
    ap.add_argument("--real-days", type=int, default=3)
    args = ap.parse_args()
    if args.real:
        cnc_model.load_real_rows(args.real_file, args.real_start, args.real_days)
        d2 = (datetime.strptime(args.real_start, "%Y-%m-%d") + timedelta(days=7)).strftime("%Y-%m-%d")
        hvac_model.load_real_rows(args.real_file, d2, args.real_days)

    asyncio.create_task(simulation_loop(cnc_context, cnc_model, "MODBUS-TCP"))
    asyncio.create_task(simulation_loop(hvac_context, hvac_model, "MODBUS-RTU"))

    logging.info("=====================================================================")
    logging.info("Khoi dong Industrial 3-Phase Modbus Field Simulator (PAC3200 Float32)")
    logging.info("  - DEV_001 (May Phay CNC 01 - CRITICAL)  : Modbus TCP @ 0.0.0.0:5020 (Slave 1)")
    logging.info("  - DEV_002 (HVAC Xuong 01   - SHEDDABLE) : Modbus RTU @ 0.0.0.0:5021 (Slave 2)")
    logging.info("=====================================================================")

    await asyncio.gather(
        StartAsyncTcpServer(context=cnc_context, address=("0.0.0.0", 5020)),
        StartAsyncTcpServer(context=hvac_context, address=("0.0.0.0", 5021), framer=ModbusRtuFramer),
    )


if __name__ == "__main__":
    asyncio.run(main())

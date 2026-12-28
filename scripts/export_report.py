"""
Industrial Docker Edge RAM & Electrical/Energy Audit Report Exporter
====================================================================
Thu thap du lieu thuc te va xuat bao cao gom:
  1. Bao cao Tai nguyen RAM / CPU cua 6 Docker Edge Containers (docker stats --no-stream)
     so sanh voi phan cung Edge thuc te (Raspberry Pi 4 - 4GB RAM).
  2. Bao cao Tong hop Thong so Dien 3 pha & Toi uu Nang luong tu InfluxDB 2.7
     (V, I, P, cos(phi), VUF%, THD_V%, Dong ro mA, Nhiet %, Dinh Demand kW, Chi phi EVN).
  3. Bao cao Nhat ky Su co (IEC / AI Isolation Forest / ISO 50001) & Lich su Dong/Ngat Relay
     tu PostgreSQL 15.
Xuat dong thoi:
  - File Word (.docx) chuan bao cao (Times New Roman, bang to mau) tai ./reports/
  - File CSV (ram_stats_*.csv & electrical_incidents_*.csv) de ve bieu do Excel.
"""

import os
import re
import sys
import json
import argparse
import subprocess
from datetime import datetime, timezone, timedelta

import pg8000.dbapi
from influxdb_client import InfluxDBClient
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.chart import BarChart, Reference
from openpyxl.utils import get_column_letter
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn, nsdecls

VN_TZ = timezone(timedelta(hours=7))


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

INFLUX_URL = "http://localhost:8086"
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN", "my-super-secret-edge-token-2026")
INFLUX_ORG = os.getenv("INFLUX_ORG", "industrial_org")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET", "energy_bucket")

PG_HOST = "127.0.0.1"
PG_DB = os.getenv("PG_DB", "energy_management")
PG_USER = os.getenv("PG_USER", "edge_admin")
PG_PASS = os.getenv("PG_PASS", "edge_password123")
PLANT_DEMAND_LIMIT_KW = float(os.getenv("PLANT_DEMAND_LIMIT_KW", "19.5"))

EDGE_CONTAINERS = [
    "edge_mosquitto",
    "edge_influxdb",
    "edge_postgres",
    "edge_modbus_gateway",
    "edge_ai_engine",
    "edge_grafana",
]


# =============================================================================
# 1. THU THAP RAM / CPU DOCKER EDGE
# =============================================================================
def parse_mem_to_mb(mem_str: str) -> float:
    """Chuyen chuoi '45.2MiB' / '1.2GiB' / '512KiB' / '120MB' sang MB."""
    m = re.match(r"^\s*([0-9.]+)\s*([a-zA-Z]+)", mem_str.strip())
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit.startswith("g"):
        return val * 1024.0
    if unit.startswith("m"):
        return val
    if unit.startswith("k"):
        return val / 1024.0
    if unit == "b":
        return val / (1024.0 * 1024.0)
    return val


def collect_docker_ram_stats():
    """Chay 'docker stats --no-stream' lay RAM/CPU thuc te cua cac container Docker Edge."""
    try:
        out = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{json .}}"],
            stderr=subprocess.STDOUT,
            text=True,
            timeout=15,
        )
    except Exception as e:
        return [], f"Khong the doc docker stats (Docker co the dang tat): {e}"

    rows = []
    for line in out.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        name = item.get("Name", "")
        if not name.startswith("edge_"):
            continue
        mem_raw = item.get("MemUsage", "0MiB / 0MiB")
        parts = [p.strip() for p in mem_raw.split("/")]
        used_mb = parse_mem_to_mb(parts[0]) if len(parts) >= 1 else 0.0
        limit_mb = parse_mem_to_mb(parts[1]) if len(parts) >= 2 else 0.0
        rows.append({
            "container": name,
            "cpu_pct": item.get("CPUPerc", "0.00%"),
            "mem_used_mb": round(used_mb, 2),
            "mem_limit_mb": round(limit_mb, 2),
            "mem_pct": item.get("MemPerc", "0.00%"),
            "net_io": item.get("NetIO", "0B / 0B"),
            "block_io": item.get("BlockIO", "0B / 0B"),
            "pids": item.get("PIDs", "0"),
        })

    rows.sort(key=lambda r: EDGE_CONTAINERS.index(r["container"]) if r["container"] in EDGE_CONTAINERS else 99)
    return rows, None


# =============================================================================
# 2. THU THAP BAO CAO DIEN NANG TU INFLUXDB 2.7
# =============================================================================
def collect_influx_electrical_summary(window_minutes: int = 60):
    fields = [
        "voltage", "current", "power_kw", "power_factor",
        "vuf_pct", "thd_v_pct", "leakage_ma", "thermal_pct",
        "plant_demand_kw", "cost_vnd_per_hr", "energy_kwh",
    ]
    field_filter = " or ".join([f'r["_field"] == "{f}"' for f in fields])
    summary = {}
    try:
        client = InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG, timeout=8000)
        qapi = client.query_api()

        for agg_fn in ("mean", "min", "max", "last"):
            flux = (
                f'from(bucket: "{INFLUX_BUCKET}")\n'
                f'  |> range(start: -{window_minutes}m)\n'
                f'  |> filter(fn: (r) => r["_measurement"] == "power_metrics")\n'
                f'  |> filter(fn: (r) => {field_filter})\n'
                f'  |> {agg_fn}()'
            )
            tables = qapi.query(flux, org=INFLUX_ORG)
            for table in tables:
                for rec in table.records:
                    dev = rec.values.get("device_id", "UNKNOWN")
                    fld = rec.get_field()
                    val = rec.get_value()
                    if val is None:
                        continue
                    summary.setdefault(dev, {}).setdefault(fld, {})[agg_fn] = float(val)
        client.close()
        return summary, None
    except Exception as e:
        return {}, f"Khong the truy van InfluxDB ({INFLUX_URL}): {e}"


# =============================================================================
# 3. THU THAP NHAT KY SU CO & RELAY TU POSTGRESQL 15
# =============================================================================
def collect_postgres_audit():
    result = {"devices": [], "layer_counts": [], "incidents": [], "relay_events": []}
    try:
        conn = pg8000.dbapi.connect(
            host=PG_HOST, port=5432, database=PG_DB, user=PG_USER, password=PG_PASS, timeout=5
        )
        cur = conn.cursor()

        cur.execute(
            "SELECT device_id, device_name, priority, protocol, phase_mode, rated_current_a, leakage_limit_ma "
            "FROM devices ORDER BY device_id"
        )
        result["devices"] = cur.fetchall()

        cur.execute(
            "SELECT COALESCE(detection_layer, 'UNKNOWN'), COALESCE(severity, 'INFO'), COUNT(*) "
            "FROM anomaly_logs GROUP BY detection_layer, severity ORDER BY COUNT(*) DESC"
        )
        result["layer_counts"] = cur.fetchall()

        cur.execute(
            "SELECT detected_at, device_id, detection_layer, standard_ref, severity, "
            "voltage, current, power_w, power_factor, vuf_pct, thermal_pct, leakage_ma, action_taken, detail "
            "FROM anomaly_logs ORDER BY detected_at DESC LIMIT 30"
        )
        result["incidents"] = cur.fetchall()

        cur.execute(
            "SELECT event_at, device_id, command, source, standard_ref, latched_state, reason "
            "FROM relay_events ORDER BY event_at DESC LIMIT 25"
        )
        result["relay_events"] = cur.fetchall()

        cur.close()
        conn.close()
        return result, None
    except Exception as e:
        return result, f"Khong the truy van PostgreSQL ({PG_HOST}:5432): {e}"


def load_ai_meta():
    path = "./ai-service/models/model_meta.json"
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


# =============================================================================
# 4. XUAT WORD (.DOCX) & CSV CHUAN BAO CAO
# =============================================================================
def set_cell_shading(cell, color_hex: str):
    cell._tc.get_or_add_tcPr().append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="{color_hex}"/>'))


def set_cell_margins(cell, top=65, bottom=65, left=85, right=85):
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in [("top", top), ("bottom", bottom), ("left", left), ("right", right)]:
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def set_table_borders(table, color="B0BEC5"):
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="6" w:space="0" w:color="{color}"/>'
        f'<w:bottom w:val="single" w:sz="6" w:space="0" w:color="{color}"/>'
        f'<w:left w:val="single" w:sz="6" w:space="0" w:color="{color}"/>'
        f'<w:right w:val="single" w:sz="6" w:space="0" w:color="{color}"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
        f'<w:insideV w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
        f"</w:tblBorders>"
    )
    table._tbl.tblPr.append(borders)


def add_heading_bar(doc, text: str):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(5)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    r.bold = True
    r.font.name = "Times New Roman"
    r.font.size = Pt(13)
    r.font.color.rgb = RGBColor(0x1B, 0x36, 0x5D)
    return p


def add_table(doc, headers, rows, widths, center_cols=()):
    table = doc.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)

    hdr = table.rows[0]
    hdr._tr.get_or_add_trPr().append(parse_xml(f'<w:tblHeader {nsdecls("w")}/>'))
    for i, h in enumerate(headers):
        cell = hdr.cells[i]
        cell.width = widths[i]
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        set_cell_shading(cell, "1B365D")
        set_cell_margins(cell, top=80, bottom=80, left=80, right=80)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(h)
        r.bold = True
        r.font.name = "Times New Roman"
        r.font.size = Pt(10)
        r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

    for r_idx, rvals in enumerate(rows):
        row = table.add_row()
        row._tr.get_or_add_trPr().append(parse_xml(f'<w:cantSplit {nsdecls("w")}/>'))
        is_total = isinstance(rvals[0], str) and rvals[0].startswith("TỔNG")
        bg = "E3F2FD" if is_total else ("F4F7FA" if r_idx % 2 == 1 else "FFFFFF")
        for c_idx, val in enumerate(rvals):
            cell = row.cells[c_idx]
            cell.width = widths[c_idx]
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            set_cell_shading(cell, bg)
            set_cell_margins(cell, top=60, bottom=60, left=80, right=80)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.12
            if c_idx in center_cols:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            sval = str(val)
            r = p.add_run(sval)
            r.font.name = "Times New Roman"
            r.font.size = Pt(9.5)
            if is_total or c_idx == 0:
                r.bold = True
            if sval in ("CRITICAL", "TRIP_OFF", "IEC_TRIP_LATCHED"):
                r.bold = True
                r.font.color.rgb = RGBColor(0xB7, 0x1C, 0x1C)
            elif sval in ("WARNING", "SHED_LOAD", "AI_EARLY_WARNING"):
                r.bold = True
                r.font.color.rgb = RGBColor(0xE6, 0x51, 0x00)
            elif sval in ("MANUAL_RESET", "RESTORE_SHED"):
                r.bold = True
                r.font.color.rgb = RGBColor(0x1B, 0x5E, 0x20)
    return table


def _style_xl_header(ws, row_idx: int, headers: list):
    fill = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")
    font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    thin = Side(border_style="thin", color="B0BEC5")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for col_idx, text in enumerate(headers, start=1):
        c = ws.cell(row=row_idx, column=col_idx, value=text)
        c.fill = fill
        c.font = font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = border
    ws.row_dimensions[row_idx].height = 28


def _style_xl_title(ws, title: str, subtitle: str, max_col: int):
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max_col)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=max_col)
    c1 = ws.cell(row=1, column=1, value=title)
    c1.font = Font(name="Calibri", size=14, bold=True, color="1B365D")
    c1.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26

    c2 = ws.cell(row=2, column=1, value=subtitle)
    c2.font = Font(name="Calibri", size=10, italic=True, color="455A64")
    c2.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 20


def _autosize_xl_cols(ws, min_w=12, max_w=46):
    for col in ws.columns:
        col_idx = col[0].column
        letter = get_column_letter(col_idx)
        best = min_w
        for cell in col:
            if cell.row <= 2:
                continue
            val = str(cell.value or "")
            if val.startswith("="):
                val = "123456.78"
            best = max(best, min(max_w, len(val) + 4))
        ws.column_dimensions[letter].width = best


def generate_excel_report(out_path: str, latest_path: str, tag: str, window_min: int, ram_rows, ram_err, influx_sum, influx_err, pg_data, pg_err, ai_meta):
    """Xuat file Excel (.xlsx) 4 Sheet voi cong thuc SUM, to mau muc do, AutoFilter & Bieu do cot RAM."""
    now_str = datetime.now(VN_TZ).strftime("%d/%m/%Y %H:%M:%S (UTC+7)")
    sub = f"Thoi diem xuat: {now_str}  |  Phien: {tag.upper()}  |  Cua so thong ke dien: {window_min} phut gan nhat"

    wb = Workbook()
    thin = Side(border_style="thin", color="CFD8DC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    zebra_fill = PatternFill(start_color="F4F7FA", end_color="F4F7FA", fill_type="solid")
    total_fill = PatternFill(start_color="E3F2FD", end_color="E3F2FD", fill_type="solid")
    red_fill = PatternFill(start_color="FFEBEE", end_color="FFEBEE", fill_type="solid")
    orange_fill = PatternFill(start_color="FFF3E0", end_color="FFF3E0", fill_type="solid")
    green_fill = PatternFill(start_color="E8F5E9", end_color="E8F5E9", fill_type="solid")
    blue_fill = PatternFill(start_color="E3F2FD", end_color="E3F2FD", fill_type="solid")

    # =========================================================================
    # SHEET 1: 1_RAM_Docker_Edge (Kem cong thuc SUM + Bieu do cot RAM)
    # =========================================================================
    ws1 = wb.active
    ws1.title = "1_RAM_Docker_Edge"
    _style_xl_title(ws1, "BÁO CÁO TÀI NGUYÊN RAM & CPU CỦA 6 CONTAINER DOCKER EDGE", sub, 8)

    headers1 = ["Container Docker Edge", "CPU (%)", "RAM Đang dùng (MB)", "Giới hạn RAM (MB)", "Tỷ lệ RAM", "Network I/O", "Disk I/O", "PIDs"]
    _style_xl_header(ws1, 4, headers1)

    if ram_rows:
        start_r = 5
        for idx, r in enumerate(ram_rows):
            row_i = start_r + idx
            vals = [r["container"], r["cpu_pct"], r["mem_used_mb"], r["mem_limit_mb"], r["mem_pct"], r["net_io"], r["block_io"], int(r["pids"]) if str(r["pids"]).isdigit() else r["pids"]]
            for c_i, v in enumerate(vals, start=1):
                cell = ws1.cell(row=row_i, column=c_i, value=v)
                cell.font = Font(name="Calibri", size=10.5, bold=(c_i == 1))
                cell.border = border
                if idx % 2 == 1:
                    cell.fill = zebra_fill
                cell.alignment = Alignment(horizontal="center" if c_i > 1 else "left", vertical="center")
                if c_i in (3, 4):
                    cell.number_format = "#,##0.0"

        end_r = start_r + len(ram_rows) - 1
        tot_r = end_r + 1
        ws1.cell(row=tot_r, column=1, value=f"TỔNG CỘNG ({len(ram_rows)} Container)")
        ws1.cell(row=tot_r, column=2, value="—")
        ws1.cell(row=tot_r, column=3, value=f"=SUM(C{start_r}:C{end_r})")
        ws1.cell(row=tot_r, column=4, value=f"=SUM(D{start_r}:D{end_r})")
        ws1.cell(row=tot_r, column=5, value=f"=C{tot_r}/4096")
        ws1.cell(row=tot_r, column=6, value="So với Raspberry Pi 4 (4096 MB)")
        ws1.cell(row=tot_r, column=7, value="—")
        ws1.cell(row=tot_r, column=8, value=f"=SUM(H{start_r}:H{end_r})")

        for c_i in range(1, 9):
            c = ws1.cell(row=tot_r, column=c_i)
            c.font = Font(name="Calibri", size=11, bold=True, color="1B365D")
            c.fill = total_fill
            c.border = border
            c.alignment = Alignment(horizontal="center" if c_i > 1 else "left", vertical="center")
        ws1.cell(row=tot_r, column=3).number_format = "#,##0.0"
        ws1.cell(row=tot_r, column=4).number_format = "#,##0.0"
        ws1.cell(row=tot_r, column=5).number_format = "0.0%"

        # Bieu do cot RAM tung container ngay trong Sheet 1
        chart = BarChart()
        chart.type = "col"
        chart.style = 10
        chart.title = "Mức tiêu thụ RAM thực tế theo Container Docker Edge (MB)"
        chart.y_axis.title = "RAM (MB)"
        chart.x_axis.title = "Container"
        data_ref = Reference(ws1, min_col=3, max_col=4, min_row=4, max_row=end_r)
        cats_ref = Reference(ws1, min_col=1, min_row=start_r, max_row=end_r)
        chart.add_data(data_ref, titles_from_data=True)
        chart.set_categories(cats_ref)
        chart.width = 22
        chart.height = 11
        ws1.add_chart(chart, f"A{tot_r + 2}")
    else:
        ws1.cell(row=5, column=1, value=ram_err or "Chưa có container Docker Edge nào đang chạy.")
    ws1.auto_filter.ref = f"A4:H{max(5, 4 + len(ram_rows))}"
    _autosize_xl_cols(ws1)

    # =========================================================================
    # SHEET 2: 2_Thong_So_Dien (InfluxDB + AI Benchmark)
    # =========================================================================
    ws2 = wb.create_sheet("2_Thong_So_Dien")
    _style_xl_title(ws2, f"BÁO CÁO TỔNG HỢP THÔNG SỐ ĐIỆN 3 PHA & TỐI ƯU NĂNG LƯỢNG ({window_min} PHÚT)", sub, 16)
    headers2 = [
        "Thiết bị", "V TB (V)", "V Min (V)", "V Max (V)",
        "I TB (A)", "I Max (A)", "P TB (kW)", "P Max (kW)",
        "cos(φ) TB", "cos(φ) Min", "VUF Max (%)", "THDV Max (%)",
        "Dòng rò Max (mA)", "Nhiệt Max (%)", "Đỉnh Demand Max (kW)", "Chi phí EVN TB (VNĐ/h)",
    ]
    _style_xl_header(ws2, 4, headers2)

    if influx_sum:
        for idx, dev_id in enumerate(sorted(influx_sum.keys())):
            d = influx_sum[dev_id]
            row_i = 5 + idx
            vals = [
                dev_id,
                round(d.get("voltage", {}).get("mean", 0), 2),
                round(d.get("voltage", {}).get("min", 0), 2),
                round(d.get("voltage", {}).get("max", 0), 2),
                round(d.get("current", {}).get("mean", 0), 2),
                round(d.get("current", {}).get("max", 0), 2),
                round(d.get("power_kw", {}).get("mean", 0), 3),
                round(d.get("power_kw", {}).get("max", 0), 3),
                round(d.get("power_factor", {}).get("mean", 0), 3),
                round(d.get("power_factor", {}).get("min", 0), 3),
                round(d.get("vuf_pct", {}).get("max", 0), 2),
                round(d.get("thd_v_pct", {}).get("max", 0), 2),
                round(d.get("leakage_ma", {}).get("max", 0), 1),
                round(d.get("thermal_pct", {}).get("max", 0), 1),
                round(d.get("plant_demand_kw", {}).get("max", 0), 2),
                round(d.get("cost_vnd_per_hr", {}).get("mean", 0), 0),
            ]
            for c_i, v in enumerate(vals, start=1):
                c = ws2.cell(row=row_i, column=c_i, value=v)
                c.font = Font(name="Calibri", size=10.5, bold=(c_i == 1))
                c.border = border
                if idx % 2 == 1:
                    c.fill = zebra_fill
                c.alignment = Alignment(horizontal="center", vertical="center")
                if c_i == 16:
                    c.number_format = "#,##0"
    else:
        ws2.cell(row=5, column=1, value=influx_err or "Chưa có dữ liệu đo điện trong InfluxDB.")

    if ai_meta:
        ai_r = max(7, 6 + len(influx_sum))
        ws2.cell(row=ai_r, column=1, value="MÔ HÌNH AI LOCAL ANOMALY DETECTION").font = Font(name="Calibri", size=11, bold=True, color="1B365D")
        ai_rows = [
            ("Thuật toán", ai_meta.get("algorithm", "IsolationForest")),
            ("ROC-AUC (Held-out Test)", ai_meta.get("roc_auc_test", "N/A")),
            ("Recall lỗi tinh vi (Kẹt ổ bi)", f"{float(ai_meta.get('bearing_wear_recall', 0)) * 100:.1f}%"),
            ("Độ trễ suy luận trên Edge", f"{ai_meta.get('inference_latency_ms', 'N/A')} ms/mẫu"),
            ("Ngưỡng trần Demand đăng ký", f"{PLANT_DEMAND_LIMIT_KW:.1f} kW"),
        ]
        for j, (k, v) in enumerate(ai_rows):
            ws2.cell(row=ai_r + 1 + j, column=1, value=k).font = Font(name="Calibri", size=10.5, bold=True)
            ws2.cell(row=ai_r + 1 + j, column=2, value=v).font = Font(name="Calibri", size=10.5)

    ws2.auto_filter.ref = f"A4:P{max(5, 4 + len(influx_sum))}"
    _autosize_xl_cols(ws2)

    # =========================================================================
    # SHEET 3: 3_Nhat_Ky_Su_Co (PostgreSQL anomaly_logs)
    # =========================================================================
    ws3 = wb.create_sheet("3_Nhat_Ky_Su_Co")
    _style_xl_title(ws3, "NHẬT KÝ SỰ CỐ AN TOÀN ĐIỆN (IEC), CẢNH BÁO AI & TỐI ƯU NĂNG LƯỢNG", sub, 14)
    headers3 = [
        "Thời gian", "Thiết bị", "Lớp phát hiện", "Tiêu chuẩn", "Mức độ",
        "V (V)", "I (A)", "P (W)", "PF", "VUF (%)", "Nhiệt (%)", "Dòng rò (mA)", "Hành động", "Chi tiết",
    ]
    _style_xl_header(ws3, 4, headers3)

    incidents = pg_data.get("incidents", [])
    if incidents:
        for idx, row in enumerate(incidents):
            row_i = 5 + idx
            dt, dev, layer, std, sev, v, i, pw, pf, vuf, th, lk, act, det = row
            dt_s = dt.strftime("%Y-%m-%d %H:%M:%S") if hasattr(dt, "strftime") else str(dt)[:19]
            vals = [dt_s, dev, layer, std, sev, v, i, pw, pf, vuf, th, lk, act, det]
            for c_i, val in enumerate(vals, start=1):
                c = ws3.cell(row=row_i, column=c_i, value=val)
                c.font = Font(name="Calibri", size=10)
                c.border = border
                c.alignment = Alignment(horizontal="center" if c_i <= 12 else "left", vertical="center")
                if c_i == 5:
                    if val == "CRITICAL":
                        c.fill = red_fill
                        c.font = Font(name="Calibri", size=10, bold=True, color="B71C1C")
                    elif val == "WARNING":
                        c.fill = orange_fill
                        c.font = Font(name="Calibri", size=10, bold=True, color="E65100")
                    else:
                        c.fill = blue_fill
                        c.font = Font(name="Calibri", size=10, bold=True, color="0D47A1")
    else:
        ws3.cell(row=5, column=1, value=pg_err or "Chưa ghi nhận sự cố nào trong bảng anomaly_logs.")
    ws3.auto_filter.ref = f"A4:N{max(5, 4 + len(incidents))}"
    _autosize_xl_cols(ws3)

    # =========================================================================
    # SHEET 4: 4_Lich_Su_Relay (PostgreSQL relay_events)
    # =========================================================================
    ws4 = wb.create_sheet("4_Lich_Su_Relay")
    _style_xl_title(ws4, "LỊCH SỬ ĐÓNG/NGẮT IOT RELAY, LOAD SHEDDING & MANUAL RESET (IEC 60204-1)", sub, 7)
    headers4 = ["Thời gian", "Thiết bị", "Lệnh Relay", "Nguồn lệnh", "Tiêu chuẩn", "Trạng thái khóa", "Lý do / Xác nhận kỹ sư"]
    _style_xl_header(ws4, 4, headers4)

    rel_events = pg_data.get("relay_events", [])
    if rel_events:
        for idx, row in enumerate(rel_events):
            row_i = 5 + idx
            dt, dev, cmd, src, std, latch, reason = row
            dt_s = dt.strftime("%Y-%m-%d %H:%M:%S") if hasattr(dt, "strftime") else str(dt)[:19]
            vals = [dt_s, dev, cmd, src, std, "KHÓA LATCH" if latch else "MỞ KHÓA", reason]
            for c_i, val in enumerate(vals, start=1):
                c = ws4.cell(row=row_i, column=c_i, value=val)
                c.font = Font(name="Calibri", size=10)
                c.border = border
                c.alignment = Alignment(horizontal="center" if c_i <= 6 else "left", vertical="center")
                if c_i == 3:
                    if val == "TRIP_OFF":
                        c.fill = red_fill
                        c.font = Font(name="Calibri", size=10, bold=True, color="B71C1C")
                    elif val == "SHED_LOAD":
                        c.fill = orange_fill
                        c.font = Font(name="Calibri", size=10, bold=True, color="E65100")
                    else:
                        c.fill = green_fill
                        c.font = Font(name="Calibri", size=10, bold=True, color="1B5E20")
    else:
        ws4.cell(row=5, column=1, value=pg_err or "Chưa ghi nhận lệnh Relay nào trong bảng relay_events.")
    ws4.auto_filter.ref = f"A4:G{max(5, 4 + len(rel_events))}"
    _autosize_xl_cols(ws4)

    wb.save(out_path)
    wb.save(latest_path)


def generate_word_report(out_path: str, latest_path: str, tag: str, window_min: int, ram_rows, ram_err, influx_sum, influx_err, pg_data, pg_err, ai_meta):
    now_str = datetime.now(VN_TZ).strftime("%d/%m/%Y %H:%M:%S (UTC+7)")
    doc = Document()

    # A4 Landscape cho bang nhieu cot dien nang & RAM dep, khong bi ep chu
    sec = doc.sections[0]
    sec.page_width = Cm(29.7)
    sec.page_height = Cm(21.0)
    sec.top_margin = Cm(1.6)
    sec.bottom_margin = Cm(1.6)
    sec.left_margin = Cm(1.6)
    sec.right_margin = Cm(1.6)

    doc.styles["Normal"].font.name = "Times New Roman"
    doc.styles["Normal"].font.size = Pt(11)

    # Header Title
    pt = doc.add_paragraph()
    pt.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pt.paragraph_format.space_after = Pt(3)
    rt = pt.add_run("BÁO CÁO HIỆU NĂNG RAM DOCKER EDGE & GIÁM SÁT ĐIỆN NĂNG CÔNG NGHIỆP")
    rt.bold = True
    rt.font.name = "Times New Roman"
    rt.font.size = Pt(15)
    rt.font.color.rgb = RGBColor(0x1B, 0x36, 0x5D)

    ps = doc.add_paragraph()
    ps.alignment = WD_ALIGN_PARAGRAPH.CENTER
    ps.paragraph_format.space_after = Pt(10)
    rs = ps.add_run(
        f"Thời điểm xuất báo cáo: {now_str}  |  Phiên: {tag.upper()}  |  Cửa sổ thống kê điện: {window_min} phút gần nhất"
    )
    rs.italic = True
    rs.font.size = Pt(10.5)
    rs.font.color.rgb = RGBColor(0x45, 0x5A, 0x64)

    # =========================================================================
    # PHAN 1: BAO CAO RAM & CPU DOCKER EDGE
    # =========================================================================
    add_heading_bar(doc, "1. BÁO CÁO TÀI NGUYÊN RAM & CPU CỦA HẠ TẦNG DOCKER EDGE")
    if ram_err:
        doc.add_paragraph(f"[Lưu ý] {ram_err}")
    elif not ram_rows:
        doc.add_paragraph("Hiện chưa có container Docker Edge nào đang chạy (vui lòng bật run_all.bat trước khi xuất báo cáo).")
    else:
        total_used = sum(r["mem_used_mb"] for r in ram_rows)
        total_limit = sum(r["mem_limit_mb"] for r in ram_rows)
        rpi_pct = (total_used / 4096.0) * 100.0

        p_ram_sum = doc.add_paragraph()
        p_ram_sum.paragraph_format.space_after = Pt(5)
        r_s1 = p_ram_sum.add_run("Đánh giá khả năng triển khai Edge: ")
        r_s1.bold = True
        p_ram_sum.add_run(
            f"Tổng RAM thực tế của {len(ram_rows)} container Docker Edge là {total_used:.1f} MB "
            f"(trên tổng giới hạn cấu hình {total_limit:.0f} MB), chỉ chiếm khoảng {rpi_pct:.1f}% dung lượng RAM của thiết bị Edge tiêu chuẩn Raspberry Pi 4 (4 GB RAM)."
        )

        ram_table_rows = [
            (
                r["container"], r["cpu_pct"], f"{r['mem_used_mb']:.1f} MB",
                f"{r['mem_limit_mb']:.0f} MB", r["mem_pct"], r["net_io"], r["block_io"], r["pids"],
            )
            for r in ram_rows
        ]
        ram_table_rows.append((
            f"TỔNG CỘNG ({len(ram_rows)} Container)", "—", f"{total_used:.1f} MB",
            f"{total_limit:.0f} MB", f"{rpi_pct:.1f}% (vs 4GB Edge)", "—", "—", "—",
        ))
        add_table(
            doc,
            ["Container Docker Edge", "CPU (%)", "RAM Đang dùng", "Giới hạn RAM", "Tỷ lệ RAM", "Network I/O", "Disk I/O", "PIDs"],
            ram_table_rows,
            [Cm(4.8), Cm(2.2), Cm(3.0), Cm(2.8), Cm(3.4), Cm(4.2), Cm(4.1), Cm(2.0)],
            center_cols=(1, 2, 3, 4, 7),
        )

    # =========================================================================
    # PHAN 2: BAO CAO THONG SO DIEN 3 PHA & TOI UU NANG LUONG (INFLUXDB)
    # =========================================================================
    add_heading_bar(doc, f"2. BÁO CÁO TỔNG HỢP THÔNG SỐ ĐIỆN & TỐI ƯU NĂNG LƯỢNG ({window_min} PHÚT GẦN NHẤT)")
    if influx_err:
        doc.add_paragraph(f"[Lưu ý] {influx_err}")
    elif not influx_sum:
        doc.add_paragraph("Chưa có dữ liệu đo điện trong InfluxDB trong khoảng thời gian thống kê.")
    else:
        elec_rows = []
        for dev_id in sorted(influx_sum.keys()):
            d = influx_sum[dev_id]

            def fmt_mm(fld, dec=1):
                if fld not in d:
                    return "—"
                return f"{d[fld].get('mean', 0):.{dec}f}\n({d[fld].get('min', 0):.{dec}f}–{d[fld].get('max', 0):.{dec}f})"

            v_str = fmt_mm("voltage", 1)
            i_str = fmt_mm("current", 1)
            p_str = fmt_mm("power_kw", 2)
            pf_str = fmt_mm("power_factor", 2)
            vuf_max = f"{d.get('vuf_pct', {}).get('max', 0):.2f}%"
            thd_max = f"{d.get('thd_v_pct', {}).get('max', 0):.2f}%"
            leak_max = f"{d.get('leakage_ma', {}).get('max', 0):.0f} mA"
            therm_max = f"{d.get('thermal_pct', {}).get('max', 0):.0f}%"
            dem_max = f"{d.get('plant_demand_kw', {}).get('max', 0):.2f} / {PLANT_DEMAND_LIMIT_KW:.1f} kW"
            cost_avg = f"{d.get('cost_vnd_per_hr', {}).get('mean', 0):,.0f} đ/h"
            kwh_last = f"{d.get('energy_kwh', {}).get('last', 0):.3f} kWh"

            elec_rows.append((dev_id, v_str, i_str, p_str, pf_str, vuf_max, thd_max, leak_max, therm_max, dem_max, cost_avg, kwh_last))

        add_table(
            doc,
            [
                "Thiết bị", "Điện áp V\nTB (Min–Max)", "Dòng điện A\nTB (Min–Max)", "Công suất kW\nTB (Min–Max)",
                "cos(φ)\nTB (Min–Max)", "VUF\nMax", "THDV\nMax", "Dòng rò\nMax", "Nhiệt\nMax",
                "Đỉnh Demand\n(Max / Trần)", "Chi phí EVN\n(TB)", "Điện năng\n(kWh)",
            ],
            elec_rows,
            [Cm(2.0), Cm(2.5), Cm(2.4), Cm(2.5), Cm(2.2), Cm(1.7), Cm(1.7), Cm(1.8), Cm(1.6), Cm(2.8), Cm(2.7), Cm(2.6)],
            center_cols=(0, 5, 6, 7, 8, 9, 10, 11),
        )

    # AI Model Benchmark summary
    if ai_meta:
        p_ai = doc.add_paragraph()
        p_ai.paragraph_format.space_before = Pt(6)
        r_ai1 = p_ai.add_run("Thông số Mô hình AI Local Anomaly Detection: ")
        r_ai1.bold = True
        p_ai.add_run(
            f"{ai_meta.get('algorithm', 'IsolationForest')} | "
            f"ROC-AUC (Test độc lập): {ai_meta.get('roc_auc_test', 'N/A')} | "
            f"Recall lỗi kẹt ổ bi: {float(ai_meta.get('bearing_wear_recall', 0)) * 100:.1f}% | "
            f"Độ trễ suy luận Edge: {ai_meta.get('inference_latency_ms', 'N/A')} ms/mẫu."
        )

    # =========================================================================
    # PHAN 3: NHAT KY SU CO AN TOAN DIEN, AI & TOI UU NANG LUONG (POSTGRESQL)
    # =========================================================================
    add_heading_bar(doc, "3. NHẬT KÝ SỰ CỐ AN TOÀN ĐIỆN (IEC), CẢNH BÁO AI & TỐI ƯU NĂNG LƯỢNG (POSTGRESQL)")
    if pg_err:
        doc.add_paragraph(f"[Lưu ý] {pg_err}")
    else:
        if pg_data["layer_counts"]:
            summary_txt = "  |  ".join([f"{layer} ({sev}): {cnt} sự kiện" for layer, sev, cnt in pg_data["layer_counts"]])
            p_cnt = doc.add_paragraph()
            p_cnt.paragraph_format.space_after = Pt(5)
            rc = p_cnt.add_run("Thống kê nhanh: ")
            rc.bold = True
            p_cnt.add_run(summary_txt)

        if pg_data["incidents"]:
            inc_rows = []
            for row in pg_data["incidents"]:
                dt, dev, layer, std, sev, v, i, pw, pf, vuf, th, lk, act, det = row
                dt_s = dt.strftime("%H:%M:%S %d/%m") if hasattr(dt, "strftime") else str(dt)[:19]
                inc_rows.append((
                    dt_s, dev or "", layer or "", std or "", sev or "",
                    f"{v:.1f}V / {i:.1f}A" if v is not None and i is not None else "—",
                    f"{pf:.2f}" if pf is not None else "—",
                    f"VUF {vuf:.1f}% | Th {th:.0f}% | Rò {lk:.0f}mA" if vuf is not None else "—",
                    act or "", det or "",
                ))
            add_table(
                doc,
                ["Thời gian", "Thiết bị", "Lớp phát hiện", "Tiêu chuẩn", "Mức độ", "V / I", "PF", "VUF / Nhiệt / Rò", "Hành động", "Chi tiết"],
                inc_rows,
                [Cm(2.4), Cm(1.8), Cm(2.8), Cm(2.7), Cm(1.9), Cm(2.4), Cm(1.2), Cm(3.3), Cm(3.0), Cm(5.0)],
                center_cols=(0, 1, 4, 6),
            )
        else:
            doc.add_paragraph("Chưa ghi nhận sự cố nào trong bảng anomaly_logs.")

        # =====================================================================
        # PHAN 4: LICH SU DONG / NGAT RELAY & MANUAL RESET (IEC 60204-1)
        # =====================================================================
        add_heading_bar(doc, "4. LỊCH SỬ ĐÓNG/NGẮT IOT RELAY, LOAD SHEDDING & MANUAL RESET (IEC 60204-1)")
        if pg_data["relay_events"]:
            rel_rows = []
            for row in pg_data["relay_events"]:
                dt, dev, cmd, src, std, latch, reason = row
                dt_s = dt.strftime("%H:%M:%S %d/%m") if hasattr(dt, "strftime") else str(dt)[:19]
                rel_rows.append((dt_s, dev or "", cmd or "", src or "", std or "", "KHÓA LATCH" if latch else "MỞ KHÓA", reason or ""))
            add_table(
                doc,
                ["Thời gian", "Thiết bị", "Lệnh Relay", "Nguồn lệnh", "Tiêu chuẩn", "Trạng thái khóa", "Lý do / Xác nhận kỹ sư"],
                rel_rows,
                [Cm(2.6), Cm(2.0), Cm(2.8), Cm(3.4), Cm(3.0), Cm(2.7), Cm(10.0)],
                center_cols=(0, 1, 2, 5),
            )
        else:
            doc.add_paragraph("Chưa ghi nhận lệnh đóng/ngắt Relay nào trong bảng relay_events.")

    doc.save(out_path)
    doc.save(latest_path)


def main():
    parser = argparse.ArgumentParser(description="Xuat bao cao RAM Docker Edge & Dien nang cong nghiep (.docx + .csv)")
    parser.add_argument("--tag", default="manual", help="Nhan phien bao cao (startup | shutdown | manual)")
    parser.add_argument("--minutes", type=int, default=60, help="Cua so thong ke InfluxDB (mac dinh 60 phut)")
    args = parser.parse_args()

    out_dir = os.path.abspath("./reports")
    os.makedirs(out_dir, exist_ok=True)
    ts_tag = datetime.now(VN_TZ).strftime("%Y%m%d_%H%M%S") + f"_{args.tag}"

    print("=========================================================================")
    print("  DANG THU THAP RAM DOCKER EDGE & BAO CAO DIEN NANG (INFLUXDB + POSTGRES)")
    print("=========================================================================")

    ram_rows, ram_err = collect_docker_ram_stats()
    if ram_rows:
        total_mb = sum(r["mem_used_mb"] for r in ram_rows)
        print(f"[1/3] Docker Edge RAM: {len(ram_rows)} containers | Tong RAM dang dung = {total_mb:.1f} MB ({total_mb/4096*100:.1f}% cua 4GB Edge)")
    else:
        print(f"[1/3] Docker Edge RAM: {ram_err or 'Khong co container nao dang chay'}")

    influx_sum, influx_err = collect_influx_electrical_summary(args.minutes)
    print(f"[2/3] InfluxDB Dien nang: {len(influx_sum)} thiet bi co du lieu" + (f" ({influx_err})" if influx_err else ""))

    pg_data, pg_err = collect_postgres_audit()
    print(
        f"[3/3] PostgreSQL Nhat ky: {len(pg_data['incidents'])} su co | {len(pg_data['relay_events'])} lenh Relay"
        + (f" ({pg_err})" if pg_err else "")
    )

    ai_meta = load_ai_meta()
    xlsx_path = os.path.join(out_dir, f"Bao_Cao_RAM_Va_Dien_{ts_tag}.xlsx")
    latest_xlsx = os.path.join(out_dir, "Bao_Cao_Moi_Nhat.xlsx")
    docx_path = os.path.join(out_dir, f"Bao_Cao_RAM_Va_Dien_{ts_tag}.docx")
    latest_docx = os.path.join(out_dir, "Bao_Cao_Moi_Nhat.docx")

    generate_excel_report(xlsx_path, latest_xlsx, args.tag, args.minutes, ram_rows, ram_err, influx_sum, influx_err, pg_data, pg_err, ai_meta)
    generate_word_report(docx_path, latest_docx, args.tag, args.minutes, ram_rows, ram_err, influx_sum, influx_err, pg_data, pg_err, ai_meta)

    print("-------------------------------------------------------------------------")
    print(f"[OK] Bao cao Excel moi nhat (4 Sheet + Bieu do) : {latest_xlsx}")
    print(f"[OK] Ban luu Excel theo thoi gian               : {xlsx_path}")
    print(f"[OK] Bao cao Word moi nhat                      : {latest_docx}")
    print("=========================================================================")


if __name__ == "__main__":
    main()

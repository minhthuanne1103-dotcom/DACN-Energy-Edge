-- =============================================================================
-- Industrial Energy Monitoring, IEC Safety & Local AI Edge Database Schema
-- =============================================================================

CREATE TABLE IF NOT EXISTS devices (
    device_id VARCHAR(50) PRIMARY KEY,
    device_name VARCHAR(120) NOT NULL,
    zone VARCHAR(50),
    priority VARCHAR(20) DEFAULT 'CRITICAL',          -- CRITICAL | SHEDDABLE
    protocol VARCHAR(40) DEFAULT 'MODBUS_TCP_PAC3200',
    phase_mode VARCHAR(10) DEFAULT '3P4W',
    rated_current_a FLOAT DEFAULT 18.0,
    leakage_limit_ma FLOAT DEFAULT 300.0,
    modbus_slave_id INT DEFAULT 1,
    relay_topic VARCHAR(120),
    status VARCHAR(20) DEFAULT 'ACTIVE',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS anomaly_logs (
    log_id SERIAL PRIMARY KEY,
    device_id VARCHAR(50) REFERENCES devices(device_id),
    detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    detection_layer VARCHAR(30) DEFAULT 'IEC_SAFETY', -- IEC_SAFETY | AI_ISOLATION_FOREST | ENERGY_OPT
    standard_ref VARCHAR(60),                         -- IEC 60947-4-1 | IEEE 1159 | NEMA MG1 | TT 39/2015 | ISO 50001
    severity VARCHAR(20) DEFAULT 'WARNING',           -- CRITICAL | WARNING | ADVISORY
    voltage FLOAT,
    current FLOAT,
    power_w FLOAT,
    power_factor FLOAT,
    vuf_pct FLOAT DEFAULT 0.0,
    thermal_pct FLOAT DEFAULT 0.0,
    leakage_ma FLOAT DEFAULT 0.0,
    anomaly_score FLOAT,
    action_taken VARCHAR(50),
    detail TEXT
);

CREATE TABLE IF NOT EXISTS relay_events (
    event_id SERIAL PRIMARY KEY,
    device_id VARCHAR(50) REFERENCES devices(device_id),
    event_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    command VARCHAR(30) NOT NULL,                     -- TRIP_OFF | SHED_LOAD | RESTORE_SHED | MANUAL_RESET
    source VARCHAR(40),                               -- IEC_SAFETY_ENGINE | ENERGY_OPT_ENGINE | OPERATOR_CLI | ESP32
    standard_ref VARCHAR(60),
    latched_state BOOLEAN DEFAULT FALSE,
    reason TEXT
);

-- Thong ke benchmark AI Local (RAM/CPU/toc do/do chinh xac) tung lan chay: scripts/benchmark_ai.py
CREATE TABLE IF NOT EXISTS ai_benchmark_runs (
    run_id SERIAL PRIMARY KEY,
    run_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    label VARCHAR(120),
    git_commit VARCHAR(20),
    python VARCHAR(20),
    sklearn VARCHAR(20),
    mem_limit_mb FLOAT,
    idle_samples INT, ram_idle_avg_mb FLOAT, ram_idle_max_mb FLOAT, cpu_idle_avg_pct FLOAT,
    burst_samples INT, ram_burst_avg_mb FLOAT, ram_burst_max_mb FLOAT, cpu_burst_avg_pct FLOAT, cpu_burst_max_pct FLOAT,
    rss_after_imports_mb FLOAT, rss_after_model_mb FLOAT, rss_peak_mb FLOAT, model_file_kb FLOAT, n_estimators INT,
    latency_mean_ms FLOAT, latency_p95_ms FLOAT, latency_p99_ms FLOAT, throughput_per_s FLOAT, batch_throughput_per_s FLOAT,
    test_samples INT, accuracy_pct FLOAT, precision_pct FLOAT, recall_pct FLOAT, f1_pct FLOAT, fpr_pct FLOAT, roc_auc FLOAT,
    recall_overload_pct FLOAT, recall_unbalance_pct FLOAT, recall_harmonic_pct FLOAT, recall_bearing_pct FLOAT,
    recall_sag_pct FLOAT, inrush_false_alarm_pct FLOAT
);

INSERT INTO devices (device_id, device_name, zone, priority, protocol, phase_mode, rated_current_a, leakage_limit_ma, modbus_slave_id, relay_topic)
VALUES
    ('DEV_001', 'Tu dien May Phay CNC 01 (3-Pha 380V)', 'Xuong_CNC_01', 'CRITICAL', 'MODBUS_TCP_PAC3200', '3P4W', 18.0, 300.0, 1, 'factory/zone1/DEV_001/relay/cmd'),
    ('DEV_002', 'Tu dien HVAC & Quat hut Xuong 01 (3-Pha)', 'Xuong_CNC_01', 'SHEDDABLE', 'MODBUS_RTU_PAC3200', '3P4W', 15.0, 300.0, 2, 'factory/zone1/DEV_002/relay/cmd'),
    ('DEV_003', 'Tai Demo IoT Phan cung that (ESP32 + PZEM)', 'Xuong_Demo_IoT', 'SHEDDABLE', 'ESP32_PZEM004T_TLS', '1P2W', 10.0, 30.0, 1, 'factory/zone1/DEV_003/relay/cmd')
ON CONFLICT (device_id) DO NOTHING;

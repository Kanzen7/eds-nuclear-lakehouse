# 02. Pemodelan Data, Kualitas Data (DQ), & Tata Kelola (Governance)

Dokumen ini menjadi acuan baku untuk pembuatan skrip SQL (`sql/01_init_schemas.sql`, `sql/03_setup_governance.sql`) dan logika validasi pada `src/etl/transform_silver.py`.

---

## 1. Spesifikasi DDL PostgreSQL 16 (Star Schema & Audit)

```sql
CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;

-- ==================== ZONA GOLD: TABEL DIMENSI ====================
CREATE TABLE IF NOT EXISTS gold.dim_country (
    country_key SERIAL PRIMARY KEY,
    country_iso3 VARCHAR(3) UNIQUE NOT NULL,
    country_name VARCHAR(100) NOT NULL,
    region_name VARCHAR(60) NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS gold.dim_reactor_type (
    reactor_type_key SERIAL PRIMARY KEY,
    reactor_code VARCHAR(20) UNIQUE NOT NULL,
    reactor_description VARCHAR(150) NOT NULL
);

CREATE TABLE IF NOT EXISTS gold.dim_time (
    time_key SERIAL PRIMARY KEY,
    vintage_year INT UNIQUE NOT NULL CHECK (vintage_year BETWEEN 1950 AND 2050),
    decade_label VARCHAR(10) NOT NULL
);

CREATE TABLE IF NOT EXISTS gold.dim_plant (
    plant_key SERIAL PRIMARY KEY,
    gppd_idnr VARCHAR(30) UNIQUE NOT NULL,
    country_key INT NOT NULL REFERENCES gold.dim_country(country_key),
    plant_name VARCHAR(150) NOT NULL,
    capacity_gwe NUMERIC(10, 4) NOT NULL CHECK (capacity_gwe >= 0),
    commissioning_year INT,
    is_year_imputed BOOLEAN DEFAULT FALSE,
    latitude NUMERIC(9, 6),
    longitude NUMERIC(9, 6),
    source_file VARCHAR(150) NOT NULL
);

-- ==================== ZONA GOLD: TABEL FAKTA ====================
CREATE TABLE IF NOT EXISTS gold.fact_nuclear_fleet_status (
    fleet_fact_id SERIAL PRIMARY KEY,
    country_key INT NOT NULL REFERENCES gold.dim_country(country_key),
    reactor_type_key INT NOT NULL REFERENCES gold.dim_reactor_type(reactor_type_key),
    time_key INT NOT NULL REFERENCES gold.dim_time(time_key),
    operational_units INT NOT NULL CHECK (operational_units >= 0),
    under_construction_units INT DEFAULT 0 CHECK (under_construction_units >= 0),
    suspended_units INT DEFAULT 0 CHECK (suspended_units >= 0),
    operational_capacity_gwe NUMERIC(10, 2) NOT NULL CHECK (operational_capacity_gwe >= 0),
    units_over_30_years INT DEFAULT 0,
    units_over_40_years INT DEFAULT 0,
    capacity_at_risk_gwe NUMERIC(10, 2) DEFAULT 0,
    source_batch_id VARCHAR(64) NOT NULL,
    CONSTRAINT uq_fleet_grain UNIQUE (country_key, reactor_type_key, time_key)
);

CREATE TABLE IF NOT EXISTS gold.fact_country_carbon_mix (
    carbon_fact_id SERIAL PRIMARY KEY,
    country_key INT NOT NULL REFERENCES gold.dim_country(country_key),
    time_key INT NOT NULL REFERENCES gold.dim_time(time_key),
    nuclear_share_pct NUMERIC(5, 2) CHECK (nuclear_share_pct BETWEEN 0 AND 100),
    fossil_share_pct NUMERIC(5, 2) CHECK (fossil_share_pct BETWEEN 0 AND 100),
    renewable_share_pct NUMERIC(5, 2) CHECK (renewable_share_pct BETWEEN 0 AND 100),
    total_generation_twh NUMERIC(12, 2) CHECK (total_generation_twh >= 0),
    carbon_intensity_gco2_kwh NUMERIC(8, 2) NOT NULL CHECK (carbon_intensity_gco2_kwh >= 0),
    source_batch_id VARCHAR(64) NOT NULL,
    CONSTRAINT uq_carbon_grain UNIQUE (country_key, time_key)
);

-- ==================== ZONA SILVER: TABEL AUDIT & KARANTINA ====================
CREATE TABLE IF NOT EXISTS silver.audit_dq_log (
    audit_id SERIAL PRIMARY KEY,
    batch_id VARCHAR(64) NOT NULL,
    dataset_code VARCHAR(10) NOT NULL,
    dq_dimension VARCHAR(30) NOT NULL,
    total_records INT NOT NULL,
    passed_records INT NOT NULL,
    failed_records INT NOT NULL,
    score_pct NUMERIC(5, 2) NOT NULL,
    evaluated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS silver.dq_quarantine_log (
    quarantine_id SERIAL PRIMARY KEY,
    batch_id VARCHAR(64) NOT NULL,
    dataset_code VARCHAR(10) NOT NULL,
    rule_id VARCHAR(20) NOT NULL,
    error_reason TEXT NOT NULL,
    raw_payload JSONB NOT NULL,
    review_status VARCHAR(20) DEFAULT 'PENDING',
    quarantined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ==================== INDEKS KINERJA KUERI (< 2 DETIK) ====================
CREATE INDEX IF NOT EXISTS idx_fleet_country_time ON gold.fact_nuclear_fleet_status (country_key, time_key);
CREATE INDEX IF NOT EXISTS idx_carbon_country_time ON gold.fact_country_carbon_mix (country_key, time_key);
CREATE INDEX IF NOT EXISTS idx_plant_country ON gold.dim_plant (country_key);
```

---

## 2. Katalog Aturan 6 Dimensi Kualitas Data (Data Quality Gate)

Formula skor tiap dimensi:
$$\text{Skor (\%)} = \left(\frac{\text{Jumlah Baris Lolos}}{\text{Total Baris Diuji}}\right) \times 100.00\%$$

| Kode | Dimensi | Logika Aturan Validasi | Penanganan Anomali | Target |
| :--- | :--- | :--- | :--- | :--- |
| **DQ-01** | Completeness | Kunci bisnis (`country_iso3`, `vintage_year`, `capacity_gwe`) tidak boleh `NULL`; catat rasio `NULL` pada `commissioning_year` DS-01 | Tolak kunci kosong ke karantina; tandai `is_year_imputed = TRUE` untuk tahun komisioning kosong | 100.00% |
| **DQ-02** | Accuracy | Selisih agregat kapasitas parsing PDF IAEA terhadap total global resmi (`377.10 GW(e)`) harus $\le 0.50\%$ | Catat peringatan pada `silver.audit_dq_log` jika deviasi $> 0.50\%$ | 99.50% |
| **DQ-03** | Consistency | Semua kode negara valid sesuai standar `ISO-3` dan seluruh satuan daya dikonversi ke `GW(e)` | Normalisasi via kamus; karantina entitas negara tak dikenal | 100.00% |
| **DQ-04** | Uniqueness | Tidak ada duplikasi pada `gppd_idnr` maupun kombinasi `(country_iso3, reactor_code, vintage_year)` | Deduplikasi deterministik berdasarkan `ingested_at` terbaru | 100.00% |
| **DQ-05** | Validity | Persentase bauran $0.00\text{–}100.00\%$; `capacity_at_risk_gwe <= operational_capacity_gwe`; kapasitas sub-kelompok $\le$ total global | Karantina otomatis anomali fisika (mis. `1,164.00 GW(e)`) ke `dq_quarantine_log` (JSONB) | 100.00% |
| **DQ-06** | Timeliness | Setiap baris memiliki `vintage_year` valid (`2023–2025`) dan stempel waktu eksekusi ETL | Tolak rekaman tanpa atribut tahun rilis | 100.00% |

---

## 3. Tata Kelola Data (Governance & RBAC PostgreSQL)

- **Data Owner:** VP / Head of Energy Transition (otoritas definisi KPI & faktor emisi rujukan).
- **Data Steward:** Enterprise Data Engineer (pengelola pipeline, metadata, kamus ISO-3, dan review log karantina).
- **Kebijakan Retensi:** Zona Bronze disimpan permanen minimal 5 tahun; log Python dirotasi setiap 90 hari; `audit_dq_log` disimpan permanen.

### Aturan Kontrol Akses (RBAC)
1. **`role_data_engineer`:** `ALL PRIVILEGES` pada skema `bronze`, `silver`, dan `gold`.
2. **`role_policy_analyst`:** `REVOKE ALL` pada `bronze`; `USAGE` dan `SELECT` pada `silver` dan `gold`.
3. **`role_executive`:** `REVOKE ALL` pada `bronze` dan `silver`; `SELECT` pada seluruh tabel/view di `gold` serta `SELECT` khusus pada `silver.audit_dq_log`.
# 03. Spesifikasi Dashboard Analitik & Pengujian Sistem

Dokumen ini menjadi acuan baku untuk pembuatan view analitik (`sql/02_create_views.sql`), antarmuka Streamlit (`src/dashboard/app.py`), dan pengujian otomatis (`tests/test_eds_validation.py`).

---

## 1. View Analitik Zona Gold (`sql/02_create_views.sql`)

```sql
CREATE OR REPLACE VIEW gold.vw_fleet_carbon_analytics AS
SELECT
    c.country_iso3,
    c.country_name,
    c.region_name,
    t.vintage_year,
    SUM(f.operational_units) AS total_units,
    SUM(f.operational_capacity_gwe) AS total_capacity_gwe,
    SUM(f.units_over_40_years) AS units_over_40y,
    SUM(f.capacity_at_risk_gwe) AS capacity_at_risk_gwe,
    ROUND(
        (SUM(f.units_over_40_years)::NUMERIC / NULLIF(SUM(f.operational_units), 0)) * 100, 2
    ) AS aging_ratio_pct,
    m.nuclear_share_pct,
    m.fossil_share_pct,
    m.renewable_share_pct,
    m.carbon_intensity_gco2_kwh
FROM gold.fact_nuclear_fleet_status f
JOIN gold.dim_country c ON f.country_key = c.country_key
JOIN gold.dim_time t ON f.time_key = t.time_key
LEFT JOIN gold.fact_country_carbon_mix m
    ON f.country_key = m.country_key AND f.time_key = m.time_key
GROUP BY
    c.country_iso3, c.country_name, c.region_name, t.vintage_year,
    m.nuclear_share_pct, m.fossil_share_pct, m.renewable_share_pct,
    m.carbon_intensity_gco2_kwh;
```

---

## 2. Struktur 4 Modul Dashboard Streamlit

**Sidebar Filter Global:**
- Tahun Rilis Data (`2023`, `2024`, `2025`)
- Wilayah / Negara (`ISO-3`)
- Tipe Teknologi Reaktor (`PWR`, `BWR`, `PHWR`, dll.)
- **Parameter Simulasi:** Slider Batas Usia Pensiun (`40`, `50`, `60` tahun) dan Skenario Pengganti Daya (`100% Gas Alam`, `Bauran Jaringan Nasional`, `100% Energi Terbarukan`)

**Empat Tab Utama:**
1. **Armada Global:** 4 kartu KPI utama (Kapasitas Operasional `GW(e)`, Unit Reaktor Aktif, Reaktor Usia >40 Tahun, Rata-Rata Emisi Dunia `458 gCO2/kWh`) + grafik sebaran kapasitas & perbandingan intensitas karbon antar-negara.
2. **Profil Penuaan:** Grafik batang bertumpuk (*stacked bar chart*) distribusi usia (`<30`, `30–40`, `>40` tahun) per negara dan tipe reaktor.
3. **Simulator Karbon:** Proyeksi perubahan intensitas karbon jaringan ($\Delta CI$) akibat pensiun reaktor tua menggunakan formula:
   $$\Delta CI = \text{Pangsa\_Nuklir\_Pensiun} \times (EF_{\text{Pengganti}} - EF_{\text{Nuklir}})$$
   dengan faktor emisi acuan:
   - $EF_{\text{Nuklir}} = 12\text{ gCO}_2/\text{kWh}$
   - $EF_{\text{Gas}} = 490\text{ gCO}_2/\text{kWh}$
   - $EF_{\text{RE}} = 25\text{ gCO}_2/\text{kWh}$
4. **Audit DQ & Lineage:** Tabel skor 6 dimensi dari `silver.audit_dq_log`, daftar baris anomali dari `silver.dq_quarantine_log` (menampilkan anomali `1,164.00 GW(e)`), serta `batch_id` dan stempel waktu eksekusi terakhir.

---

## 3. Matriks Skenario Pengujian (`tests/test_eds_validation.py`)

| Kode Uji | Fokus Pengujian | Kriteria Lulus (Pass Criteria) |
| :--- | :--- | :--- |
| **TC-01** | Ingesti CSV & Parsing PDF IAEA | Seluruh tabel masuk ke skema `bronze` dengan `ingested_at` dan `source_file` terisi `100.00%` |
| **TC-02** | Deteksi Anomali Data Quality | Anomali `1,164.00 GW(e)` dan baris `NULL` tertangkap di `silver.dq_quarantine_log` serta skor 6 dimensi tercatat di `silver.audit_dq_log` |
| **TC-03** | Integritas & Idempotensi Star Schema | Menjalankan `load_gold.py` 2 kali berturut-turut menghasilkan 0 duplikasi dan `100.00%` foreign key valid |
| **TC-04** | Penegakan RBAC Governance | Aksi `DELETE`/`UPDATE` pada skema `bronze` menggunakan `role_policy_analyst` ditolak PostgreSQL (`permission denied`) |
| **TC-05** | Replikasi & Kinerja Dashboard | Eksekusi ulang `run_pipeline.py` menghasilkan KPI identik dan waktu kueri `gold.vw_fleet_carbon_analytics` $< 2.00$ detik |
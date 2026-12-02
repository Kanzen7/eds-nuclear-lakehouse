# 01. Arsitektur & Spesifikasi Kebutuhan Sistem (EDS)

**Proyek:** Perancangan dan Implementasi Enterprise Data System (EDS) Berbasis Arsitektur Lakehouse untuk Analisis Siklus Hidup Armada Nuklir, Dekomisioning, dan Intensitas Karbon Beban Dasar  
**Penyusun:** Ferdi Ivano (24.K1.0048) — Program Studi Enterprise Data System, UNIKA Soegijapranata  
**Organisasi Target:** Divisi Perencanaan Transisi Energi dan Dekarbonisasi  

---

## 1. Spesifikasi Lingkungan Teknis (Tech Stack)
- **Runtime & ETL:** Python 3.11+ (`pandas`, `pdfplumber`, `SQLAlchemy`, `psycopg2-binary`, `python-dotenv`, `pycountry`)
- **Repositori Data:** PostgreSQL 16 (3 skema logis: `bronze`, `silver`, `gold`)
- **Dashboard Analitik:** Streamlit 1.38+ & Plotly
- **Pengujian:** `pytest`

---

## 2. Profil Sumber Data Hybrid
| Kode | Sumber Data | Format | Granularitas | Tantangan Integrasi & Kualitas Awal |
| :--- | :--- | :--- | :--- | :--- |
| **DS-01** | WRI Global Power Plant Database v1.3.0 | CSV (Terstruktur) | Plant-level (34,936 total; 195 nuklir) | 50.00% nilai kosong (`NULL`) pada `commissioning_year`; satuan daya `MW` |
| **DS-02** | IAEA Nuclear Power Reactors (RDS-2, 2023–2025) | PDF (Tidak Terstruktur) | Unit-level & agregat negara (25 tabel) | Memerlukan parsing tabel PDF; ditemukan anomali cetak `1,164.00 GW(e)` pada kelompok usia >40 tahun (melebihi total dunia `377.10 GW(e)`) |
| **DS-03** | Ember & OWID Electricity Carbon Data (Edisi 2025) | CSV (Terstruktur) | Country-year | Variasi penamaan negara dan keberadaan baris agregat regional (`World`, `EU-27`) |

---

## 3. Spesifikasi Kebutuhan Fungsional (FR) & Non-Fungsional (NFR)
### Kebutuhan Fungsional
- **FR-01 (Ingesti CSV):** Ekstraksi otomatis berkas CSV WRI GPPD dan Ember ke skema `bronze` via `pandas`.
- **FR-02 (Ekstraksi PDF):** Parsing tabel statistik reaktor dari PDF IAEA RDS-2 menggunakan `pdfplumber`.
- **FR-03 (Standardisasi Entitas):** Penyeragaman nama negara ke standar ISO 3166-1 alpha-3 (`ISO-3`) dan konversi satuan daya `MW` $\rightarrow$ `GW(e)` (`capacity_mw / 1000.0`).
- **FR-04 (Validasi & Karantina DQ):** Evaluasi 6 dimensi kualitas data ke `silver.audit_dq_log` dan karantina anomali ke `silver.dq_quarantine_log`.
- **FR-05 (Pemuatan Star Schema):** Pemuatan idempoten (*UPSERT*) ke 4 tabel dimensi dan 2 tabel fakta pada skema `gold`.
- **FR-06 (Simulasi Dekarbonisasi):** Dashboard interaktif dengan parameter batas usia pensiun (40/50/60 tahun) dan skenario pengganti daya.

### Kebutuhan Non-Fungsional
- **NFR-01 (Replikabilitas):** Seluruh pipeline dapat dijalankan ulang bebas error melalui satu orkestrator (`run_pipeline.py`) dan berkas `.env`.
- **NFR-02 (Auditabilitas):** 100.00% rekaman Zona Gold dapat ditelusuri kembali ke `source_file`, `batch_id`, dan `ingested_at` pada Zona Bronze.
- **NFR-03 (Keamanan Akses):** Penegakan Role-Based Access Control (RBAC) pada tingkat skema PostgreSQL.
- **NFR-04 (Kinerja Kueri):** Waktu respons kueri analitik dashboard $< 2.00$ detik dengan indeks B-Tree dan database view.

---

## 4. Arsitektur Medallion Lakehouse (3 Zona)
1. **Zona Bronze (`bronze` — Raw Layer):** Salinan mentah *immutable* (`raw_wri_plants`, `raw_iaea_reactors`, `raw_ember_emissions`) dilengkapi kolom audit `batch_id`, `source_file`, `data_vintage_year`, dan `ingested_at`.
2. **Zona Silver (`silver` — Cleansed & DQ Gate):** Filter `primary_fuel = 'Nuclear'`, standardisasi ISO-3, konversi `GW(e)`, penandaan imputasi `is_year_imputed`, dan pemisahan rekaman valid (`stg_nuclear_fleet`, `stg_carbon_mix`) dari anomali (`dq_quarantine_log`).
3. **Zona Gold (`gold` — Curated Star Schema):** Tabel dimensi (`dim_country`, `dim_reactor_type`, `dim_time`, `dim_plant`), tabel fakta (`fact_nuclear_fleet_status`, `fact_country_carbon_mix`), dan view analitik (`vw_fleet_carbon_analytics`).
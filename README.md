# EDS Lakehouse — Siklus Hidup Armada Nuklir & Intensitas Karbon

Prototipe **Enterprise Data System (EDS)** untuk mengintegrasikan inventaris pembangkit WRI, statistik reaktor nuklir IAEA, dan data karbon listrik Ember/OWID. Tujuan analitisnya adalah memantau siklus hidup armada nuklir dan dekomisioning serta membandingkannya dengan intensitas karbon listrik beban dasar.

## Acuan proyek

Dokumen spesifikasi proyek yang tersedia di `docs/` menjadi acuan utama:

- `docs/arsitektur_kebutuhan_sistem_eds.md` — arsitektur, kebutuhan, dan profil sumber.
- `docs/pemodelan_data_data_quality_governance.md` — model data, enam dimensi DQ, dan RBAC.
- `docs/spesifikasi_dashboard_pengujian_sistem.md` — view analitik, empat modul dashboard, dan kriteria pengujian.

## Cakupan yang sudah tersedia

Prototipe mencakup utilitas koneksi PostgreSQL berbasis RBAC, pemetaan negara ISO-3/wilayah, skrip SQL, ekstraksi Bronze, gerbang DQ Silver, pemuatan Gold idempoten, orkestrator pipeline, dashboard Streamlit empat modul, serta suite integration test TC-01 sampai TC-05.

## Arsitektur Medallion Lakehouse

PostgreSQL 16 menggunakan tiga skema logis. File sumber mentah ditempatkan di `data/raw/`; orkestrator memuatnya ke Bronze, menstandarkan dan memvalidasi data di Silver, lalu membentuk model analitik di Gold.

| Zona | Peran dan objek sesuai spesifikasi |
| --- | --- |
| **Bronze (`bronze`)** | Salinan mentah append-only: `raw_wri_plants`, `raw_iaea_reactors`, dan `raw_ember_emissions`. Trigger menolak `UPDATE`, `DELETE`, dan `TRUNCATE`; koreksi sumber masuk sebagai batch baru. Rekaman membawa atribut audit untuk lineage. |
| **Silver (`silver`)** | Standardisasi dan gerbang kualitas: `stg_nuclear_plants`, `stg_nuclear_fleet`, `stg_carbon_mix`, `audit_dq_log`, dan `dq_quarantine_log`. Filter bahan bakar nuklir, normalisasi ISO-3, konversi MW ke GW(e), serta penandaan tahun imputasi dilakukan pada lapisan ini. Rekaman valid dipisahkan dari anomali yang dikarantina. |
| **Gold (`gold`)** | Star schema untuk analitik: dimensi `dim_country`, `dim_reactor_type`, `dim_time`, `dim_plant`; fakta `fact_nuclear_fleet_status`, `fact_country_carbon_mix`; dan view `vw_fleet_carbon_analytics`. Pemuatan target dirancang idempoten dengan UPSERT. |

Lineage harus memungkinkan setiap rekaman Gold ditelusuri ke `source_file`, `batch_id`, dan `ingested_at` di Bronze. Indeks B-Tree dan view analitik ditujukan untuk respons kueri dashboard di bawah 2 detik.

## Profil sumber data hybrid

| ID | Sumber dan grain | Peran serta catatan kualitas awal |
| --- | --- | --- |
| **DS-01** | WRI Global Power Plant Database (GPPD) v1.3.0 — CSV, plant-level | Spesifikasi mencatat 34.936 pembangkit, termasuk 195 pembangkit nuklir. `commissioning_year` memiliki sekitar 50% nilai kosong dan kapasitas menggunakan MW. Tahun komisioning kosong perlu ditandai melalui `is_year_imputed`; konversi kapasitas ke GW(e) menggunakan `capacity_mw / 1000.0`. |
| **DS-02** | IAEA Nuclear Power Reactors, Reference Data Series No. 2 (RDS-2) edisi 2023–2025 — PDF, unit-level dan agregat negara | Memerlukan ekstraksi tabel dengan `pdfplumber` (25 tabel menurut spesifikasi). Dokumen menandai anomali cetak `1,164.00 GW(e)` pada kelompok usia >40 tahun yang melampaui total global `377.10 GW(e)`; nilai ini perlu dikarantina, bukan dipakai sebagai kapasitas analitis. |
| **DS-03** | Ember & OWID Electricity Carbon Data edisi 2025 — CSV, country-year | Menyediakan konteks bauran dan karbon listrik. Variasi nama negara serta entitas agregat regional seperti `World` dan `EU-27` perlu ditangani pada standardisasi; entitas agregat tidak boleh dipetakan sebagai negara. |

Simpan file sumber yang diunduh beserta versinya di Bronze. Normalisasi ISO-3 menyelaraskan sumber, tetapi provenance, periode, satuan, dan definisi setiap metrik tetap harus dipertahankan.

## Gerbang kualitas data: enam dimensi

Skor setiap dimensi dihitung sebagai `(baris lolos / total baris diuji) × 100%` dan dicatat ke `silver.audit_dq_log`. Rekaman yang ditolak atau menyimpang dicatat ke `silver.dq_quarantine_log` dengan payload mentah JSONB sesuai skema spesifikasi.

| Kode | Dimensi | Aturan dan tindakan | Target |
| --- | --- | --- | ---: |
| **DQ-01** | Completeness | Kunci `country_iso3`, `vintage_year`, dan `capacity_gwe` tidak boleh NULL. Catat rasio NULL `commissioning_year`; karantina kunci wajib yang kosong dan beri `is_year_imputed = TRUE` pada tahun komisioning yang diimputasi. | 100% |
| **DQ-02** | Accuracy | Bandingkan agregat kapasitas PDF IAEA dengan total global resmi `377.10 GW(e)`; toleransi deviasi maksimal 0,50%. Deviasi di atas ambang dicatat sebagai peringatan di audit DQ. | 99,50% |
| **DQ-03** | Consistency | Validasi semua kode ISO-3 dan satuan GW(e); normalisasi melalui kamus negara/wilayah. Negara yang tidak dikenal masuk karantina. | 100% |
| **DQ-04** | Uniqueness | Pastikan `gppd_idnr` dan kombinasi `(country_iso3, reactor_code, vintage_year)` unik. Deduplikasi deterministik memilih rekaman dengan `ingested_at` terbaru. | 100% |
| **DQ-05** | Validity | Validasi persentase bauran 0–100, kapasitas risiko tidak melebihi kapasitas operasi, dan subkelompok kapasitas tidak melebihi total. Karantina anomali fisik seperti `1,164.00 GW(e)`. | 100% |
| **DQ-06** | Timeliness | Pastikan setiap rekaman memiliki `vintage_year` valid pada rentang 2023–2025 dan stempel waktu eksekusi ETL; tolak rekaman tanpa tahun rilis. | 100% |

## Tata kelola dan koneksi RBAC

Buat login PostgreSQL dan berikan keanggotaan pada role RBAC yang sesuai. Kredensial `.env` dipetakan sebagai berikut; hak akses aktual tetap diberlakukan oleh PostgreSQL:

| Role | Variabel `.env` | Cakupan |
| --- | --- | --- |
| `role_data_engineer` | `DB_USER`, `DB_PASSWORD` | Semua hak pada skema `bronze`, `silver`, dan `gold`. |
| `role_policy_analyst` | `POLICY_ANALYST_DB_USER`, `POLICY_ANALYST_DB_PASSWORD` | Tanpa akses ke Bronze; `USAGE` dan `SELECT` pada Silver dan Gold. |
| `role_executive` | `EXEC_DB_USER`, `EXEC_DB_PASSWORD` | Tanpa akses ke Bronze/Silver kecuali `SELECT` pada `silver.audit_dq_log`; `SELECT` pada tabel dan view Gold. |

`src/utils/db.py` menyediakan `get_engine(role=...)` untuk ketiga profil dan `transaction(...)` sebagai context manager. Transaksi di-commit saat blok selesai normal dan di-rollback ketika terjadi exception. Tutup engine yang dibuat dengan `dispose()` setelah selesai digunakan.

Data Owner adalah VP/Head of Energy Transition; Data Steward adalah Enterprise Data Engineer. Bronze disimpan minimal lima tahun, `silver.audit_dq_log` disimpan permanen, dan log Python direncanakan dirotasi setiap 90 hari.

## Spesifikasi dashboard

Dashboard Streamlit/Plotly dirancang memiliki filter global untuk tahun rilis (2023–2025), wilayah/negara ISO-3, tipe reaktor, batas usia pensiun (40/50/60 tahun), dan skenario pengganti daya (100% gas alam, bauran jaringan nasional, atau 100% energi terbarukan).

Empat modul yang dituju:

1. **Armada Global** — KPI kapasitas operasional GW(e), unit aktif, unit berusia >40 tahun, serta rata-rata emisi dunia 458 gCO₂/kWh; grafik sebar kapasitas dan perbandingan intensitas karbon.
2. **Profil Penuaan** — stacked bar distribusi usia `<30`, `30–40`, dan `>40` tahun menurut negara dan tipe reaktor.
3. **Simulator Karbon** — proyeksi `ΔCI = pangsa nuklir yang dipensiunkan × (EF pengganti − EF nuklir)`. Faktor acuan: nuklir 12, gas 490, dan energi terbarukan 25 gCO₂/kWh.
4. **Audit DQ & Lineage** — skor enam dimensi, rekaman karantina termasuk anomali `1,164.00 GW(e)`, `batch_id`, dan waktu eksekusi terakhir.

## Ekstraksi Bronze dan data demo

`src/utils/sample_seed.py` menyiapkan tiga sumber sintetis (`sample_wri_gppd_v1_3_0.csv`, `sample_ember_carbon_2025.csv`, dan `sample_iaea_rds2_2026.pdf`) saat belum ada sumber CSV/PDF asli. Sampel tidak menggantikan file yang sudah ada dan diberi penanda bahwa nilainya sintetis; jangan gunakan sebagai angka pelaporan atau analisis kebijakan.

`src/etl/extract_bronze.py` menerima `batch_id` UUID, memanggil generator bila belum ada data, membaca DS-01/DS-03 dengan pandas, mengekstrak tabel DS-02 dengan `pdfplumber`, lalu menulis satu batch ke tiga tabel Bronze dalam satu transaksi. Baris CSV tidak difilter berdasarkan kualitas; nilai yang tidak dapat dipetakan menjadi NULL tetapi barisnya tetap dipertahankan. Baris PDF yang tidak cocok dengan tabel reaktor dikenali akan menyebabkan kesalahan eksplisit bila tidak ditemukan tabel sumber yang dapat dipetakan.

`src/etl/transform_silver.py` membaca batch yang sama, menerapkan DQ-01 sampai DQ-06, mencatat skor audit, mengarantina pelanggaran dengan payload JSONB, dan menulis staging bersih. DQ-02 membandingkan kapasitas IAEA pada vintage terbaru dengan 377,10 GW(e) dan toleransi 0,50%. Tahun komisioning WRI yang kosong diimputasi dari profil negara dan tetap ditandai melalui `is_year_imputed`; nilai tahun sumber yang kosong disimpan untuk audit. `src/etl/load_gold.py` memuat dimensi dan fakta dalam satu transaksi ACID dengan `ON CONFLICT ... DO UPDATE` agar pemuatan berulang idempoten. `run_pipeline.py` mengorkestrasi semua tahap dan mencatat log JSON ke terminal serta `logs/pipeline_YYYYMMDD.log`.

Contoh pemanggilan dari root proyek:

```python
from uuid import uuid4

from src.etl.extract_bronze import extract_bronze

result = extract_bronze(uuid4())
print(result)
```

Untuk membuat file demo secara langsung, jalankan `python -m src.utils.sample_seed`. ReportLab digunakan jika terpasang; fallback PDF berbasis standard library tetap menghasilkan tabel bergaris agar dapat dibaca parser PDF. ReportLab juga sudah tercantum di `requirements.txt`.

## Struktur proyek

```text
data/raw/       Sumber CSV/PDF mentah (Bronze)
docs/           Spesifikasi arsitektur, data/governance, dashboard/testing
logs/           Log lokal (retensi target rotasi 90 hari)
sql/            Migrasi skema, view analitik, dan setup governance
src/utils/      Utilitas koneksi PostgreSQL dan pemetaan ISO-3/wilayah
src/etl/        Ekstraksi Bronze, transformasi Silver, dan loader Gold
src/dashboard/  Dashboard Streamlit armada, penuaan, simulator karbon, dan audit
tests/          Integration test TC-01 sampai TC-05 untuk PostgreSQL
```

`sql/01_init_schemas.sql`, `sql/02_create_views.sql`, dan `sql/03_setup_governance.sql` sudah tersedia. Pipeline `run_pipeline.py`, transformasi `src/etl/transform_silver.py`, loader `src/etl/load_gold.py`, dashboard `src/dashboard/app.py`, dan skenario pengujian `tests/test_eds_validation.py` sudah tersedia.

## Instalasi dan replikasi end-to-end

Prasyarat: Python 3.11+ dan PostgreSQL 16. Contoh perintah menggunakan PowerShell di Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Atur host, port, nama database, kredensial bootstrap (`DB_ADMIN_USER`/`DB_ADMIN_PASSWORD`), dan tiga login aplikasi pada `.env`. Akun bootstrap harus dapat membuat role dan skema; gunakan akun DBA/superuser yang disetujui untuk tugas inisialisasi. `DB_USER`, `POLICY_ANALYST_DB_USER`, dan `EXEC_DB_USER` harus login PostgreSQL yang masing-masing diberi keanggotaan role RBAC terkait. Jangan commit `.env` atau kata sandi. `RAW_DATA_DIR` menunjuk ke direktori sumber mentah.

Urutan replikasi adalah **Setup DB → Migrasi SQL → Pipeline → Streamlit → pytest**. Migrasi diperlukan sebelum pipeline dijalankan. Integration test memakai database khusus `EDS_TEST_DB_NAME` karena menginisialisasi skema test, mengganti staging Silver, dan melakukan UPSERT Gold.

1. Siapkan layanan PostgreSQL 16 dan buat database sesuai `DB_NAME`. Login bootstrap perlu hak membuat skema, role, dan grant. Login aplikasi perlu dibuat dan diberi keanggotaan role RBAC setelah role grup dibuat.
2. Inisialisasi skema, view, dan RBAC secara berurutan dengan satu transaksi:

   ```powershell
   python -m src.utils.init_db
   ```

   Runner memakai `DB_ADMIN_USER`/`DB_ADMIN_PASSWORD` dan membaca file SQL dari direktori proyek. Jika salah satu skrip gagal, transaksi dibatalkan.

3. Jalankan pipeline dari root proyek. Jika `data/raw/` tidak memiliki dataset sumber, file demo sintetis dibuat otomatis:

   ```powershell
   python run_pipeline.py
   ```

4. Jalankan aplikasi Streamlit:

   ```powershell
   streamlit run src/dashboard/app.py
   ```

5. Buat database khusus untuk integration test, lalu isi `EDS_TEST_DB_NAME` di `.env` (contoh: `eds_nuclear_lakehouse_test`). Akun bootstrap harus dapat menginisialisasi skema test; login engineer dan policy analyst harus sudah dibuat serta menjadi anggota role RBAC. Tes akan menginisialisasi skema database tersebut sebelum menjalankan skenario:

   ```powershell
   psql -U postgres -c "CREATE DATABASE eds_nuclear_lakehouse_test;"
   pytest
   ```

   Jangan arahkan `EDS_TEST_DB_NAME` ke database produksi atau database kerja yang perlu dipertahankan.

## Pengujian otomatis sistem

Spesifikasi mengarahkan pengujian berikut di `tests/test_eds_validation.py`:

| Kode | Fokus | Kriteria lulus |
| --- | --- | --- |
| **TC-01** | Ingesti CSV dan parsing PDF IAEA | Tabel masuk ke Bronze dengan `ingested_at` dan `source_file` terisi 100%. |
| **TC-02** | Deteksi anomali DQ | Anomali `1,164.00 GW(e)` dan NULL terdeteksi/ditangani; skor enam dimensi tercatat. |
| **TC-03** | Integritas dan idempotensi Gold | Pipeline Gold dijalankan dua kali tanpa duplikasi dan dengan 100% foreign key valid. |
| **TC-04** | RBAC | `DELETE`/`UPDATE` Bronze oleh `role_policy_analyst` ditolak PostgreSQL. |
| **TC-05** | Replikasi dan kinerja | Pipeline ulang menghasilkan KPI identik; kueri view analitik <2 detik. |

`src/utils/iso_mapper.py` memetakan variasi nama negara dan kode ISO, memberi nama wilayah, serta menyaring label agregat seperti `World` dan `EU-27`. Negara/wilayah ISO lain di luar contoh inti juga tercakup agar lookup berstandar ISO tetap memperoleh region.


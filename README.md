# EDS Nuclear Lakehouse — Siklus Hidup Armada Nuklir & Intensitas Karbon

Prototipe **Enterprise Data System (EDS)** berbasis arsitektur **Medallion Lakehouse (Bronze → Silver → Gold)** pada PostgreSQL 16 dan dashboard analitik Streamlit/Plotly. Sistem ini mengintegrasikan inventaris pembangkit WRI, statistik reaktor IAEA RDS-2, dan data intensitas karbon listrik Ember/OWID lengkap dengan gerbang kualitas data 6 dimensi (*Data Quality*) serta kontrol akses **RBAC**.

> **Dataset siap pakai:** Seluruh dataset mentah (CSV WRI, CSV OWID/Ember, dan 3 PDF IAEA RDS-2 edisi 2023–2025) sudah tersedia di `data/raw/`. Anda tidak perlu mengunduh data secara terpisah.

---

## Daftar Isi

- [1. Prasyarat Sistem](#1-prasyarat-sistem)
- [2. Panduan Setup Lengkap (Zero-Error)](#2-panduan-setup-lengkap-zero-error)
  - [Langkah 1 — Clone Repositori](#langkah-1--clone-repositori)
  - [Langkah 2 — Buat Virtual Environment & Install Dependensi](#langkah-2--buat-virtual-environment--install-dependensi)
  - [Langkah 3 — Salin & Konfigurasi `.env`](#langkah-3--salin--konfigurasi-env)
  - [Langkah 4 — Pastikan Layanan PostgreSQL Aktif](#langkah-4--pastikan-layanan-postgresql-aktif)
  - [Langkah 5 — Inisialisasi Database, Skema, & RBAC](#langkah-5--inisialisasi-database-skema--rbac)
  - [Langkah 6 — Jalankan Pipeline ETL](#langkah-6--jalankan-pipeline-etl)
  - [Langkah 7 — Jalankan Dashboard Streamlit](#langkah-7--jalankan-dashboard-streamlit)
  - [Langkah 8 — (Opsional) Jalankan Integration Test (`pytest`)](#langkah-8--opsional-jalankan-integration-test-pytest)
- [3. Troubleshooting Error Umum](#3-troubleshooting-error-umum)
- [4. Ringkasan Arsitektur, Data Quality & RBAC](#4-ringkasan-arsitektur-data-quality--rbac)
- [5. Struktur Proyek & Dokumentasi](#5-struktur-proyek--dokumentasi)

---

## 1. Prasyarat Sistem

Pastikan perangkat Anda sudah memiliki perangkat lunak berikut sebelum memulai:

| Komponen | Versi Minimal | Cara Cek |
| --- | --- | --- |
| **Git** | Terbaru | `git --version` |
| **Python** | **3.11+** | `python --version` |
| **PostgreSQL** | **16** (atau 15+) | `psql --version` atau buka **pgAdmin 4** |

> **Catatan Windows:** Saat menginstal Python, centang **"Add python.exe to PATH"**. Saat menginstal PostgreSQL, catat **password akun superuser `postgres`** dan **port** (default: `5432`).

---

## 2. Panduan Setup Lengkap (Zero-Error)

Urutan eksekusi wajib agar tidak terjadi error:

```text
Clone Repo → Virtual Env & Pip → Setup .env → PostgreSQL Aktif → init_db → run_pipeline → Streamlit → (Opsional) pytest
```

### Langkah 1 — Clone Repositori

Buka terminal (**PowerShell** di Windows atau **Terminal** di macOS/Linux), lalu jalankan:

```bash
git clone https://github.com/Kanzen7/eds-nuclear-lakehouse.git
cd eds-nuclear-lakehouse
```

### Langkah 2 — Buat Virtual Environment & Install Dependensi

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

**macOS / Linux (Bash/Zsh):**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

**Tanda berhasil:** Prompt terminal menampilkan prefix `(.venv)` dan `pip install` selesai tanpa error merah.

---

### Langkah 3 — Salin & Konfigurasi `.env`

Salin template `.env.example` menjadi `.env` di root proyek:

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**

```bash
cp .env.example .env
```

Buka file `.env` menggunakan editor teks/IDE Anda. Berikut panduan lengkap setiap variabel — **mana yang wajib diubah** dan **mana yang boleh dibiarkan default**:

| Variabel `.env` | Nilai Default | Status | Keterangan & Yang Harus Diisi |
| --- | --- | --- | --- |
| `DB_HOST` | `localhost` | Default | Biarkan `localhost` jika PostgreSQL berjalan di komputer lokal. |
| `DB_PORT` | `5432` | Cek | Biarkan `5432`, atau ubah sesuai port PostgreSQL Anda (mis. `5433`). |
| `DB_NAME` | `eds_nuclear_lakehouse` | Default | Nama database utama. **Otomatis dibuat** oleh `init_db` jika belum ada. |
| `RAW_DATA_DIR` | `data/raw` | Default | Lokasi dataset mentah CSV/PDF. Biarkan `data/raw`. |
| `EDS_TEST_DB_NAME` | `eds_nuclear_lakehouse_test` | Default | Nama DB khusus `pytest`. **Wajib mengandung kata `test`**. |
| `DB_ADMIN_USER` | `postgres` | **Wajib Sesuai DB** | Akun superuser PostgreSQL lokal (umumnya `postgres`). |
| `DB_ADMIN_PASSWORD` | `change-me-dba` | **WAJIB DIUBAH** | Isi dengan **password superuser `postgres` lokal Anda**. |
| `DB_USER` | `eds_data_engineer` | Default | Login ETL (role `role_data_engineer`). Otomatis dibuat oleh `init_db`. |
| `DB_PASSWORD` | `change-me-data-engineer` | **Ubah Password** | Isi password bebas untuk akun ETL (akan disinkronkan otomatis ke PostgreSQL). |
| `POLICY_ANALYST_DB_USER` | `eds_policy_analyst` | Default | Login Dashboard read-only (role `role_policy_analyst`). Otomatis dibuat oleh `init_db`. |
| `POLICY_ANALYST_DB_PASSWORD` | `change-me-policy-analyst` | **Ubah Password** | Isi password bebas untuk akun analis/dashboard. |
| `EXEC_DB_USER` | `eds_executive` | Default | Login eksekutif read-only (role `role_executive`). Otomatis dibuat oleh `init_db`. |
| `EXEC_DB_PASSWORD` | `change-me-executive` | **Ubah Password** | Isi password bebas untuk akun eksekutif. |

**Contoh isi `.env` yang valid (siap pakai setelah menyesuaikan password `postgres` lokal Anda):**

```dotenv
DB_HOST=localhost
DB_PORT=5432
DB_NAME=eds_nuclear_lakehouse
RAW_DATA_DIR=data/raw

EDS_TEST_DB_NAME=eds_nuclear_lakehouse_test

DB_ADMIN_USER=postgres
DB_ADMIN_PASSWORD=password_postgres_lokal_anda

DB_USER=eds_data_engineer
DB_PASSWORD=eds_engineer_local_123

POLICY_ANALYST_DB_USER=eds_policy_analyst
POLICY_ANALYST_DB_PASSWORD=eds_analyst_local_123

EXEC_DB_USER=eds_executive
EXEC_DB_PASSWORD=eds_exec_local_123
```

> **Penting:**
> - Jangan pernah meng-commit file `.env` ke Git (file ini sudah masuk `.gitignore`).
> - Hindari karakter `#` atau spasi pada password di `.env` agar tidak terpotong sebagai komentar, atau bungkus nilai dengan tanda kutip ganda (`"..."`).
> - Anda **tidak perlu** membuat database `eds_nuclear_lakehouse` maupun ketiga user aplikasi secara manual — **Langkah 5** akan membuat dan menyinkronkannya secara otomatis.

---

### Langkah 4 — Pastikan Layanan PostgreSQL Aktif

Sebelum menjalankan skrip database, pastikan service PostgreSQL sedang berjalan:

- **Windows:** Buka **Services** (`Win + R` → ketik `services.msc`) → pastikan `postgresql-x64-16` berstatus **Running** (jika belum, klik kanan → **Start**).
- **macOS (Homebrew):** `brew services start postgresql@16`
- **Linux (Ubuntu/Debian):** `sudo systemctl start postgresql`

---

### Langkah 5 — Inisialisasi Database, Skema, & RBAC

Jalankan perintah berikut dari **root folder repositori** (pastikan `.venv` aktif):

```bash
python -m src.utils.init_db
```

Perintah ini secara otomatis akan:
1. Membuat database `DB_NAME` (`eds_nuclear_lakehouse`) jika belum ada.
2. Menjalankan `sql/01_init_schemas.sql`, `sql/02_create_views.sql`, dan `sql/03_setup_governance.sql` dalam satu transaksi ACID.
3. Membuat/menyinkronkan ketiga login aplikasi (`eds_data_engineer`, `eds_policy_analyst`, `eds_executive`) beserta password dari `.env` dan memberikan keanggotaan role RBAC masing-masing.

**Output tanda berhasil:**

```text
Database dibuat: eds_nuclear_lakehouse   # (muncul saat pertama kali saja)
Selesai: sql\01_init_schemas.sql
Selesai: sql\02_create_views.sql
Selesai: sql\03_setup_governance.sql
Inisialisasi PostgreSQL EDS selesai.
```

> **Ingin reset total database dari nol?** Jalankan `python -m src.utils.init_db --reset` untuk menghapus dan membangun ulang skema `gold`, `silver`, dan `bronze` secara bersih.

---

### Langkah 6 — Jalankan Pipeline ETL

Muat seluruh data dari `data/raw/` melalui tahapan **Bronze → Silver (DQ Gate) → Gold → Verify Views**:

```bash
python run_pipeline.py
```

- Proses ekstraksi 3 PDF IAEA (`pdfplumber`) dan 2 file CSV besar membutuhkan waktu sekitar **30–90 detik** tergantung spesifikasi CPU.
- Log berformat JSON tampil di terminal sekaligus tersimpan di `logs/pipeline_YYYYMMDD.log`.

**Tanda berhasil:** Baris log terakhir memuat `"event": "pipeline_completed"` dan `"status": "SUCCESS"` beserta jumlah baris `bronze`, `silver`, `gold`, dan `view_counts`.

---

### Langkah 7 — Jalankan Dashboard Streamlit

Jalankan aplikasi dashboard dari root folder repositori:

```bash
streamlit run src/dashboard/app.py
```

**Tanda berhasil:** Terminal menampilkan URL lokal dan browser otomatis terbuka pada:

```text
Local URL: http://localhost:8501
```

Dashboard terkoneksi menggunakan akun read-only **`eds_policy_analyst`** (`role_policy_analyst`), sehingga langsung menegakkan prinsip *Least Privilege* PostgreSQL (termasuk pada tombol uji keamanan RBAC di halaman **Audit Data & RBAC**).

---

### Langkah 8 — (Opsional) Jalankan Integration Test (`pytest`)

Suite pengujian (`tests/test_eds_validation.py`, TC-01 s.d. TC-05) menggunakan database terpisah (`EDS_TEST_DB_NAME`) agar data kerja utama tidak terganggu. Berbeda dengan `init_db`, database test ini **harus dibuat terlebih dahulu** sebelum menjalankan `pytest`.

**Cara A — Menggunakan `psql`:**

```bash
psql -U postgres -c "CREATE DATABASE eds_nuclear_lakehouse_test;"
```

**Cara B — Tanpa `psql` (cukup pakai Python dari `.venv`, cocok jika `psql` belum ada di PATH Windows):**

```bash
python -c "import os; from dotenv import load_dotenv; from src.utils.init_db import _ensure_database_exists; load_dotenv(); os.environ['DB_NAME']=os.environ['EDS_TEST_DB_NAME']; _ensure_database_exists(); print('Database test siap:', os.environ['DB_NAME'])"
```

Setelah database test dibuat, jalankan pengujian:

```bash
pytest -v
```

**Tanda berhasil:** Seluruh 6 test case (`TC-01` s.d. `TC-05`, dengan `TC-04` terbagi menjadi `update` dan `delete`) berstatus **`PASSED`**.

---

## 3. Troubleshooting Error Umum

Gunakan tabel di bawah jika menemui pesan error saat setup atau menjalankan aplikasi:

| Pesan Error | Penyebab | Cara Mengatasi |
| --- | --- | --- |
| `Activate.ps1 cannot be loaded because running scripts is disabled on this system` | Kebijakan eksekusi skrip PowerShell di Windows masih dibatasi. | Jalankan sekali di PowerShell:<br>`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`<br>lalu ulangi `.\.venv\Scripts\Activate.ps1`. |
| `psycopg2.OperationalError: connection to server at "localhost", port 5432 failed` | Layanan PostgreSQL belum aktif atau port di `.env` tidak cocok. | 1. Jalankan service PostgreSQL (lihat Langkah 4).<br>2. Pastikan `DB_PORT` di `.env` sesuai port instalasi PostgreSQL Anda. |
| `FATAL: password authentication failed for user "postgres"` | `DB_ADMIN_PASSWORD` di `.env` tidak sesuai dengan password superuser PostgreSQL lokal. | Periksa dan perbaiki `DB_ADMIN_PASSWORD` di `.env`, lalu ulangi `python -m src.utils.init_db`. |
| `FATAL: password authentication failed for user "eds_data_engineer"` *(atau `eds_policy_analyst`)* | Akun login RBAC belum di-provision atau password di `.env` diubah setelah `init_db`. | Jalankan ulang `python -m src.utils.init_db` agar password login di PostgreSQL disinkronkan ulang dengan `.env`. |
| `ValueError: Variabel konfigurasi database belum diisi: ...` | File `.env` belum disalin dari `.env.example` atau ada nilai variabel yang masih kosong. | Pastikan file `.env` berada di root folder proyek dan semua variabel wajib terisi tanpa spasi kosong. |
| `ModuleNotFoundError: No module named 'src'` | Perintah dijalankan dari luar root folder proyek atau tanpa `.venv`. | Pindah ke root folder `eds-nuclear-lakehouse`, aktifkan `.venv`, lalu jalankan perintah dari root (mis. `python -m src.utils.init_db`). |
| `FATAL: database "eds_nuclear_lakehouse_test" does not exist` | Database test belum dibuat sebelum menjalankan `pytest`. | Buat database test sesuai [Langkah 8](#langkah-8--opsional-jalankan-integration-test-pytest), lalu jalankan ulang `pytest -v`. |
| `Failed: Perlindungan data: EDS_TEST_DB_NAME harus mengandung kata 'test'` | Nilai `EDS_TEST_DB_NAME` di `.env` tidak memuat kata `test` (proteksi agar DB utama tidak tertimpa). | Pastikan `EDS_TEST_DB_NAME=eds_nuclear_lakehouse_test` (mengandung kata `test`). |
| `psql: command not found` / `psql is not recognized` | Folder `bin` PostgreSQL belum terdaftar di `PATH` sistem. | Gunakan **Cara B (Python)** pada Langkah 8, atau tambahkan `C:\Program Files\PostgreSQL\16\bin` ke *Environment Variables → Path* di Windows. |
| `permission denied for schema bronze` *(SQLSTATE `42501`)* | **Perilaku normal RBAC** jika muncul saat pengujian/kueri memakai `eds_policy_analyst` atau `eds_executive`. Jika muncul saat ETL, berarti `init_db` belum dijalankan. | Tidak perlu diubah untuk dashboard/analis (membuktikan RBAC aktif). Untuk ETL, pastikan `run_pipeline.py` memakai `DB_USER` (`eds_data_engineer`) dan jalankan `python -m src.utils.init_db`. |
| `Bronze raw data is immutable: bronze.raw_* rejects UPDATE/DELETE/TRUNCATE` *(SQLSTATE `55000`)* | Trigger proteksi *append-only* pada skema `bronze` sengaja menolak mutasi data mentah. | Untuk koreksi data, jalankan `python run_pipeline.py` (masuk sebagai batch baru). Untuk reset bersih total, jalankan `python -m src.utils.init_db --reset`. |
| `ZoneInfoNotFoundError: No time zone found with key Asia/Bangkok` | Paket data zona waktu IANA (`tzdata`) belum terpasang di Python Windows. | Jalankan `python -m pip install tzdata` di dalam `.venv`, lalu ulangi `python run_pipeline.py`. |
| `Port 8501 is already in use` | Port default Streamlit sedang dipakai proses lain. | Jalankan pada port lain:<br>`streamlit run src/dashboard/app.py --server.port 8502` |
| Dashboard tampil kosong / *"Belum ada audit pipeline"* | Migrasi sudah jalan, tetapi pipeline ETL belum pernah dieksekusi. | Jalankan `python run_pipeline.py`, lalu refresh halaman dashboard di browser. |

---

## 4. Ringkasan Arsitektur, Data Quality & RBAC

### Arsitektur Medallion Lakehouse (PostgreSQL 16)

| Zona | Skema | Objek & Peran Utama |
| --- | --- | --- |
| **Bronze** | `bronze` | Data mentah *append-only* (`raw_wri_plants`, `raw_iaea_reactors`, `raw_ember_emissions`) dengan trigger penolak `UPDATE`/`DELETE`/`TRUNCATE` serta metadata *lineage* (`batch_id`, `source_file`, `ingested_at`). |
| **Silver** | `silver` | Standardisasi ISO-3, konversi MW → GW(e), imputasi tahun komisioning (`is_year_imputed`), staging bersih (`stg_nuclear_plants`, `stg_nuclear_fleet`, `stg_carbon_mix`), serta audit (`audit_dq_log`, `dq_quarantine_log`). |
| **Gold** | `gold` | *Star schema* analitik (`dim_country`, `dim_reactor_type`, `dim_time`, `dim_plant`, `fact_nuclear_fleet_status`, `fact_country_carbon_mix`) dan view analitik (`vw_fleet_carbon_analytics`, `vw_reactor_aging_by_type`, `vw_data_lineage_summary`) dengan pemuatan *UPSERT* idempoten. |

### Profil Sumber Data Hybrid (`data/raw/`)

- **DS-01 — WRI GPPD v1.3.0 (CSV):** Inventaris pembangkit global (`global_power_plant_database.csv`); menyaring pembangkit nuklir, mengonversi kapasitas `MW / 1000.0` ke `GW(e)`, dan menandai imputasi `commissioning_year`.
- **DS-02 — IAEA RDS-2 2023–2025 (PDF):** Ekstraksi tabel PDF dengan `pdfplumber`; mendeteksi dan mengarantina anomali cetak fisik `1,164.00 GW(e)` pada kelompok usia `>40` tahun.
- **DS-03 — Ember & OWID Energy Data (CSV):** Bauran energi dan intensitas karbon negara (`owid-energy-data.csv`); menyaring entitas agregat regional seperti `World` dan `EU-27`.

### Gerbang Kualitas Data (6 Dimensi DQ)

| Kode | Dimensi | Aturan Utama | Target |
| --- | --- | --- | ---: |
| **DQ-01** | Completeness | Kunci wajib (`country_iso3`, `vintage_year`, `capacity_gwe`) non-NULL; catat imputasi `commissioning_year`. | 100% |
| **DQ-02** | Accuracy | Deviasi total kapasitas PDF IAEA terhadap acuan global `377.10 GW(e)` maksimal `0,50%`. | 99,50% |
| **DQ-03** | Consistency | Normalisasi kode negara ISO-3 & satuan GW(e); kode tak dikenal dikarantina. | 100% |
| **DQ-04** | Uniqueness | Keunikan `gppd_idnr` & `(country_iso3, reactor_code, vintage_year)` dengan deduplikasi deterministik. | 100% |
| **DQ-05** | Validity | Validasi bauran `0–100%` dan batas fisik kapasitas; mengarantina anomali `1,164.00 GW(e)`. | 100% |
| **DQ-06** | Timeliness | Validasi `vintage_year` (2023–2025) dan stempel waktu eksekusi ETL. | 100% |

### Hak Akses RBAC PostgreSQL

| Role Grup | Login Default (`.env`) | Hak Akses |
| --- | --- | --- |
| `role_data_engineer` | `eds_data_engineer` | Akses penuh pada `bronze`, `silver`, dan `gold` (khusus ETL). |
| `role_policy_analyst` | `eds_policy_analyst` | Tanpa akses `bronze`; *read-only* (`SELECT`) pada `silver` dan `gold` (dipakai dashboard). |
| `role_executive` | `eds_executive` | Tanpa akses `bronze`; *read-only* pada `gold` dan `silver.audit_dq_log`. |

---

## 5. Struktur Proyek & Dokumentasi

```text
eds-nuclear-lakehouse/
├── data/raw/          # Dataset mentah CSV & PDF (WRI, OWID/Ember, IAEA RDS-2)
├── docs/              # Spesifikasi teknis proyek
├── logs/              # Log eksekusi pipeline berformat JSON (pipeline_YYYYMMDD.log)
├── sql/               # 01_init_schemas.sql, 02_create_views.sql, 03_setup_governance.sql
├── src/
│   ├── dashboard/     # Aplikasi Streamlit & Plotly (app.py)
│   ├── etl/           # extract_bronze.py, transform_silver.py, load_gold.py
│   └── utils/         # db.py, init_db.py, iso_mapper.py, sample_seed.py
├── tests/             # Integration test PostgreSQL TC-01 s.d. TC-05
├── .env.example       # Template konfigurasi koneksi & kredensial RBAC
├── requirements.txt   # Daftar dependensi Python
└── run_pipeline.py    # Orkestrator pipeline end-to-end
```

### Dokumen Referensi (`docs/`)

- [docs/01_system_architecture_and_requirements.md](docs/01_system_architecture_and_requirements.md) — Arsitektur sistem, kebutuhan fungsional, dan profil sumber data.
- [docs/02_data_modeling_dq_and_governance.md](docs/02_data_modeling_dq_and_governance.md) — Pemodelan data Medallion, 6 dimensi DQ, dan tata kelola RBAC.
- [docs/03_dashboard_and_testing_spec.md](docs/03_dashboard_and_testing_spec.md) — Spesifikasi view analitik, modul dashboard, dan skenario uji TC-01 s.d. TC-05.
- [docs/04_ui_ux_design_system.md](docs/04_ui_ux_design_system.md) — Sistem desain antarmuka dashboard.

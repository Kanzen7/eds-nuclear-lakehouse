# 04. Sistem Desain UI/UX & Standar Visualisasi (Design Lock-In)

Dokumen ini mengikat seluruh implementasi antarmuka Streamlit (`src/dashboard/app.py`) dan konfigurasi tema (`.streamlit/config.toml`). AI Coding Agent **wajib** mematuhi seluruh token desain, aturan kontras, dan standar grafik di bawah ini dan **dilarang** menyimpang ke gaya dekoratif generik.

---

## 1. Filosofi Visual: "Editorial Grid Intelligence"
- **Referensi Gaya:** Jurnalisme data ketenagalistrikan dan riset kebijakan energi (*Our World in Data*, *Ember Energy*, *BloombergNEF*).
- **Prinsip Utama:**
  1. **Zero Decoration:** Dilarang keras menggunakan emoji pada judul, nama tab, label KPI, tombol, maupun subheader. Gunakan penomoran terstruktur (`01`, `02`, `03`, `04`) dan garis pemisah tipis (`1px`).
  2. **Flat & Crisp:** Kartu menggunakan latar putih bersih dengan garis tepi tipis `1px` tanpa `box-shadow` tebal atau gradasi mencolok.
  3. **High-Contrast Legibility:** Seluruh teks pada halaman utama maupun *sidebar* wajib memiliki rasio kontras tinggi di atas latar terang (`#0F172A` atau `#334155`).
  4. **Tabular Precision:** Seluruh angka metrik, kode negara (`ISO-3`), satuan kapasitas (`GW(e)`), dan intensitas emisi (`gCO2/kWh`) wajib menggunakan huruf monospace agar sejajar secara vertikal.

---

## 2. Konfigurasi Tema Streamlit (`.streamlit/config.toml`)
File `.streamlit/config.toml` wajib dikunci dengan nilai berikut:

```toml
[theme]
base = "light"
primaryColor = "#0369A1"
backgroundColor = "#F8FAFC"
secondaryBackgroundColor = "#F1F5F9"
textColor = "#0F172A"
font = "sans serif"
```

---

## 3. Design Tokens (Palet Warna & Tipografi)

### 3.1 Token Warna Permukaan & Teks (UI Tokens)
| Token | Kode Hex | Penggunaan Wajib |
| :--- | :--- | :--- |
| `--bg-canvas` | `#F8FAFC` | Latar belakang utama kanvas halaman |
| `--bg-surface` | `#FFFFFF` | Latar belakang kartu KPI dan kontainer grafik |
| `--bg-sidebar` | `#F1F5F9` | Latar belakang sidebar filter global |
| `--border-subtle` | `#E2E8F0` | Garis tepi kartu, pembatas section, dan garis grid grafik |
| `--text-primary` | `#0F172A` | Judul utama, angka KPI, dan seluruh label input sidebar |
| `--text-secondary` | `#475569` | Subjudul, keterangan baca grafik, dan tab tidak aktif |
| `--accent-brand` | `#0369A1` | Indikator tab aktif, slider aktif, dan aksen utama sistem |
| `--chip-bg` | `#E2E8F0` | Latar belakang tag terpilih pada `st.multiselect` (teks `#0F172A`) |

### 3.2 Token Warna Semantik Data (Data Visualization Tokens)
Warna dalam grafik hanya boleh digunakan berdasarkan makna domain energi berikut (dilarang memakai warna acak per kategori):

| Kategori Data | Token | Kode Hex | Keterangan Visual |
| :--- | :--- | :--- | :--- |
| **Usia Reaktor < 30 Tahun / Rendah Karbon** | `--data-low-carbon` | `#0284C7` | Biru Baja (aset muda / jaringan bersih $<100\text{ gCO}_2/\text{kWh}$) |
| **Usia Reaktor 30–40 Tahun / Transisi** | `--data-aging-mid` | `#D97706` | Kuning Amber (fase evaluasi perpanjangan izin / emisi $100\text{–}450$) |
| **Usia Reaktor > 40 Tahun / Risiko Tinggi** | `--data-risk-high` | `#B91C1C` | Merah Terakota (berisiko pensiun / emisi $>450\text{ gCO}_2/\text{kWh}$) |
| **Baseline / Data Pembanding Netral** | `--data-neutral` | `#94A3B8` | Abu-abu Slate (kondisi awal sebelum simulasi / rata-rata acuan) |

### 3.3 Standar Tipografi
Impor Google Fonts berikut pada blok CSS utama:
- **Font Teks & Narasi:** `'IBM Plex Sans', -apple-system, BlinkMacSystemFont, sans-serif`
- **Font Angka & Kode (`KPI`, `ISO-3`, `GW(e)`, `gCO2/kWh`):** `'IBM Plex Mono', monospace`

| Elemen UI | Font Family | Ukuran | Ketebalan | Warna |
| :--- | :--- | :--- | :--- | :--- |
| Kicker Header | `IBM Plex Mono` | `0.75rem` (12px) | `600` (Uppercase, letter-spacing `0.08em`) | `#0369A1` |
| Judul Halaman Utama | `IBM Plex Sans` | `1.75rem` (28px) | `700` | `#0F172A` |
| Judul Section / Grafik | `IBM Plex Sans` | `1.05rem` (17px) | `600` | `#0F172A` |
| Nilai Utama Kartu KPI | `IBM Plex Mono` | `1.85rem` (30px) | `700` | `#0F172A` |
| Label Kartu KPI & Sidebar | `IBM Plex Sans` | `0.85rem` (13.5px) | `500` | `#334155` |
| Caption & Cara Baca Grafik | `IBM Plex Sans` | `0.80rem` (12.5px) | `400` | `#475569` |

---

## 4. Spesifikasi Tata Letak & Perilaku UX

### 4.1 Sidebar Filter Global
1. **Default Kosong pada Multiselect:** Filter `Negara (ISO-3)` dan `Tipe Teknologi Reaktor` wajib menggunakan `default=[]` dengan placeholder `"Semua negara (klik untuk filter)"` dan `"Semua tipe reaktor"`. List kosong `[]` diproses sebagai **tampilkan seluruh data**.
2. **Label Informatif:** Opsi negara ditampilkan dalam format `ISO3 — Nama Negara` (contoh: `USA — United States`, `FRA — France`).
3. **Kontras Widget:** CSS eksplisit wajib memaksa warna teks `#0F172A` pada seluruh label `stSidebar`, opsi radio button, nilai slider, dan teks dropdown.

### 4.2 Kartu KPI (4 Kolom Sejajar)
- Menggunakan kelas CSS `.kpi-card` dengan gaya:
  - `background: #FFFFFF; border: 1px solid #E2E8F0; border-top: 3px solid <semantic-color>; border-radius: 6px; padding: 16px 18px; box-shadow: none;`
- Keempat kartu wajib memiliki tinggi seragam dan masing-masing memuat:
  1. Label metrik atas (`#475569`)
  2. Angka utama berformat `IBM Plex Mono` (`#0F172A`)
  3. Satu baris konteks/benchmark di bagian bawah (`#475569` atau warna semantik)

### 4.3 Navigasi Tab
- Terdiri dari 4 tab tanpa emoji:
  - `01 Armada Global`
  - `02 Profil Penuaan`
  - `03 Simulator Karbon`
  - `04 Audit DQ & Lineage`

---

## 5. Standar Visualisasi Grafik (Plotly Rules)
Setiap grafik Plotly wajib melewati fungsi helper terpusat `style_plotly_chart(fig, height=420)` dengan ketentuan:
1. **Tanpa Toolbar & Judul Ganda:**
   - Render wajib memakai `config={"displayModeBar": False}`.
   - Properti `title` di dalam `fig.update_layout()` dikosongkan (`title=None`) karena judul dan subjudul penjelasan ditulis di Streamlit tepat di atas grafik.
2. **Kanvas Transparan & Grid Minimalis:**
   - `paper_bgcolor="rgba(0,0,0,0)"`, `plot_bgcolor="rgba(0,0,0,0)"`.
   - Sumbu kategori tanpa garis grid (`showgrid=False`); sumbu numerik menggunakan garis tipis `gridcolor="#E2E8F0"`.
3. **Direct Data Labeling:**
   - Grafik batang horizontal wajib menampilkan nilai angka langsung di ujung batang (`textposition="outside"`) dengan margin kanan yang cukup (`margin=dict(r=60)`) agar teks tidak terpotong.
4. **Agregasi Wajib:**
   - Grafik tingkat negara wajib diagregasi terlebih dahulu (`GROUP BY country_iso3, country_name`) sebelum di-render agar tidak menghasilkan titik atau batang ganda per negara.
5. **Kesejajaran Kolom:**
   - Dua grafik yang diletakkan berdampingan dalam `st.columns(2)` wajib memiliki parameter `height` yang sama persis (`height=420`).
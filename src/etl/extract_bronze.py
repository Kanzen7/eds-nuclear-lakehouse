"""Ekstraksi CSV/PDF ke tabel raw Bronze PostgreSQL."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, timezone
import os
from pathlib import Path
import re
from typing import Any
import unicodedata
from uuid import UUID

import pandas as pd
import pdfplumber
from sqlalchemy.engine import Engine

from src.utils.db import get_engine, transaction
from src.utils.sample_seed import (
    SAMPLE_FILENAMES,
    ensure_sample_data,
    has_original_datasets,
    resolve_raw_data_dir,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_VINTAGE_YEAR = 2025
CSV_CHUNK_SIZE = 2000

_WRI_ALIASES: dict[str, tuple[str, ...]] = {
    "gppd_idnr": ("gppd_idnr", "gppd_id", "plant_id"),
    "country": ("country", "country_long", "country_name", "country_raw"),
    "name": ("name", "plant_name", "power_plant_name"),
    "capacity_mw": ("capacity_mw", "capacity", "capacity_mw_net"),
    "primary_fuel": ("primary_fuel", "primaryfuel", "fuel"),
    "commissioning_year": ("commissioning_year", "commissioningyear"),
    "latitude": ("latitude", "lat"),
    "longitude": ("longitude", "lon", "lng"),
}

_CARBON_ALIASES: dict[str, tuple[str, ...]] = {
    "iso_code": ("iso_code", "iso3", "iso3_code", "iso_3_code", "code", "country_code", "countrycode"),
    "country_raw": ("country_raw", "country", "area", "entity", "country_name", "location"),
    "vintage_year": ("vintage_year", "year", "data_year"),
    "nuclear_share_pct": (
        "nuclear_share_pct",
        "nuclear_share",
        "nuclear_share_percent",
        "nuclear_share_elec",
        "share_nuclear_electricity",
    ),
    "fossil_share_pct": (
        "fossil_share_pct",
        "fossil_share",
        "fossil_share_percent",
        "fossil_share_elec",
        "share_fossil_electricity",
    ),
    "renewable_share_pct": (
        "renewable_share_pct",
        "renewables_share_pct",
        "renewable_share",
        "renewables_share",
        "renewables_share_elec",
        "share_renewables_electricity",
    ),
    "total_generation_twh": (
        "total_generation_twh",
        "generation_twh",
        "electricity_generation_twh",
        "electricity_generation",
        "generation",
    ),
    "carbon_intensity_gco2_kwh": (
        "carbon_intensity_gco2_kwh",
        "carbon_intensity_gco2e_kwh",
        "carbon_intensity",
        "carbon_intensity_elec",
        "carbon_intensity_electricity",
        "emissions_intensity_gco2e_kwh",
        "emissions_intensity",
    ),
}

_EMBER_LONG_ALIASES: dict[str, tuple[str, ...]] = {
    "country_raw": ("area", "country", "entity", "country_raw"),
    "iso_code": ("iso_3_code", "iso_code", "country_code", "code"),
    "vintage_year": ("year", "vintage_year"),
    "category": ("category",),
    "variable": ("variable",),
    "unit": ("unit",),
    "value": ("value",),
}

_IAEA_ALIASES: dict[str, tuple[str, ...]] = {
    "country_raw": ("country_raw", "country", "member_state", "member_states"),
    "reactor_code": ("reactor_code", "reactor_type", "type", "reactor"),
    "data_vintage_year": ("data_vintage_year", "vintage_year", "year", "reference_year"),
    "operational_units": (
        "operational_units",
        "number_of_operational_units",
        "operating_units",
        "operational_reactors",
        "number_of_reactors",
    ),
    "under_construction_units": (
        "under_construction_units",
        "number_under_construction",
        "under_construction_reactors",
    ),
    "suspended_units": ("suspended_units", "suspended_reactors", "units_suspended"),
    "operational_capacity_gwe": (
        "operational_capacity_gwe",
        "operational_capacity_gw_e",
        "operational_capacity_gw",
        "net_electrical_power_gwe",
        "net_capacity_gwe",
        "capacity_gwe",
    ),
    "units_over_30_years": (
        "units_over_30_years",
        "units_30_years",
        "reactors_over_30_years",
        "number_over_30_years",
    ),
    "units_over_40_years": (
        "units_over_40_years",
        "units_40_years",
        "reactors_over_40_years",
        "number_over_40_years",
    ),
    "capacity_over_40_years_gwe": (
        "capacity_over_40_years_gwe",
        "capacity_over_40_years_gw_e",
        "capacity_over_40_years_gw",
        "capacity_over_40_gwe",
        "power_over_40_years_gwe",
    ),
}

_WRI_COLUMNS = (
    "gppd_idnr",
    "country",
    "name",
    "capacity_mw",
    "primary_fuel",
    "commissioning_year",
    "latitude",
    "longitude",
)
_CARBON_COLUMNS = (
    "iso_code",
    "country_raw",
    "vintage_year",
    "nuclear_share_pct",
    "fossil_share_pct",
    "renewable_share_pct",
    "total_generation_twh",
    "carbon_intensity_gco2_kwh",
)
_IAEA_COLUMNS = (
    "country_raw",
    "reactor_code",
    "data_vintage_year",
    "operational_units",
    "under_construction_units",
    "suspended_units",
    "operational_capacity_gwe",
    "units_over_30_years",
    "units_over_40_years",
    "capacity_over_40_years_gwe",
)
_IAEA_REQUIRED_HEADER_FIELDS = {
    "country_raw",
    "reactor_code",
    "operational_units",
    "operational_capacity_gwe",
}
_IAEA_PDF_NAME_TOKENS = ("iaea", "rds-2", "rds_2", "rds2", "rds", "reactor")
_SAMPLE_NAME_SET = {name.casefold() for name in SAMPLE_FILENAMES}


def _is_sample_file(path: Path) -> bool:
    lowered = path.name.casefold()
    return lowered in _SAMPLE_NAME_SET or lowered.startswith("sample_")


def _normalize_header(value: Any) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    normalized = normalized.casefold()
    return re.sub(r"[^a-z0-9]+", "_", normalized).strip("_")


def _resolve_columns(headers: list[Any], aliases: dict[str, tuple[str, ...]]) -> dict[str, str]:
    source_by_normalized: dict[str, str] = {}
    for header in headers:
        source_by_normalized.setdefault(_normalize_header(header), str(header))

    resolved: dict[str, str] = {}
    for target, source_aliases in aliases.items():
        for alias in source_aliases:
            source = source_by_normalized.get(_normalize_header(alias))
            if source is not None:
                resolved[target] = source
                break
    return resolved


def _read_csv_header(path: Path) -> list[str]:
    try:
        return list(pd.read_csv(path, nrows=0, encoding="utf-8-sig").columns)
    except Exception as exc:
        raise ValueError(f"Header CSV tidak dapat dibaca: {path.name}: {exc}") from exc


def _is_wri_csv(path: Path) -> bool:
    columns = _resolve_columns(_read_csv_header(path), _WRI_ALIASES)
    return "gppd_idnr" in columns and "primary_fuel" in columns


def _is_ember_long_csv(path: Path) -> bool:
    columns = _resolve_columns(_read_csv_header(path), _EMBER_LONG_ALIASES)
    required = {"country_raw", "vintage_year", "category", "variable", "unit", "value"}
    return required.issubset(columns)


def _is_carbon_csv(path: Path) -> bool:
    headers = _read_csv_header(path)
    columns = _resolve_columns(headers, _CARBON_ALIASES)
    is_wide = (
        ("country_raw" in columns or "iso_code" in columns)
        and "vintage_year" in columns
        and "carbon_intensity_gco2_kwh" in columns
    )
    if is_wide:
        return True
    long_cols = _resolve_columns(headers, _EMBER_LONG_ALIASES)
    return {"country_raw", "vintage_year", "category", "variable", "unit", "value"}.issubset(long_cols)


def _has_any_raw_files(raw_dir: Path) -> bool:
    """Kembalikan True jika direktori memiliki minimal satu berkas CSV atau PDF."""
    if not raw_dir.exists():
        return False
    return any(
        file.is_file() and file.suffix.casefold() in {".csv", ".pdf"}
        for file in raw_dir.rglob("*")
    )


def _choose_source(paths: list[Path], label: str, *, allow_samples: bool) -> Path:
    originals = [path for path in paths if not _is_sample_file(path)]
    candidates = originals if originals else (paths if allow_samples else [])
    if not candidates:
        raise FileNotFoundError(f"Berkas sumber {label} tidak ditemukan di data/raw/")
    if len(candidates) != 1:
        names = ", ".join(str(path) for path in candidates)
        raise ValueError(f"Sumber {label} ambigu; sisakan satu berkas yang sesuai: {names}")
    return candidates[0]


def _find_csv_sources(raw_dir: Path, *, allow_samples: bool) -> tuple[Path, Path]:
    csv_files = sorted(
        path for path in raw_dir.rglob("*") if path.is_file() and path.suffix.casefold() == ".csv"
    )
    wri_files = [path for path in csv_files if _is_wri_csv(path)]
    carbon_files = [path for path in csv_files if _is_carbon_csv(path)]
    return (
        _choose_source(wri_files, "DS-01 WRI GPPD", allow_samples=allow_samples),
        _choose_source(carbon_files, "DS-03 Ember/OWID", allow_samples=allow_samples),
    )


def _looks_like_iaea_pdf(path: Path) -> bool:
    """Deteksi apakah PDF merupakan publikasi IAEA RDS-2 atau tabel reaktor IAEA."""
    lowered = path.name.casefold()
    if any(token in lowered for token in _IAEA_PDF_NAME_TOKENS):
        return True
    try:
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages[:5]:
                text_upper = (page.extract_text() or "").upper()
                if "REFERENCE DATA SERIES" in text_upper or "NUCLEAR POWER REACTORS" in text_upper:
                    return True
                for table in page.extract_tables() or []:
                    if table and _find_iaea_header(table) is not None:
                        return True
    except Exception:
        return False
    return False


def _find_iaea_pdfs(raw_dir: Path, *, allow_samples: bool) -> list[Path]:
    """Temukan seluruh PDF IAEA RDS-2 asli (multi-edisi 2023–2025) atau fallback sampel."""
    pdf_files = sorted(
        path for path in raw_dir.rglob("*") if path.is_file() and path.suffix.casefold() == ".pdf"
    )
    originals = [path for path in pdf_files if not _is_sample_file(path)]
    iaea_originals = [path for path in originals if _looks_like_iaea_pdf(path)]
    if iaea_originals:
        return iaea_originals

    if not allow_samples:
        raise FileNotFoundError("Berkas sumber DS-02 IAEA RDS-2 tidak ditemukan di data/raw/")

    samples = [path for path in pdf_files if _is_sample_file(path)]
    if samples:
        return samples
    raise FileNotFoundError("Berkas sumber DS-02 IAEA RDS-2 tidak ditemukan di data/raw/")


def _find_iaea_pdf(raw_dir: Path, *, allow_samples: bool) -> Path:
    """Kompatibilitas mundur: kembalikan PDF IAEA pertama yang terdeteksi."""
    return _find_iaea_pdfs(raw_dir, allow_samples=allow_samples)[0]


def _is_missing(value: Any) -> bool:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return True
    return str(value).strip().casefold() in {"", "null", "none", "nan", "na", "n/a", "-", "—", "–"}


def _to_text(value: Any) -> str | None:
    if _is_missing(value):
        return None
    return str(value).strip()


def _to_number(value: Any, *, integer: bool = False) -> int | float | None:
    if _is_missing(value):
        return None
    text = str(value).strip().replace(",", "").replace(" ", "")
    text = re.sub(r"(?i)(gwe|gw\(e\)|gco2e?/kwh|twh|mw|%)$", "", text)
    if not re.fullmatch(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", text):
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if integer:
        return int(round(number))
    return number


def _read_source_csv(path: Path) -> pd.DataFrame:
    # Semua baris, termasuk baris kosong/kotor, dipertahankan. Nilai kosong
    # dikonversi menjadi NULL saat pemetaan kolom bertipe untuk PostgreSQL.
    return pd.read_csv(
        path,
        dtype=str,
        encoding="utf-8-sig",
        keep_default_na=False,
        na_filter=False,
        skip_blank_lines=False,
        on_bad_lines="error",
    )


def _data_vintage_from_filename(path: Path) -> int:
    matches = re.findall(r"20\d{2}", path.name)
    if matches:
        return int(matches[-1])
    return DEFAULT_DATA_VINTAGE_YEAR


def _source_file_value(path: Path, raw_dir: Path) -> str:
    """Kembalikan nama berkas fisik asli (basename) untuk kolom lineage source_file."""
    _ = raw_dir
    value = os.path.basename(str(path))
    if len(value) > 150:
        raise ValueError(f"Nama berkas sumber melebihi batas source_file VARCHAR(150): {value}")
    return value


def _map_csv_frame(
    source: pd.DataFrame,
    aliases: dict[str, tuple[str, ...]],
    target_columns: tuple[str, ...],
    *,
    integer_columns: set[str],
    numeric_columns: set[str],
) -> pd.DataFrame:
    resolved = _resolve_columns(list(source.columns), aliases)
    mapped = pd.DataFrame(index=source.index)
    for target in target_columns:
        source_column = resolved.get(target)
        values = source[source_column] if source_column is not None else pd.Series(None, index=source.index)
        if target in integer_columns:
            mapped[target] = values.map(lambda value: _to_number(value, integer=True))
        elif target in numeric_columns:
            mapped[target] = values.map(lambda value: _to_number(value))
        else:
            mapped[target] = values.map(_to_text)
    return mapped


def _pivot_ember_long_frame(source: pd.DataFrame) -> pd.DataFrame:
    """Pivot berkas Ember long-format (Area, ISO 3 code, Year, Category, Variable, Unit, Value)."""
    resolved = _resolve_columns(list(source.columns), _EMBER_LONG_ALIASES)
    col_area = resolved["country_raw"]
    col_iso = resolved.get("iso_code")
    col_year = resolved["vintage_year"]
    col_category = resolved["category"]
    col_variable = resolved["variable"]
    col_unit = resolved["unit"]
    col_value = resolved["value"]

    grouped: dict[tuple[str | None, int | None], dict[str, Any]] = {}
    for _, row in source.iterrows():
        area = _to_text(row[col_area])
        iso = _to_text(row[col_iso]) if col_iso else None
        year = _to_number(row[col_year], integer=True)
        key = (area, year)
        record = grouped.setdefault(
            key,
            {
                "iso_code": iso,
                "country_raw": area,
                "vintage_year": year,
                "nuclear_share_pct": None,
                "fossil_share_pct": None,
                "renewable_share_pct": None,
                "total_generation_twh": None,
                "carbon_intensity_gco2_kwh": None,
            },
        )
        if iso and not record["iso_code"]:
            record["iso_code"] = iso

        cat = (_to_text(row[col_category]) or "").casefold()
        var = (_to_text(row[col_variable]) or "").casefold()
        unit = (_to_text(row[col_unit]) or "").casefold()
        val = _to_number(row[col_value])
        if val is None:
            continue

        if "electricity generation" in cat and unit == "%":
            if var == "nuclear":
                record["nuclear_share_pct"] = val
            elif var == "fossil":
                record["fossil_share_pct"] = val
            elif var in {"renewables", "renewable"}:
                record["renewable_share_pct"] = val
        elif "electricity generation" in cat and var == "total generation" and "twh" in unit:
            record["total_generation_twh"] = val
        elif ("power sector emissions" in cat or "emissions" in cat) and (
            "co2 intensity" in var or "carbon intensity" in var
        ) and ("gco2" in unit or "kwh" in unit):
            record["carbon_intensity_gco2_kwh"] = val

    return pd.DataFrame(list(grouped.values()), columns=_CARBON_COLUMNS)


def _normalize_iaea_cell(value: Any) -> str:
    return _normalize_header(value)


def _find_iaea_header(table: list[list[Any]]) -> tuple[int, dict[str, int]] | None:
    for row_index, row in enumerate(table):
        normalized = [_normalize_iaea_cell(cell) for cell in row]
        resolved = _resolve_columns(normalized, _IAEA_ALIASES)
        if not _IAEA_REQUIRED_HEADER_FIELDS.issubset(resolved):
            continue
        indexes: dict[str, int] = {}
        for target, source_header in resolved.items():
            source_normalized = _normalize_header(source_header)
            indexes[target] = normalized.index(source_normalized)
        return row_index, indexes
    return None


def _extract_rotated_cell_text(chars: list[dict[str, Any]]) -> str:
    """Rekonstruksi teks tabel IAEA yang dicetak berotasi 90° CCW pada halaman potret."""
    if not chars:
        return ""
    sorted_by_x = sorted(chars, key=lambda ch: ch["x0"])
    lines: list[list[dict[str, Any]]] = []
    for ch in sorted_by_x:
        if not lines or abs(ch["x0"] - lines[-1][0]["x0"]) > 3.5:
            lines.append([ch])
        else:
            lines[-1].append(ch)

    line_texts: list[str] = []
    for line_chars in lines:
        line_chars.sort(key=lambda ch: -ch["bottom"])
        parts: list[str] = []
        prev_top: float | None = None
        for ch in line_chars:
            if prev_top is not None:
                gap = prev_top - ch["bottom"]
                char_h = max(ch["bottom"] - ch["top"], 1.0)
                if gap > max(1.2, char_h * 0.22):
                    parts.append(" ")
            parts.append(ch["text"])
            prev_top = ch["top"]
        joined = "".join(parts).strip()
        if joined:
            line_texts.append(joined)
    return " ".join(line_texts)


def _extract_rotated_tables(page: Any) -> list[list[list[str]]]:
    """Ekstrak grid tabel berotasi 90° CCW ke baris-kolom lanskap memakai bisect."""
    tables = page.find_tables() or []
    if not tables:
        return []
    page_chars = page.chars
    if not page_chars:
        return []

    sorted_chars = sorted(page_chars, key=lambda ch: (ch["x0"] + ch["x1"]) * 0.5)
    char_xs = [(ch["x0"] + ch["x1"]) * 0.5 for ch in sorted_chars]

    tables_out: list[list[list[str]]] = []
    for table in tables:
        raw_rows = table.rows
        if not raw_rows:
            continue
        num_r = len(raw_rows)
        num_c = max(len(row.cells) for row in raw_rows)
        grid: list[list[str]] = [["" for _ in range(num_c)] for _ in range(num_r)]

        for r_idx, row in enumerate(raw_rows):
            for c_idx, cell_bbox in enumerate(row.cells):
                if cell_bbox is None:
                    continue
                x0, top, x1, bottom = cell_bbox
                lo = bisect_left(char_xs, x0)
                hi = bisect_right(char_xs, x1)
                cell_chars = [
                    ch
                    for ch in sorted_chars[lo:hi]
                    if top <= (ch["top"] + ch["bottom"]) * 0.5 <= bottom
                ]
                grid[r_idx][c_idx] = _extract_rotated_cell_text(cell_chars)

        landscape_rows = [
            [grid[r_idx][c_idx] for r_idx in range(num_r - 1, -1, -1)]
            for c_idx in range(num_c)
        ]
        tables_out.append(landscape_rows)
    return tables_out


def _get_rotated_page_title(page: Any) -> str:
    left_chars = [ch for ch in page.chars if ch["x0"] < 85 and not ch.get("upright", True)]
    if left_chars:
        return _extract_rotated_cell_text(left_chars)
    txt = page.extract_text() or ""
    return " ".join(txt.splitlines()[:4])


def _parse_iaea_year_month(value: str) -> tuple[int, int] | None:
    match = re.search(r"(\d{4})\s*[-/]\s*(\d{1,2})", value or "")
    if match:
        return int(match.group(1)), int(match.group(2))
    match_year = re.search(r"(\d{4})", value or "")
    if match_year:
        return int(match_year.group(1)), 12
    return None


def _parse_iaea_mw(value: str) -> int:
    cleaned = re.sub(r"[\s,]", "", value or "")
    return int(cleaned) if re.fullmatch(r"\d+", cleaned) else 0


def _extract_rds2_publication_rows(pdf: Any, path: Path) -> list[dict[str, Any]]:
    """Ekstrak tabel unit resmi IAEA RDS-2 (Tabel 13, 14, 15) serta anomali cetak Intro."""
    vintage_year: int | None = None
    intro_over40_gwe: list[float] = []
    t13_toc_page: int | None = None
    is_rds2_publication = False

    for pg_idx in range(min(12, len(pdf.pages))):
        txt = pdf.pages[pg_idx].extract_text() or ""
        upper = txt.upper()
        if "REFERENCE DATA SERIES" in upper or "NUCLEAR POWER REACTORS" in upper:
            is_rds2_publication = True
        if vintage_year is None:
            m_yr = re.search(r"(?:31\s+December|end\s+of\s+December)\s+(20\d{2})", txt, re.I)
            if m_yr:
                vintage_year = int(m_yr.group(1))
        if t13_toc_page is None:
            m_toc = re.search(
                r"Table\s+13\.[^\n]*?\.+\s*(\d{1,3})\s*$",
                txt,
                re.I | re.M,
            )
            if m_toc:
                t13_toc_page = int(m_toc.group(1))
        for m_over40 in re.finditer(
            r"\((\d[\d\s,.]*)\s*GW\(e\)\s*,\s*\d+\s*reactors?\)\s+of\s+the\s+total.*?over\s+40\s+years",
            txt,
            re.I | re.S,
        ):
            val = float(re.sub(r"[\s,]", "", m_over40.group(1)))
            if val not in intro_over40_gwe:
                intro_over40_gwe.append(val)

    if not is_rds2_publication:
        return []

    records: dict[int, list[dict[str, Any]]] = {13: [], 14: [], 15: []}
    last_country: dict[int, str] = {13: "", 14: "", 15: ""}
    last_cols: dict[int, dict[str, int]] = {}

    # Lompat mendekati halaman Tabel 13 bila daftar isi ditemukan agar parsing cepat.
    start_idx = max(12, t13_toc_page + 1) if t13_toc_page is not None else 12
    for pg_idx in range(start_idx, len(pdf.pages)):
        page = pdf.pages[pg_idx]
        title_upper = _get_rotated_page_title(page).upper()
        which: int | None = None
        if re.search(r"\bTABLE\s+13\.", title_upper):
            which = 13
        elif re.search(r"\bTABLE\s+14\.", title_upper):
            which = 14
        elif re.search(r"\bTABLE\s+15\.", title_upper):
            which = 15
        elif re.search(r"\bTABLE\s+16\.", title_upper):
            break
        else:
            continue

        if vintage_year is None:
            m_title_year = re.search(r"31\s+DEC\.?\s+(20\d{2})", title_upper)
            if m_title_year:
                vintage_year = int(m_title_year.group(1))

        for rows in _extract_rotated_tables(page):
            if not rows:
                continue
            hdr0 = [cell.casefold() for cell in rows[0]]
            has_header = any("country" in cell for cell in hdr0) and any("type" in cell for cell in hdr0)
            if has_header and len(rows) >= 2:
                hdr1 = [cell.casefold() for cell in rows[1]]
                combined = [f"{a} {b}".strip() for a, b in zip(hdr0, hdr1)]
                cols = {
                    "country": next((i for i, h in enumerate(combined) if "country" in h), 0),
                    "type": next((i for i, h in enumerate(combined) if "type" in h), 3),
                    "net": next((i for i, h in enumerate(combined) if "net" in h), 7),
                    "grid": next((i for i, h in enumerate(combined) if "grid" in h), 11),
                }
                last_cols[which] = cols
                data_rows = rows[2:]
            else:
                cols = last_cols.get(which)
                if cols is None:
                    continue
                data_rows = rows

            for row in data_rows:
                if len(row) <= max(cols["type"], cols["net"]):
                    continue
                country_cell = row[cols["country"]].strip()
                reactor_type = row[cols["type"]].strip().upper()
                net_mw = _parse_iaea_mw(row[cols["net"]].strip())
                grid_text = row[cols["grid"]].strip() if cols["grid"] < len(row) else ""

                if country_cell.upper().startswith(("TOTAL", "NOTE")):
                    continue
                if country_cell:
                    last_country[which] = country_cell
                else:
                    country_cell = last_country[which]

                if not country_cell or not re.fullmatch(r"[A-Z]{2,10}", reactor_type):
                    continue

                records[which].append(
                    {
                        "country_raw": country_cell,
                        "reactor_code": reactor_type,
                        "net_mw": net_mw,
                        "grid": grid_text,
                    }
                )

    if not any(records.values()):
        return []

    resolved_year = vintage_year or _data_vintage_from_filename(path)
    aggregated: dict[tuple[str, str], dict[str, Any]] = {}

    def _bucket(country_raw: str, reactor_code: str) -> dict[str, Any]:
        return aggregated.setdefault(
            (country_raw, reactor_code),
            {
                "country_raw": country_raw,
                "reactor_code": reactor_code,
                "data_vintage_year": resolved_year,
                "operational_units": 0,
                "under_construction_units": 0,
                "suspended_units": 0,
                "operational_mw": 0,
                "units_over_30_years": 0,
                "units_over_40_years": 0,
                "over_40_mw": 0,
            },
        )

    for rec in records[14]:
        bucket = _bucket(rec["country_raw"], rec["reactor_code"])
        bucket["operational_units"] += 1
        bucket["operational_mw"] += rec["net_mw"]
        ym = _parse_iaea_year_month(rec["grid"])
        if ym is not None:
            conn_year, conn_month = ym
            age_months = (resolved_year - conn_year) * 12 + (12 - conn_month)
            if age_months >= 30 * 12:
                bucket["units_over_30_years"] += 1
            if age_months >= 40 * 12:
                bucket["units_over_40_years"] += 1
                bucket["over_40_mw"] += rec["net_mw"]

    for rec in records[13]:
        bucket = _bucket(rec["country_raw"], rec["reactor_code"])
        bucket["under_construction_units"] += 1

    for rec in records[15]:
        bucket = _bucket(rec["country_raw"], rec["reactor_code"])
        bucket["suspended_units"] += 1

    extracted: list[dict[str, Any]] = []
    total_operational_gwe = 0.0
    for (_, _), bucket in sorted(aggregated.items()):
        op_gwe = round(bucket["operational_mw"] / 1000.0, 4)
        over40_gwe = round(bucket["over_40_mw"] / 1000.0, 4)
        total_operational_gwe += op_gwe
        extracted.append(
            {
                "country_raw": bucket["country_raw"],
                "reactor_code": bucket["reactor_code"],
                "data_vintage_year": bucket["data_vintage_year"],
                "operational_units": bucket["operational_units"],
                "under_construction_units": bucket["under_construction_units"],
                "suspended_units": bucket["suspended_units"],
                "operational_capacity_gwe": op_gwe,
                "units_over_30_years": bucket["units_over_30_years"],
                "units_over_40_years": bucket["units_over_40_years"],
                "capacity_over_40_years_gwe": over40_gwe,
            }
        )

    # Catat anomali cetak resmi dari pengantar publikasi RDS-2 bila kapasitas
    # kelompok usia >40 tahun yang tercetak melampaui total kapasitas operasi dunia
    # (misalnya 1.164 GW(e) pada edisi RDS-2/46) agar masuk Bronze dan dikarantina DQ-05.
    for reported_over40_gwe in intro_over40_gwe:
        if total_operational_gwe > 0 and reported_over40_gwe > total_operational_gwe:
            extracted.append(
                {
                    "country_raw": "World",
                    "reactor_code": "TOTAL",
                    "data_vintage_year": resolved_year,
                    "operational_units": 0,
                    "under_construction_units": 0,
                    "suspended_units": 0,
                    "operational_capacity_gwe": 0.0,
                    "units_over_30_years": 0,
                    "units_over_40_years": 0,
                    "capacity_over_40_years_gwe": round(reported_over40_gwe, 4),
                }
            )

    return extracted


def _extract_iaea_rows(path: Path) -> list[dict[str, Any]]:
    extracted: list[dict[str, Any]] = []
    recognized_tables = 0
    fallback_year = _data_vintage_from_filename(path)

    with pdfplumber.open(path) as pdf:
        # 1. Coba publikasi resmi IAEA RDS-2 terlebih dahulu agar PDF 100+ halaman
        #    tidak perlu dipindai penuh dengan extract_tables() standar.
        rds2_rows = _extract_rds2_publication_rows(pdf, path)
        if rds2_rows:
            return rds2_rows

        # 2. Format tabel ringkas non-rotasi (sampel demo atau tabel ringkas langsung).
        for page in pdf.pages:
            for table in page.extract_tables() or []:
                if not table:
                    continue
                header_result = _find_iaea_header(table)
                if header_result is None:
                    continue
                header_row, indexes = header_result
                recognized_tables += 1

                for row in table[header_row + 1 :]:
                    if not row or all(_is_missing(cell) for cell in row):
                        continue
                    normalized_row = [_normalize_iaea_cell(cell) for cell in row]
                    if _IAEA_REQUIRED_HEADER_FIELDS.issubset(
                        _resolve_columns(normalized_row, _IAEA_ALIASES)
                    ):
                        # Header berulang karena page break, bukan data.
                        continue

                    raw_record: dict[str, Any] = {}
                    for target, index in indexes.items():
                        raw_record[target] = row[index] if index < len(row) else None

                    mapped: dict[str, Any] = {}
                    for target in _IAEA_COLUMNS:
                        value = raw_record.get(target)
                        if target in {
                            "operational_units",
                            "under_construction_units",
                            "suspended_units",
                            "units_over_30_years",
                            "units_over_40_years",
                            "data_vintage_year",
                        }:
                            mapped[target] = _to_number(value, integer=True)
                        elif target in {"operational_capacity_gwe", "capacity_over_40_years_gwe"}:
                            mapped[target] = _to_number(value)
                        else:
                            mapped[target] = _to_text(value)
                    if mapped.get("data_vintage_year") is None:
                        mapped["data_vintage_year"] = fallback_year
                    extracted.append(mapped)

        if recognized_tables > 0:
            return extracted

    raise ValueError(
        f"Tidak ditemukan tabel reaktor IAEA yang cocok di {path.name}; "
        "header negara, tipe reaktor, unit operasi, dan kapasitas diperlukan."
    )


def _append_frame(
    connection: Any,
    table_name: str,
    frame: pd.DataFrame,
) -> int:
    if frame.empty:
        return 0
    frame.to_sql(
        name=table_name,
        con=connection,
        schema="bronze",
        if_exists="append",
        index=False,
        chunksize=CSV_CHUNK_SIZE,
        method="multi",
    )
    return len(frame)


def extract_bronze(
    batch_id: UUID | str,
    *,
    data_dir: str | Path | None = None,
    engine: Engine | None = None,
) -> dict[str, int | str]:
    """Muat DS-01/DS-02/DS-03 ke Bronze dalam satu transaksi.

    Jika di ``data/raw`` belum ada CSV/PDF sama sekali, berkas demo dibuat
    otomatis. Selama dataset riil tersedia, ``sample_seed`` tidak dipanggil.
    CSV tidak difilter berdasarkan nilai bisnis; nilai kosong atau tidak dapat
    dikonversi tetap menjadi baris Bronze.
    """
    try:
        batch_id_value = str(UUID(str(batch_id)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("batch_id harus berupa UUID yang valid") from exc

    raw_dir = resolve_raw_data_dir(data_dir)
    if not _has_any_raw_files(raw_dir):
        ensure_sample_data(raw_dir)

    allow_samples = not has_original_datasets(raw_dir)
    wri_path, carbon_path = _find_csv_sources(raw_dir, allow_samples=allow_samples)
    iaea_paths = _find_iaea_pdfs(raw_dir, allow_samples=allow_samples)
    source_timestamp = datetime.now(timezone.utc)

    wri_source = _read_source_csv(wri_path)
    wri_frame = _map_csv_frame(
        wri_source,
        _WRI_ALIASES,
        _WRI_COLUMNS,
        integer_columns={"commissioning_year"},
        numeric_columns={"capacity_mw", "latitude", "longitude"},
    )
    wri_frame["batch_id"] = batch_id_value
    wri_frame["source_file"] = _source_file_value(wri_path, raw_dir)
    wri_frame["data_vintage_year"] = _data_vintage_from_filename(wri_path)
    wri_frame["ingested_at"] = source_timestamp

    carbon_source = _read_source_csv(carbon_path)
    if _is_ember_long_csv(carbon_path):
        carbon_frame = _pivot_ember_long_frame(carbon_source)
    else:
        carbon_frame = _map_csv_frame(
            carbon_source,
            _CARBON_ALIASES,
            _CARBON_COLUMNS,
            integer_columns={"vintage_year"},
            numeric_columns={
                "nuclear_share_pct",
                "fossil_share_pct",
                "renewable_share_pct",
                "total_generation_twh",
                "carbon_intensity_gco2_kwh",
            },
        )
    carbon_frame["batch_id"] = batch_id_value
    carbon_frame["source_file"] = _source_file_value(carbon_path, raw_dir)
    carbon_frame["ingested_at"] = source_timestamp

    iaea_frames: list[pd.DataFrame] = []
    for iaea_path in iaea_paths:
        iaea_rows = _extract_iaea_rows(iaea_path)
        frame = pd.DataFrame(iaea_rows, columns=_IAEA_COLUMNS)
        frame["batch_id"] = batch_id_value
        frame["source_file"] = _source_file_value(iaea_path, raw_dir)
        frame["ingested_at"] = source_timestamp
        iaea_frames.append(frame)
    iaea_frame = (
        pd.concat(iaea_frames, ignore_index=True)
        if iaea_frames
        else pd.DataFrame(columns=[*_IAEA_COLUMNS, "batch_id", "source_file", "ingested_at"])
    )

    owns_engine = engine is None
    active_engine = engine if engine is not None else get_engine(role="data_engineer")
    try:
        with transaction(active_engine) as connection:
            wri_rows = _append_frame(connection, "raw_wri_plants", wri_frame)
            iaea_rows_count = _append_frame(connection, "raw_iaea_reactors", iaea_frame)
            carbon_rows = _append_frame(connection, "raw_ember_emissions", carbon_frame)
    finally:
        if owns_engine:
            active_engine.dispose()

    return {
        "batch_id": batch_id_value,
        "raw_wri_plants": wri_rows,
        "raw_iaea_reactors": iaea_rows_count,
        "raw_ember_emissions": carbon_rows,
    }

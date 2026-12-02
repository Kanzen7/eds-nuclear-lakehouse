"""Membuat sumber demo sintetis jika data asli belum tersedia."""

from __future__ import annotations

import csv
import os
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_FILENAMES = (
    "sample_wri_gppd_v1_3_0.csv",
    "sample_ember_carbon_2025.csv",
    "sample_iaea_rds2_2026.pdf",
)

_COUNTRIES: dict[str, dict[str, Any]] = {
    "USA": {"name": "United States of America", "lat": 37.1, "lon": -96.7},
    "FRA": {"name": "France", "lat": 46.2, "lon": 2.2},
    "CHN": {"name": "China", "lat": 35.9, "lon": 104.2},
    "RUS": {"name": "Russian Federation", "lat": 61.5, "lon": 105.3},
    "KOR": {"name": "Korea, Republic of", "lat": 36.3, "lon": 127.8},
    "DEU": {"name": "Germany", "lat": 51.2, "lon": 10.4},
    "FIN": {"name": "Finland", "lat": 64.5, "lon": 26.0},
    "GBR": {"name": "United Kingdom", "lat": 54.0, "lon": -2.5},
    "IND": {"name": "India", "lat": 22.6, "lon": 79.0},
    "NOR": {"name": "Norway", "lat": 61.0, "lon": 8.5},
    "POL": {"name": "Poland", "lat": 52.0, "lon": 19.1},
    "ZAF": {"name": "South Africa", "lat": -29.0, "lon": 24.0},
}


def resolve_raw_data_dir(data_dir: str | Path | None = None) -> Path:
    """Tentukan direktori Bronze mentah dari argumen atau ``RAW_DATA_DIR``."""
    configured = data_dir if data_dir is not None else os.getenv("RAW_DATA_DIR")
    if configured is None:
        env_file = PROJECT_ROOT / ".env"
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                key, separator, value = line.partition("=")
                if separator and key.strip() == "RAW_DATA_DIR":
                    configured = value.split("#", 1)[0].strip().strip("\"'")
                    break
    if configured is None or not str(configured).strip():
        configured = "data/raw"
    path = Path(configured).expanduser()
    return path.resolve() if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def has_original_datasets(data_dir: str | Path | None = None) -> bool:
    """Kembalikan True jika direktori memiliki CSV/PDF non-sampel."""
    raw_dir = resolve_raw_data_dir(data_dir)
    if not raw_dir.exists():
        return False
    sample_names = {name.casefold() for name in SAMPLE_FILENAMES}
    return any(
        file.is_file()
        and file.suffix.casefold() in {".csv", ".pdf"}
        and file.name.casefold() not in sample_names
        and not file.name.casefold().startswith("sample_")
        for file in raw_dir.rglob("*")
    )


def _sample_wri_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    plant_number = 1

    # Dua unit demo per negara dengan armada nuklir. Unit kedua per negara
    # sengaja kehilangan tahun komisioning, sehingga tepat separuh baris nuklir
    # memiliki commissioning_year NULL.
    nuclear_profile = {
        "USA": (1300, 950, 1978),
        "FRA": (1450, 900, 1982),
        "CHN": (1250, 1000, 2008),
        "RUS": (1000, 800, 1986),
        "KOR": (1400, 950, 1995),
        "DEU": (1300, 850, 1984),
        "FIN": (1600, 880, 1981),
        "GBR": (1250, 900, 1987),
        "IND": (700, 540, 1992),
        "ZAF": (950, 950, 1984),
    }

    def add_plant(
        iso3: str,
        fuel: str,
        capacity_mw: int,
        commissioning_year: int | None,
        unit_label: str,
    ) -> None:
        nonlocal plant_number
        country = _COUNTRIES[iso3]
        offset = (plant_number % 7) * 0.12
        rows.append(
            {
                "gppd_idnr": f"SAMPLE_WRI_{plant_number:04d}",
                "country": country["name"],
                "name": f"{country['name']} {unit_label}",
                "capacity_mw": capacity_mw,
                "primary_fuel": fuel,
                "commissioning_year": commissioning_year,
                "latitude": round(country["lat"] + offset, 6),
                "longitude": round(country["lon"] - offset, 6),
            }
        )
        plant_number += 1

    for iso3, (first_capacity, second_capacity, first_year) in nuclear_profile.items():
        add_plant(iso3, "Nuclear", first_capacity, first_year, "Nuclear Station A")
        add_plant(iso3, "Nuclear", second_capacity, None, "Nuclear Station B")

    non_nuclear_profile = {
        "USA": ("Gas", 820, "Combined Cycle"),
        "FRA": ("Hydro", 540, "Hydro Plant"),
        "CHN": ("Coal", 1150, "Coal Plant"),
        "RUS": ("Gas", 990, "Gas Plant"),
        "KOR": ("Coal", 760, "Thermal Plant"),
        "DEU": ("Coal", 680, "Lignite Plant"),
        "FIN": ("Hydro", 360, "Hydro Plant"),
        "GBR": ("Gas", 610, "Combined Cycle"),
        "IND": ("Coal", 920, "Coal Plant"),
        "NOR": ("Hydro", 480, "Hydro Plant"),
        "POL": ("Coal", 730, "Coal Plant"),
        "ZAF": ("Coal", 810, "Coal Plant"),
    }
    for iso3, (fuel, capacity_mw, unit_label) in non_nuclear_profile.items():
        country = _COUNTRIES[iso3]
        add_plant(
            iso3,
            fuel,
            capacity_mw,
            1985 + (plant_number % 30),
            unit_label,
        )
        # Add two more fuel classes per country to make the fleet visibly mixed.
        secondary_fuels = (
            ("Gas", 420 + (plant_number % 6) * 85, "Gas Plant"),
            ("Hydro", 250 + (plant_number % 5) * 65, "Hydro Plant"),
        )
        for secondary_fuel, secondary_capacity, secondary_label in secondary_fuels:
            add_plant(
                iso3,
                secondary_fuel,
                secondary_capacity,
                1975 + (plant_number % 35),
                secondary_label,
            )
        # Country is intentionally referenced above so accidental profile
        # omissions fail early during sample generation.
        if not country["name"]:
            raise ValueError(f"Nama negara kosong untuk {iso3}")

    return rows


_CARBON_2025: dict[str, dict[str, float]] = {
    "USA": {"intensity": 384, "nuclear": 18, "fossil": 58, "renewable": 24, "generation": 4300},
    "FRA": {"intensity": 41, "nuclear": 67, "fossil": 10, "renewable": 23, "generation": 510},
    "CHN": {"intensity": 550, "nuclear": 5, "fossil": 62, "renewable": 33, "generation": 10000},
    "RUS": {"intensity": 350, "nuclear": 19, "fossil": 61, "renewable": 20, "generation": 1100},
    "KOR": {"intensity": 415, "nuclear": 30, "fossil": 58, "renewable": 12, "generation": 600},
    "DEU": {"intensity": 330, "nuclear": 1, "fossil": 48, "renewable": 51, "generation": 500},
    "FIN": {"intensity": 57, "nuclear": 40, "fossil": 10, "renewable": 50, "generation": 85},
    "GBR": {"intensity": 210, "nuclear": 15, "fossil": 35, "renewable": 50, "generation": 300},
    "IND": {"intensity": 670, "nuclear": 3, "fossil": 75, "renewable": 22, "generation": 1900},
    "NOR": {"intensity": 28, "nuclear": 0, "fossil": 2, "renewable": 98, "generation": 155},
    "POL": {"intensity": 589, "nuclear": 0, "fossil": 78, "renewable": 22, "generation": 175},
    "ZAF": {"intensity": 699, "nuclear": 5, "fossil": 84, "renewable": 11, "generation": 250},
}


def _sample_ember_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    country_order = ("USA", "FRA", "CHN", "RUS", "KOR", "DEU", "FIN", "GBR", "IND", "NOR", "POL", "ZAF")
    intensity_offsets = {2023: 16, 2024: 7, 2025: 0}
    generation_factors = {2023: 0.94, 2024: 0.97, 2025: 1.0}

    for vintage_year in (2023, 2024, 2025):
        for iso3 in country_order:
            country = _COUNTRIES[iso3]
            metrics = _CARBON_2025[iso3]
            rows.append(
                {
                    "iso_code": iso3,
                    "country_raw": country["name"],
                    "vintage_year": vintage_year,
                    "nuclear_share_pct": metrics["nuclear"],
                    "fossil_share_pct": metrics["fossil"],
                    "renewable_share_pct": metrics["renewable"],
                    "total_generation_twh": round(
                        metrics["generation"] * generation_factors[vintage_year], 2
                    ),
                    "carbon_intensity_gco2_kwh": metrics["intensity"]
                    + intensity_offsets[vintage_year],
                }
            )

        aggregates = (
            {
                "iso_code": "OWID_WRL",
                "country_raw": "World",
                "nuclear_share_pct": 9.1,
                "fossil_share_pct": 60.2,
                "renewable_share_pct": 30.7,
                "total_generation_twh": 29500,
                "carbon_intensity_gco2_kwh": 458,
            },
            {
                "iso_code": "EU27",
                "country_raw": "EU-27",
                "nuclear_share_pct": 22.5,
                "fossil_share_pct": 31.0,
                "renewable_share_pct": 46.5,
                "total_generation_twh": 2600,
                "carbon_intensity_gco2_kwh": 210,
            },
        )
        offset = intensity_offsets[vintage_year]
        for aggregate in aggregates:
            row = dict(aggregate)
            row["vintage_year"] = vintage_year
            row["total_generation_twh"] = round(
                row["total_generation_twh"] * generation_factors[vintage_year], 2
            )
            row["carbon_intensity_gco2_kwh"] += offset
            rows.append(row)

    return rows


_REACTOR_ROWS: tuple[tuple[str, str, int, float, int, int], ...] = (
    # country, reactor code, 2025 units, approximate GWe/unit, construction, suspended
    ("United States of America", "PWR", 65, 1.02, 2, 0),
    ("United States of America", "BWR", 29, 0.88, 0, 0),
    ("China", "PWR", 50, 1.10, 24, 0),
    ("China", "PHWR", 4, 0.70, 0, 0),
    ("China", "FBR", 1, 0.60, 0, 0),
    ("France", "PWR", 57, 1.05, 0, 0),
    ("Russian Federation", "PWR", 23, 0.95, 6, 1),
    ("Russian Federation", "LWGR", 13, 0.85, 0, 0),
    ("Korea, Republic of", "PWR", 26, 0.94, 2, 0),
    ("India", "PHWR", 17, 0.22, 6, 4),
    ("India", "PWR", 4, 0.70, 0, 0),
    ("Japan", "PWR", 6, 0.90, 0, 10),
    ("Japan", "BWR", 8, 0.95, 0, 9),
    ("Canada", "PHWR", 17, 0.75, 0, 0),
    ("United Kingdom", "GCR", 7, 0.65, 2, 0),
    ("United Kingdom", "PWR", 2, 0.90, 0, 0),
    ("Ukraine", "PWR", 15, 0.95, 0, 0),
    ("Sweden", "PWR", 3, 0.90, 0, 0),
    ("Sweden", "BWR", 3, 0.90, 0, 0),
    ("Spain", "PWR", 7, 0.90, 0, 0),
    ("Belgium", "PWR", 4, 0.90, 0, 0),
    ("Czechia", "PWR", 6, 0.90, 0, 0),
    ("Pakistan", "PWR", 5, 0.90, 2, 0),
    ("United Arab Emirates", "PWR", 4, 1.20, 0, 0),
    ("Finland", "PWR", 4, 0.90, 0, 0),
    ("Finland", "BWR", 1, 0.90, 0, 0),
    ("Slovakia", "PWR", 5, 0.45, 0, 0),
    ("Hungary", "PWR", 4, 0.45, 0, 0),
    ("Switzerland", "PWR", 3, 0.90, 0, 0),
    ("Switzerland", "BWR", 1, 0.90, 0, 0),
    ("Bulgaria", "PWR", 2, 0.95, 0, 0),
    ("Romania", "PHWR", 2, 0.65, 0, 0),
    ("Slovenia", "PWR", 1, 0.70, 0, 0),
    ("Armenia", "PWR", 1, 0.40, 0, 0),
    ("Belarus", "PWR", 2, 1.20, 2, 0),
    ("Argentina", "PHWR", 2, 0.35, 0, 0),
    ("Argentina", "PWR", 1, 0.70, 0, 0),
    ("Brazil", "PWR", 2, 0.95, 0, 0),
    ("Mexico", "BWR", 2, 0.75, 0, 0),
    ("South Africa", "PWR", 2, 0.95, 0, 0),
    ("Netherlands", "PWR", 1, 0.50, 0, 0),
    ("Iran", "PWR", 1, 0.90, 2, 0),
)


def _sample_iaea_rows() -> dict[int, list[list[str]]]:
    yearly_totals = {2023: (410, 373.50), 2024: (412, 375.20), 2025: (413, 377.10)}
    china_pwr_reduction = {2023: 3, 2024: 1, 2025: 0}
    headers = [
        "Country",
        "Reactor Type",
        "Year",
        "Operational Units",
        "Under Construction Units",
        "Suspended Units",
        "Operational Capacity GW(e)",
        "Units Over 30 Years",
        "Units Over 40 Years",
        "Capacity Over 40 Years GW(e)",
    ]
    output: dict[int, list[list[str]]] = {}

    for year, (expected_units, target_capacity) in yearly_totals.items():
        working: list[dict[str, Any]] = []
        for country, reactor, base_units, capacity_per_unit, construction, suspended in _REACTOR_ROWS:
            units = base_units
            if country == "China" and reactor == "PWR":
                units -= china_pwr_reduction[year]
            units_over_30 = round(units * 0.66)
            units_over_40 = round(units * 0.30)
            working.append(
                {
                    "country": country,
                    "reactor": reactor,
                    "units": units,
                    "construction": construction,
                    "suspended": suspended,
                    "capacity": units * capacity_per_unit,
                    "over_30": units_over_30,
                    "over_40": units_over_40,
                }
            )

        observed_units = sum(record["units"] for record in working)
        if observed_units != expected_units:
            raise ValueError(
                f"Jumlah unit sampel {year} tidak sesuai: {observed_units} != {expected_units}"
            )

        base_capacity = sum(record["capacity"] for record in working)
        scale = target_capacity / base_capacity
        capacities = [round(record["capacity"] * scale, 4) for record in working]
        difference = round(target_capacity - sum(capacities), 4)
        largest_row = max(range(len(capacities)), key=lambda index: capacities[index])
        capacities[largest_row] = round(capacities[largest_row] + difference, 4)

        rows = [headers]
        for record, capacity in zip(working, capacities, strict=True):
            units = record["units"]
            capacity_over_40 = (
                round(capacity * record["over_40"] / units, 4) if units else 0.0
            )
            rows.append(
                [
                    record["country"],
                    record["reactor"],
                    str(year),
                    str(units),
                    str(record["construction"]),
                    str(record["suspended"]),
                    f"{capacity:.4f}",
                    str(record["over_30"]),
                    str(record["over_40"]),
                    f"{capacity_over_40:.4f}",
                ]
            )

        if year == 2025:
            # Baris ini merepresentasikan salah cetak pada tabel kelompok usia
            # >40 tahun. Nol pada kolom operasi mencegah total nasional ganda.
            rows.append(
                ["World", "TOTAL", str(year), "0", "0", "0", "0.0000", "0", "0", "1164.00"]
            )
        output[year] = rows

    return output


def _write_wri_csv(path: Path) -> None:
    _write_csv(path, _sample_wri_rows())


def _write_ember_csv(path: Path) -> None:
    _write_csv(path, _sample_ember_rows())


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ValueError(f"Tidak ada baris sampel untuk {path.name}")
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]), extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)


def _pdf_literal(value: Any) -> str:
    text = str(value).encode("ascii", "replace").decode("ascii")
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _write_minimal_table_pdf(path: Path, yearly_tables: dict[int, list[list[str]]]) -> None:
    """Fallback PDF ber-grid agar parser tabel tetap dapat membaca demo offline."""
    page_width, page_height = 842, 595
    x_start, y_top, row_height = 20, 520, 10
    column_widths = [115, 58, 36, 74, 96, 68, 102, 74, 74, 105]
    x_positions = [x_start]
    for width in column_widths:
        x_positions.append(x_positions[-1] + width)
    table_width = x_positions[-1] - x_start
    page_contents: list[bytes] = []

    for year, rows in yearly_tables.items():
        commands = [
            "0.09 0.21 0.36 rg",
            f"BT /F2 12 Tf {x_start} 570 Td (EDS DEMO - Synthetic IAEA-style reactor statistics) Tj ET",
            "0.3 0.3 0.3 rg",
            f"BT /F1 7 Tf {x_start} 552 Td (Year {year}; sample only, not an official IAEA publication.) Tj ET",
            f"BT /F1 7 Tf {x_start} 541 Td (2025 detail is approximately 413 units and 377.10 GW(e); the >40-year print anomaly is intentional.) Tj ET",
            "q",
        ]
        y_bottom = y_top - len(rows) * row_height

        # Fill header and alternating data bands before drawing the grid.
        for row_index in range(len(rows)):
            y = y_top - (row_index + 1) * row_height
            if row_index == 0:
                commands.append("0.09 0.21 0.36 rg")
                commands.append(f"{x_start} {y} {table_width} {row_height} re f")
            elif row_index % 2 == 0:
                commands.append("0.95 0.96 0.97 rg")
                commands.append(f"{x_start} {y} {table_width} {row_height} re f")

        commands.extend(["0.55 0.60 0.65 RG", "0.35 w"])
        for x in x_positions:
            commands.append(f"{x} {y_bottom} m {x} {y_top} l S")
        for row_index in range(len(rows) + 1):
            y = y_top - row_index * row_height
            commands.append(f"{x_start} {y} m {x_positions[-1]} {y} l S")

        for row_index, row in enumerate(rows):
            for column_index, value in enumerate(row):
                font = "F2" if row_index == 0 or (year == 2025 and row_index == len(rows) - 1) else "F1"
                size = 4.8 if row_index == 0 else 5.7
                x = x_positions[column_index] + 2
                y = y_top - (row_index + 1) * row_height + 2.5
                text_color = "1 1 1 rg" if row_index == 0 else "0.12 0.12 0.12 rg"
                commands.append(text_color)
                commands.append(
                    f"BT /{font} {size} Tf {x:.2f} {y:.2f} Td ({_pdf_literal(value)}) Tj ET"
                )
        commands.append("Q")
        page_contents.append("\n".join(commands).encode("ascii"))

    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: (
            f"<< /Type /Pages /Kids [{' '.join(f'{3 + 2 * i} 0 R' for i in range(len(page_contents)))}] "
            f"/Count {len(page_contents)} >>"
        ).encode("ascii"),
        9: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        10: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
    }
    for page_index, content in enumerate(page_contents):
        page_number = 3 + 2 * page_index
        stream_number = page_number + 1
        objects[page_number] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width} {page_height}] "
            f"/Resources << /Font << /F1 9 0 R /F2 10 0 R >> >> /Contents {stream_number} 0 R >>"
        ).encode("ascii")
        objects[stream_number] = (
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii")
            + content
            + b"\nendstream"
        )

    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for object_number in range(1, max(objects) + 1):
        offsets.append(len(pdf))
        pdf.extend(f"{object_number} 0 obj\n".encode("ascii"))
        pdf.extend(objects[object_number])
        pdf.extend(b"\nendobj\n")
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode(
            "ascii"
        )
    )
    path.write_bytes(pdf)


def _write_iaea_pdf(path: Path) -> None:
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_CENTER
        from reportlab.lib.pagesizes import landscape, A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as exc:
        _write_minimal_table_pdf(path, _sample_iaea_rows())
        return

    document = SimpleDocTemplate(
        str(path),
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title="EDS Synthetic IAEA RDS-2 Sample",
        author="EDS Lakehouse sample generator",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "SampleTitle",
        parent=styles["Title"],
        alignment=TA_CENTER,
        fontSize=14,
        leading=17,
        textColor=colors.HexColor("#17365D"),
    )
    note_style = ParagraphStyle(
        "SampleNote",
        parent=styles["BodyText"],
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#555555"),
    )
    header_style = ParagraphStyle(
        "SampleHeader",
        parent=styles["BodyText"],
        fontName="Helvetica-Bold",
        fontSize=6.5,
        leading=8,
        alignment=TA_CENTER,
        textColor=colors.white,
    )
    widths = [
        40 * mm,
        21 * mm,
        13 * mm,
        26 * mm,
        33 * mm,
        24 * mm,
        34 * mm,
        24 * mm,
        24 * mm,
        36 * mm,
    ]
    story: list[Any] = []

    for position, (year, rows) in enumerate(_sample_iaea_rows().items()):
        if position:
            story.append(PageBreak())
        story.extend(
            [
                Paragraph("EDS DEMO — Sintetis, bukan publikasi resmi IAEA", title_style),
                Spacer(1, 3 * mm),
                Paragraph(
                    f"Snapshot statistik reaktor untuk tahun {year}. Baris negara "
                    "mencakup sekitar 410–413 unit dan kapasitas global 373.50–377.10 GW(e). "
                    "Satu baris cetak pada kelompok usia &gt;40 tahun sengaja memuat anomali "
                    "1164.00 GW(e) untuk demonstrasi gerbang kualitas data.",
                    note_style,
                ),
                Spacer(1, 3 * mm),
            ]
        )
        formatted_rows = [
            [Paragraph(cell, header_style) for cell in rows[0]],
            *rows[1:],
        ]
        table = Table(formatted_rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17365D")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 6.5),
                    ("LEADING", (0, 0), (-1, -1), 8),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                    ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#9AA7B2")),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F5F8")]),
                ]
            )
        )
        if year == 2025:
            anomaly_row = len(rows) - 1
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, anomaly_row), (-1, anomaly_row), colors.HexColor("#FCE4D6")),
                        ("TEXTCOLOR", (-1, anomaly_row), (-1, anomaly_row), colors.HexColor("#C00000")),
                        ("FONTNAME", (0, anomaly_row), (-1, anomaly_row), "Helvetica-Bold"),
                    ]
                )
            )
        story.append(table)

    document.build(story)


def ensure_sample_data(data_dir: str | Path | None = None) -> list[Path]:
    """Buat sumber sintetis hanya jika belum ada dataset sumber nyata.

    Dataset asli tidak pernah ditimpa atau dicampur dengan sampel otomatis.
    File sampel yang sudah ada juga dipertahankan; hanya file sampel yang belum
    dibuat yang dilengkapi.
    """
    raw_dir = resolve_raw_data_dir(data_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)

    if has_original_datasets(raw_dir):
        return []

    writers = {
        SAMPLE_FILENAMES[0]: _write_wri_csv,
        SAMPLE_FILENAMES[1]: _write_ember_csv,
        SAMPLE_FILENAMES[2]: _write_iaea_pdf,
    }
    created: list[Path] = []
    for filename in SAMPLE_FILENAMES:
        destination = raw_dir / filename
        if destination.exists():
            continue
        writers[filename](destination)
        created.append(destination)
    return created


def main() -> None:
    created = ensure_sample_data()
    if created:
        for path in created:
            print(f"Dibuat: {path.relative_to(PROJECT_ROOT)}")
    else:
        print("Tidak ada sampel baru yang dibuat; dataset asli/sampel tersedia.")


if __name__ == "__main__":
    main()

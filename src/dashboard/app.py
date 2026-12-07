"""Nuclear Fleet EDS — Modern Editorial Flat/Matte Dashboard & Decision Simulator."""

from __future__ import annotations

import html
import json
import logging
import math
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import text
from sqlalchemy.engine import Engine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.utils.db import get_engine

# ==================== CONSTANTS & SEMANTIC TOKENS ====================
WORLD_CARBON_REFERENCE = 458.0
BENCHMARK_FRANCE_CI = 41.0
BENCHMARK_GERMANY_CI = 330.0
NUCLEAR_EMISSION_FACTOR = 12.0

SCENARIO_GAS = "100% Gas Alam (490 gCO2/kWh)"
SCENARIO_GRID = "Bauran Jaringan Nasional"
SCENARIO_RENEWABLE = "100% Energi Terbarukan (25 gCO2/kWh)"
SCENARIOS = (SCENARIO_GAS, SCENARIO_GRID, SCENARIO_RENEWABLE)

_DIMENSION_ORDER = ["DQ-01", "DQ-02", "DQ-03", "DQ-04", "DQ-05", "DQ-06"]
_DIMENSION_LABELS: dict[str, str] = {
    "DQ-01": "Completeness",
    "DQ-02": "Accuracy",
    "DQ-03": "Consistency",
    "DQ-04": "Uniqueness",
    "DQ-05": "Validity",
    "DQ-06": "Timeliness",
}

VIEW_MAP_SIM = "Peta & Simulator"
VIEW_AUDIT_RBAC = "Audit Data & RBAC"

POLICY_BASELINE = "BASELINE"
POLICY_GAS = "GAS"
POLICY_GRID = "GRID"
POLICY_RENEWABLE = "RENEWABLE"

POLICY_SPECS: tuple[dict[str, str], ...] = (
    {
        "code": POLICY_BASELINE,
        "short_label": "Saat Ini",
        "full_label": "Kondisi Saat Ini (Baseline)",
        "scenario": "",
        "ef_note": "Baseline aktual",
    },
    {
        "code": POLICY_GAS,
        "short_label": "Gas Alam",
        "full_label": "Ganti Gas Alam (490 gCO2/kWh)",
        "scenario": SCENARIO_GAS,
        "ef_note": "490 gCO2/kWh",
    },
    {
        "code": POLICY_GRID,
        "short_label": "Bauran Jaringan",
        "full_label": "Bauran Jaringan Nasional",
        "scenario": SCENARIO_GRID,
        "ef_note": "Bauran nasional",
    },
    {
        "code": POLICY_RENEWABLE,
        "short_label": "Terbarukan / Izin",
        "full_label": "Perpanjang Izin / 100% Terbarukan",
        "scenario": SCENARIO_RENEWABLE,
        "ef_note": "12–25 gCO2/kWh",
    },
)
POLICY_MAP: dict[str, dict[str, str]] = {p["code"]: p for p in POLICY_SPECS}

POLICY_ANALYSIS_DETAILS: dict[str, dict[str, str]] = {
    POLICY_BASELINE: {
        "name": "Saat Ini",
        "badge_text": "STATUS QUO · ΔCI = 0 gCO2/kWh",
        "badge_bg": "#0F172A",
        "mekanisme": (
            "Kondisi eksisting (baseline) tanpa simulasi penutupan reaktor. "
            "Perubahan intensitas karbon ΔCI = 0 gCO2/kWh sebagai titik acuan pembanding."
        ),
        "kelebihan": (
            "Memberikan jangkar evaluasi objektif terhadap kondisi kelistrikan dan emisi negara "
            "saat ini sebelum intervensi kebijakan."
        ),
        "kekurangan": (
            "Tidak memproyeksikan risiko lonjakan emisi di masa depan ketika armada reaktor tua "
            "memasuki masa pensiun (decommissioning)."
        ),
        "pertimbangan": (
            "Digunakan sebagai garis dasar (status quo) untuk mengukur seberapa besar pergeseran "
            "emisi pada tiga skenario pengganti lainnya."
        ),
    },
    POLICY_GAS: {
        "name": "Gas Alam",
        "badge_text": "WORST-CASE · EF 490 gCO2/kWh",
        "badge_bg": "#B91C1C",
        "mekanisme": (
            "100% kapasitas nuklir yang pensiun digantikan pembangkit gas alam "
            "(EF = 490 gCO2/kWh vs Nuklir 12 gCO2/kWh). Memicu lonjakan intensitas karbon tertinggi "
            "(worst-case), serupa dengan tren kenaikan emisi fosil pada fase awal penutupan nuklir di Jerman."
        ),
        "kelebihan": (
            "Mampu menyuplai daya beban dasar (baseload) secara stabil 24 jam dan waktu konstruksinya "
            "lebih singkat untuk mencegah defisit listrik mendadak."
        ),
        "kekurangan": (
            "Menggagalkan target dekarbonisasi nasional serta meningkatkan kerentanan biaya listrik "
            "terhadap fluktuasi harga gas global dan pajak karbon."
        ),
        "pertimbangan": (
            "Menjadi indikator peringatan dini (stress-test) atas risiko penutupan PLTN secara mendadak "
            "tanpa kesiapan infrastruktur rendah karbon."
        ),
    },
    POLICY_GRID: {
        "name": "Bauran Jaringan",
        "badge_text": "BUSINESS-AS-USUAL · BAURAN NASIONAL",
        "badge_bg": "#D97706",
        "mekanisme": (
            "Kapasitas nuklir yang hilang ditutup secara proporsional oleh komposisi pembangkit eksisting "
            "di negara tersebut. Kenaikan ΔCI berada di level moderat hingga tinggi, bergantung pada porsi "
            "fosil jaringan nasional masing-masing negara."
        ),
        "kelebihan": (
            "Mencerminkan proyeksi business-as-usual yang paling realistis tanpa mengasumsikan perombakan "
            "struktur ketenagalistrikan secara ekstrem."
        ),
        "kekurangan": (
            "Tetap mendorong emisi karbon menjauh dari target net-zero apabila bauran listrik nasional "
            "masih didominasi batubara dan gas."
        ),
        "pertimbangan": (
            "Digunakan analis kebijakan untuk mengevaluasi dampak alami jika pemerintah tidak mengarahkan "
            "penggantian daya ke teknologi bersih tertentu."
        ),
    },
    POLICY_RENEWABLE: {
        "name": "Terbarukan / Izin",
        "badge_text": "BEST-CASE · EF 12–25 gCO2/kWh",
        "badge_bg": "#0D9488",
        "mekanisme": (
            "Kapasitas nuklir dipertahankan lewat perpanjangan izin operasi (license renewal, "
            "EF = 12 gCO2/kWh) atau digantikan 100% energi terbarukan (EF = 25 gCO2/kWh). "
            "Intensitas karbon jaringan berhasil dijaga tetap rendah (ΔCI minimal)."
        ),
        "kelebihan": (
            "Mempertahankan komitmen dekarbonisasi; perpanjangan izin menjaga pasokan baseload 24 jam "
            "sekaligus menghemat biaya mitigasi iklim secara masif (hingga 504 miliar USD dalam studi kasus AS)."
        ),
        "kekurangan": (
            "Energi terbarukan bersifat intermiten sehingga butuh investasi besar pada penyimpanan baterai "
            "(battery storage) dan jaringan transmisi; sementara perpanjangan izin memerlukan biaya "
            "refurbishment komponen dan audit keselamatan ketat."
        ),
        "pertimbangan": (
            "Skenario paling optimal (best-case). Jika memilih transisi ke energi terbarukan, pembangunan "
            "pembangkit dan baterai harus dimulai bertahun-tahun sebelum reaktor tua dipensiunkan."
        ),
    },
}

MAP_LAYER_CARBON = "Intensitas Karbon"
MAP_LAYER_AGING = "Risiko Penuaan"
MAP_LAYER_CAPACITY = "Kapasitas Aktif"
MAP_LAYERS = (MAP_LAYER_CARBON, MAP_LAYER_AGING, MAP_LAYER_CAPACITY)

COLOR_BG_CANVAS = "#F8FAFC"
COLOR_BG_SURFACE = "#FFFFFF"
COLOR_BG_MUTED = "#F1F5F9"
COLOR_BORDER = "#E2E8F0"
COLOR_BORDER_STRONG = "#CBD5E1"
COLOR_TEXT_PRIMARY = "#0F172A"
COLOR_TEXT_LABEL = "#334155"
COLOR_TEXT_SECONDARY = "#475569"
COLOR_ACCENT_BRAND = "#0369A1"
COLOR_LOW_CARBON = "#0284C7"
COLOR_CLEAN_GRID = "#0D9488"
COLOR_AGING_MID = "#D97706"
COLOR_RISK_HIGH = "#B91C1C"
COLOR_NEUTRAL = "#94A3B8"

FONT_SANS = "IBM Plex Sans, -apple-system, BlinkMacSystemFont, sans-serif"
FONT_MONO = "IBM Plex Mono, monospace"
PLOTLY_CONFIG = {"displayModeBar": False}

_IAEA_COHORT_DECAY_FACTORS: dict[int, float] = {
    40: 1.00,
    50: 0.55,
    60: 0.20,
}

_INDONESIAN_COUNTRY_NAMES: dict[str, str] = {
    "FRA": "Prancis",
    "USA": "Amerika Serikat",
    "JPN": "Jepang",
    "CHN": "Tiongkok",
    "RUS": "Rusia",
    "KOR": "Korea Selatan",
    "CAN": "Kanada",
    "GBR": "Inggris",
    "DEU": "Jerman",
    "SWE": "Swedia",
    "ESP": "Spanyol",
    "BEL": "Belgia",
    "IND": "India",
    "ZAF": "Afrika Selatan",
    "UKR": "Ukraina",
    "CHE": "Swiss",
    "FIN": "Finlandia",
    "SVN": "Slovenia",
    "SVK": "Slovakia",
    "CZE": "Ceko",
    "HUN": "Hungaria",
    "POL": "Polandia",
    "AUS": "Australia",
    "IDN": "Indonesia",
    "NOR": "Norwegia",
    "BRA": "Brasil",
    "ITA": "Italia",
    "UZB": "Uzbekistan",
    "MNG": "Mongolia",
    "KAZ": "Kazakhstan",
    "SRB": "Serbia",
    "KWT": "Kuwait",
    "MYS": "Malaysia",
    "MAR": "Maroko",
    "NLD": "Belanda",
    "DNK": "Denmark",
    "AUT": "Austria",
}

_CARBON_BENCHMARK_ISOS: tuple[str, ...] = (
    "ZAF",
    "IND",
    "POL",
    "AUS",
    "JPN",
    "USA",
    "DEU",
    "ITA",
    "CHN",
    "KOR",
    "FRA",
    "SWE",
    "NOR",
    "IDN",
)


# ==================== DATABASE ACCESS & DATA LAYER ====================
@st.cache_resource(show_spinner=False)
def _get_read_engine() -> Engine:
    """Dashboard memakai kredensial read-only (role_policy_analyst) untuk Silver & Gold."""
    return get_engine(role="policy_analyst")


@st.cache_data(ttl=120, show_spinner="Mengambil snapshot analitik...")
def _load_snapshot() -> dict[str, Any]:
    engine = _get_read_engine()
    with engine.connect() as connection:
        analytics = pd.read_sql_query(
            text("SELECT * FROM gold.vw_fleet_carbon_analytics"), connection
        )
        aging = pd.read_sql_query(
            text("SELECT * FROM gold.vw_reactor_aging_by_type"), connection
        )
        fleet_detail = pd.read_sql_query(
            text(
                """SELECT c.country_iso3, c.country_name, c.region_name,
                          t.vintage_year, r.reactor_code,
                          SUM(f.operational_units) AS total_units,
                          SUM(f.operational_capacity_gwe) AS total_capacity_gwe,
                          SUM(f.units_over_40_years) AS total_units_over_40y,
                          SUM(f.capacity_at_risk_gwe) AS capacity_at_risk_gwe
                   FROM gold.fact_nuclear_fleet_status AS f
                   JOIN gold.dim_country AS c ON c.country_key = f.country_key
                   JOIN gold.dim_reactor_type AS r
                     ON r.reactor_type_key = f.reactor_type_key
                   JOIN gold.dim_time AS t ON t.time_key = f.time_key
                   GROUP BY c.country_iso3, c.country_name, c.region_name,
                            t.vintage_year, r.reactor_code"""
            ),
            connection,
        )
        plants = pd.read_sql_query(
            text(
                """SELECT c.country_iso3, c.country_name, c.region_name,
                          p.plant_name, p.capacity_gwe, p.commissioning_year,
                          p.is_year_imputed, p.latitude, p.longitude
                   FROM gold.dim_plant AS p
                   JOIN gold.dim_country AS c ON c.country_key = p.country_key"""
            ),
            connection,
        )
        carbon_mix = pd.read_sql_query(
            text(
                """SELECT c.country_iso3, c.country_name, c.region_name,
                          t.vintage_year,
                          m.nuclear_share_pct, m.fossil_share_pct,
                          m.renewable_share_pct, m.total_generation_twh,
                          m.carbon_intensity_gco2_kwh
                   FROM gold.fact_country_carbon_mix AS m
                   JOIN gold.dim_country AS c ON c.country_key = m.country_key
                   JOIN gold.dim_time AS t ON t.time_key = m.time_key"""
            ),
            connection,
        )
        audits = pd.read_sql_query(
            text(
                """SELECT audit_id, batch_id, dataset_code, dq_dimension, total_records,
                          passed_records, failed_records, score_pct, evaluated_at
                   FROM silver.audit_dq_log
                   ORDER BY evaluated_at DESC, audit_id DESC
                   LIMIT 1000"""
            ),
            connection,
        )
        latest_batch = audits.iloc[0]["batch_id"] if not audits.empty else None
        if latest_batch:
            quarantine = pd.read_sql_query(
                text(
                    """SELECT batch_id, dataset_code, rule_id, error_reason,
                              raw_payload, review_status, quarantined_at
                       FROM silver.dq_quarantine_log
                       WHERE batch_id = :batch_id
                       ORDER BY quarantined_at DESC
                       LIMIT 500"""
                ),
                connection,
                params={"batch_id": str(latest_batch)},
            )
        else:
            quarantine = pd.DataFrame(
                columns=[
                    "batch_id",
                    "dataset_code",
                    "rule_id",
                    "error_reason",
                    "raw_payload",
                    "review_status",
                    "quarantined_at",
                ]
            )
        lineage = pd.read_sql_query(
            text(
                """SELECT dataset_code, source_name, bronze_table, source_file,
                          batch_id, raw_row_count, last_ingested_at
                   FROM gold.vw_data_lineage_summary
                   ORDER BY last_ingested_at DESC, dataset_code ASC"""
            ),
            connection,
        )
    return {
        "analytics": analytics,
        "aging": aging,
        "fleet_detail": fleet_detail,
        "plants": plants,
        "carbon_mix": carbon_mix,
        "audits": audits,
        "quarantine": quarantine,
        "lineage": lineage,
    }


def _number(value: Any, default: float = 0.0) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return default
    return numeric if math.isfinite(numeric) else default


def _format_number(value: Any, decimals: int = 1) -> str:
    numeric = _number(value, default=float("nan"))
    return "-" if not math.isfinite(numeric) else f"{numeric:,.{decimals}f}"


def _display_country_name(iso3: str, english_name: str) -> str:
    return _INDONESIAN_COUNTRY_NAMES.get(iso3, english_name)


def _short_country_label(name: str, iso3: str) -> str:
    clean = _display_country_name(iso3, str(name).strip())
    if len(clean) > 16:
        clean = clean[:15].rstrip() + "."
    return f"{clean} ({iso3})"


def _emission_band(ci_value: float) -> str:
    if ci_value < 100.0:
        return "Rendah Karbon (<100)"
    if ci_value <= 450.0:
        return "Transisi (100–450)"
    return "Emisi Tinggi (>450)"


def _ci_semantic_color(ci_value: float) -> str:
    if ci_value < 100.0:
        return COLOR_CLEAN_GRID
    if ci_value <= 450.0:
        return COLOR_AGING_MID
    return COLOR_RISK_HIGH


# ==================== ANALYTICAL CALCULATIONS ====================
def _build_country_summary(
    snapshot: dict[str, Any],
    *,
    year: int,
    region: str = "Semua wilayah",
    countries: list[str] | None = None,
    reactor_types: list[str] | None = None,
) -> pd.DataFrame:
    """Gabungkan kapasitas IAEA per negara dengan segmen usia dan metrik karbon Ember."""
    fleet = snapshot["fleet_detail"]
    if fleet.empty:
        return pd.DataFrame()
    fleet = fleet.loc[fleet["vintage_year"].eq(year)].copy()
    if region != "Semua wilayah":
        fleet = fleet.loc[fleet["region_name"].eq(region)]
    if countries:
        fleet = fleet.loc[fleet["country_iso3"].isin(countries)]
    if reactor_types:
        fleet = fleet.loc[fleet["reactor_code"].isin(reactor_types)]
    if fleet.empty:
        return pd.DataFrame()

    fleet = fleet.groupby(
        ["country_iso3", "country_name", "region_name", "vintage_year"],
        as_index=False,
    ).agg(
        total_units=("total_units", "sum"),
        total_capacity_gwe=("total_capacity_gwe", "sum"),
        total_units_over_40y=("total_units_over_40y", "sum"),
        capacity_at_risk_gwe=("capacity_at_risk_gwe", "sum"),
    )

    aging = snapshot["aging"]
    if not aging.empty:
        aging_filtered = aging.loc[aging["vintage_year"].eq(year)].copy()
        if region != "Semua wilayah":
            aging_filtered = aging_filtered.loc[aging_filtered["region_name"].eq(region)]
        if countries:
            aging_filtered = aging_filtered.loc[aging_filtered["country_iso3"].isin(countries)]
        if reactor_types:
            aging_filtered = aging_filtered.loc[aging_filtered["reactor_code"].isin(reactor_types)]
        aging_by_country = aging_filtered.groupby(
            ["country_iso3", "vintage_year"], as_index=False
        ).agg(
            units_under_30_years=("units_under_30_years", "sum"),
            units_30_to_40_years=("units_30_to_40_years", "sum"),
            units_over_40_years=("units_over_40_years", "sum"),
        )
        fleet = fleet.merge(aging_by_country, on=["country_iso3", "vintage_year"], how="left")
    else:
        fleet["units_under_30_years"] = 0
        fleet["units_30_to_40_years"] = 0
        fleet["units_over_40_years"] = fleet["total_units_over_40y"]

    analytics = snapshot["analytics"]
    if not analytics.empty:
        analytics = analytics.loc[analytics["vintage_year"].eq(year)].copy()
        if region != "Semua wilayah":
            analytics = analytics.loc[analytics["region_name"].eq(region)]
        if countries:
            analytics = analytics.loc[analytics["country_iso3"].isin(countries)]
    carbon_columns = [
        "country_iso3",
        "vintage_year",
        "nuclear_share_pct",
        "fossil_share_pct",
        "renewable_share_pct",
        "carbon_intensity_gco2_kwh",
    ]
    if "total_generation_twh" in analytics.columns:
        carbon_columns.append("total_generation_twh")
    carbon = (
        analytics[carbon_columns].drop_duplicates(subset=["country_iso3", "vintage_year"])
        if not analytics.empty
        else pd.DataFrame(columns=carbon_columns)
    )
    if "total_generation_twh" not in carbon.columns:
        carbon = carbon.merge(
            snapshot["carbon_mix"][["country_iso3", "vintage_year", "total_generation_twh"]],
            on=["country_iso3", "vintage_year"],
            how="left",
        )

    result = fleet.merge(carbon, on=["country_iso3", "vintage_year"], how="left")
    for column in (
        "total_units",
        "total_capacity_gwe",
        "total_units_over_40y",
        "capacity_at_risk_gwe",
        "units_under_30_years",
        "units_30_to_40_years",
        "units_over_40_years",
        "nuclear_share_pct",
        "fossil_share_pct",
        "renewable_share_pct",
        "carbon_intensity_gco2_kwh",
        "total_generation_twh",
    ):
        if column in result.columns:
            result[column] = pd.to_numeric(result[column], errors="coerce")
    return result


def _build_global_carbon_comparison(
    snapshot: dict[str, Any],
    *,
    year: int,
    region: str = "Semua wilayah",
    countries: list[str] | None = None,
) -> pd.DataFrame:
    """Bangun tabel intensitas karbon seluruh negara Ember dengan pembeda Nuklir vs Non-Nuklir."""
    carbon_all = snapshot.get("carbon_mix", pd.DataFrame())
    if carbon_all.empty or "carbon_intensity_gco2_kwh" not in carbon_all.columns:
        return pd.DataFrame()

    frame = carbon_all.loc[carbon_all["vintage_year"].eq(year)].copy()
    if region != "Semua wilayah" and "region_name" in frame.columns:
        frame = frame.loc[frame["region_name"].eq(region)]
    if countries:
        frame = frame.loc[frame["country_iso3"].isin(countries)]
    if frame.empty:
        return pd.DataFrame()

    fleet = snapshot.get("fleet_detail", pd.DataFrame())
    if not fleet.empty:
        fleet_year = fleet.loc[fleet["vintage_year"].eq(year)]
        fleet_by_country = fleet_year.groupby("country_iso3", as_index=False).agg(
            total_units=("total_units", "sum"),
            total_capacity_gwe=("total_capacity_gwe", "sum"),
            total_units_over_40y=("total_units_over_40y", "sum"),
            capacity_at_risk_gwe=("capacity_at_risk_gwe", "sum"),
        )
        frame = frame.merge(fleet_by_country, on="country_iso3", how="left")
    else:
        frame["total_units"] = 0
        frame["total_capacity_gwe"] = 0.0
        frame["total_units_over_40y"] = 0
        frame["capacity_at_risk_gwe"] = 0.0

    for col in (
        "total_units",
        "total_capacity_gwe",
        "total_units_over_40y",
        "capacity_at_risk_gwe",
        "nuclear_share_pct",
        "fossil_share_pct",
        "renewable_share_pct",
        "total_generation_twh",
        "carbon_intensity_gco2_kwh",
    ):
        if col in frame.columns:
            frame[col] = pd.to_numeric(frame[col], errors="coerce")

    frame["total_units"] = frame["total_units"].fillna(0).astype(int)
    frame["total_capacity_gwe"] = frame["total_capacity_gwe"].fillna(0.0)
    frame["total_units_over_40y"] = frame["total_units_over_40y"].fillna(0).astype(int)
    frame["capacity_at_risk_gwe"] = frame["capacity_at_risk_gwe"].fillna(0.0)
    frame["has_nuclear_fleet"] = frame["total_units"].gt(0)
    frame["is_phase_out"] = frame["country_iso3"].eq("DEU")
    frame["nuclear_status_detail"] = [
        (
            f"ADA REAKTOR NUKLIR ({int(u)} unit · {float(cap):.1f} GW(e))"
            if int(u) > 0
            else (
                "TANPA REAKTOR NUKLIR (Pasca Phase-Out 2023 · 0 unit)"
                if str(iso) == "DEU"
                else "TANPA REAKTOR NUKLIR (0 unit IAEA)"
            )
        )
        for iso, u, cap in zip(
            frame["country_iso3"], frame["total_units"], frame["total_capacity_gwe"]
        )
    ]
    return frame.drop_duplicates(subset=["country_iso3", "vintage_year"])


def _calculate_retirement_scenario(
    plants: pd.DataFrame,
    country_summary: pd.DataFrame,
    *,
    year: int,
    retirement_age: int,
    scenario: str,
) -> tuple[pd.DataFrame, dict[str, float | int]]:
    """Hitung proyeksi intensitas karbon pasca-pensiun berdasar kapasitas IAEA & rincian WRI."""
    if country_summary.empty:
        return pd.DataFrame(), {
            "baseline_ci": 0.0,
            "projected_ci": 0.0,
            "delta_ci": 0.0,
            "retired_capacity_gwe": 0.0,
            "total_capacity_gwe": 0.0,
            "retired_share_pct": 0.0,
            "imputed_retired_plants": 0,
        }

    base_countries = country_summary.groupby(
        ["country_iso3", "country_name"], as_index=False
    ).agg(
        total_capacity_gwe=("total_capacity_gwe", "sum"),
        capacity_at_risk_gwe=("capacity_at_risk_gwe", "sum"),
        nuclear_share_pct=("nuclear_share_pct", "first"),
        carbon_intensity_gco2_kwh=("carbon_intensity_gco2_kwh", "first"),
        total_generation_twh=("total_generation_twh", "first"),
    )

    plant_rows = plants.loc[
        plants["country_iso3"].isin(base_countries["country_iso3"])
    ].copy()
    plant_rows["commissioning_year"] = pd.to_numeric(
        plant_rows["commissioning_year"], errors="coerce"
    )
    plant_rows["capacity_gwe"] = pd.to_numeric(plant_rows["capacity_gwe"], errors="coerce")
    plant_rows["age_years"] = year - plant_rows["commissioning_year"]
    plant_rows["retires_ge_40"] = plant_rows["age_years"].ge(40)
    plant_rows["retires_in_scenario"] = plant_rows["age_years"].ge(retirement_age)
    plant_rows["wri_cap_ge_40"] = plant_rows["capacity_gwe"].where(
        plant_rows["retires_ge_40"], 0.0
    )
    plant_rows["wri_retired_capacity_gwe"] = plant_rows["capacity_gwe"].where(
        plant_rows["retires_in_scenario"], 0.0
    )
    plant_rows["imputed_retired_flag"] = (
        plant_rows["is_year_imputed"].fillna(False).astype(bool)
        & plant_rows["retires_in_scenario"]
    )
    by_country = plant_rows.groupby("country_iso3", as_index=False).agg(
        plant_capacity_gwe=("capacity_gwe", "sum"),
        wri_cap_ge_40=("wri_cap_ge_40", "sum"),
        wri_retired_capacity_gwe=("wri_retired_capacity_gwe", "sum"),
        imputed_retired_plants=("imputed_retired_flag", "sum"),
    )

    result = base_countries.merge(by_country, on="country_iso3", how="left")
    for column in (
        "total_capacity_gwe",
        "capacity_at_risk_gwe",
        "plant_capacity_gwe",
        "wri_cap_ge_40",
        "wri_retired_capacity_gwe",
        "imputed_retired_plants",
    ):
        result[column] = pd.to_numeric(result[column], errors="coerce").fillna(0.0)

    if retirement_age <= 40:
        result["retired_capacity_gwe"] = result["capacity_at_risk_gwe"]
    else:
        fallback_ratio = _IAEA_COHORT_DECAY_FACTORS.get(retirement_age, 0.55)
        has_wri_cohort = result["wri_cap_ge_40"].gt(0) & result["wri_retired_capacity_gwe"].gt(0)
        empirical_ratio = (
            result["wri_retired_capacity_gwe"]
            / result["wri_cap_ge_40"].where(result["wri_cap_ge_40"].gt(0))
        ).clip(0.0, 1.0)
        effective_ratio = empirical_ratio.where(has_wri_cohort, fallback_ratio)
        result["retired_capacity_gwe"] = result["capacity_at_risk_gwe"] * effective_ratio

    fleet_denom = result["total_capacity_gwe"].where(result["total_capacity_gwe"].gt(0))
    result["retired_capacity_share"] = (
        result["retired_capacity_gwe"] / fleet_denom
    ).fillna(0.0).clip(0.0, 1.0)

    result["nuclear_share_pct"] = pd.to_numeric(
        result["nuclear_share_pct"], errors="coerce"
    ).fillna(0.0)
    result["carbon_intensity_gco2_kwh"] = pd.to_numeric(
        result["carbon_intensity_gco2_kwh"], errors="coerce"
    )
    result["retiring_nuclear_share_pct"] = (
        result["nuclear_share_pct"] * result["retired_capacity_share"]
    )

    if scenario == SCENARIO_GAS:
        result["replacement_ef"] = 490.0
    elif scenario == SCENARIO_RENEWABLE:
        result["replacement_ef"] = 25.0
    else:
        result["replacement_ef"] = result["carbon_intensity_gco2_kwh"]

    result["delta_ci_gco2_kwh"] = (
        result["retiring_nuclear_share_pct"]
        / 100.0
        * (result["replacement_ef"] - NUCLEAR_EMISSION_FACTOR)
    )
    result["projected_ci_gco2_kwh"] = (
        result["carbon_intensity_gco2_kwh"] + result["delta_ci_gco2_kwh"]
    )

    weights = pd.to_numeric(result.get("total_generation_twh"), errors="coerce")
    if weights is None or weights.fillna(0).sum() <= 0:
        weights = pd.Series(1.0, index=result.index)
    else:
        weights = weights.fillna(0.0)

    baseline_values = pd.to_numeric(result["carbon_intensity_gco2_kwh"], errors="coerce")
    projected_values = pd.to_numeric(result["projected_ci_gco2_kwh"], errors="coerce")
    valid = baseline_values.notna() & projected_values.notna() & weights.gt(0)
    if valid.any():
        weighted_total = weights[valid].sum()
        baseline_ci = float((baseline_values[valid] * weights[valid]).sum() / weighted_total)
        projected_ci = float((projected_values[valid] * weights[valid]).sum() / weighted_total)
    else:
        baseline_ci = projected_ci = 0.0

    total_fleet_cap = float(result["total_capacity_gwe"].sum())
    retired_fleet_cap = float(result["retired_capacity_gwe"].sum())
    retired_share_pct = (
        (retired_fleet_cap / total_fleet_cap * 100.0) if total_fleet_cap > 0 else 0.0
    )
    summary: dict[str, float | int] = {
        "baseline_ci": baseline_ci,
        "projected_ci": projected_ci,
        "delta_ci": projected_ci - baseline_ci,
        "retired_capacity_gwe": retired_fleet_cap,
        "total_capacity_gwe": total_fleet_cap,
        "retired_share_pct": retired_share_pct,
        "imputed_retired_plants": int(result["imputed_retired_plants"].sum()),
    }
    return result, summary


def _build_scenario_matrix(
    plants: pd.DataFrame,
    country_summary: pd.DataFrame,
    *,
    year: int,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Bangun matriks 3x3 (40/50/60 tahun x 3 skenario pengganti) beserta tabel ekspor CSV."""
    export_rows: list[dict[str, Any]] = []
    matrix_rows: list[dict[str, Any]] = []
    short_labels = {
        SCENARIO_GAS: "100% Gas Alam (490)",
        SCENARIO_GRID: "Bauran Jaringan Nasional",
        SCENARIO_RENEWABLE: "100% Energi Terbarukan (25)",
    }

    for age in (40, 50, 60):
        row_display: dict[str, Any] = {"Batas Usia": f"{age} Tahun"}
        retired_cap_for_age = 0.0
        for scenario_name in SCENARIOS:
            _, totals = _calculate_retirement_scenario(
                plants,
                country_summary,
                year=year,
                retirement_age=age,
                scenario=scenario_name,
            )
            retired_cap_for_age = float(totals["retired_capacity_gwe"])
            proj_ci = float(totals["projected_ci"])
            delta_ci = float(totals["delta_ci"])
            base_ci = float(totals["baseline_ci"])
            row_display[short_labels[scenario_name]] = (
                f"{proj_ci:.1f} gCO2/kWh ({delta_ci:+.1f} ΔCI)"
            )
            export_rows.append(
                {
                    "vintage_year": year,
                    "retirement_age_years": age,
                    "replacement_scenario": scenario_name,
                    "retired_capacity_gwe": round(retired_cap_for_age, 2),
                    "baseline_ci_gco2_kwh": round(base_ci, 2),
                    "projected_ci_gco2_kwh": round(proj_ci, 2),
                    "delta_ci_gco2_kwh": round(delta_ci, 2),
                }
            )
        matrix_rows.append(
            {
                "Batas Usia": row_display["Batas Usia"],
                "Kapasitas Terdampak (GW(e))": round(retired_cap_for_age, 1),
                **{short_labels[s]: row_display[short_labels[s]] for s in SCENARIOS},
            }
        )

    return pd.DataFrame(matrix_rows), pd.DataFrame(export_rows)


# ==================== RBAC LIVE PROBE ====================
def _run_rbac_probe(operation: str) -> dict[str, Any]:
    """Uji langsung penolakan akses ke skema bronze memakai akun koneksi dashboard aktif."""
    op = "DELETE" if str(operation).upper() == "DELETE" else "SELECT"
    if op == "DELETE":
        sql_statement = "DELETE FROM bronze.raw_wri_plants WHERE FALSE"
    else:
        sql_statement = "SELECT COUNT(*) FROM bronze.raw_wri_plants"

    started = time.perf_counter()
    executed_at = datetime.now().strftime("%H:%M:%S")
    active_role = "unknown"

    try:
        engine = _get_read_engine()
        with engine.connect() as connection:
            trans = connection.begin()
            try:
                active_role = str(
                    connection.execute(text("SELECT current_user")).scalar_one()
                )
                connection.execute(text(sql_statement))
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                return {
                    "operation": op,
                    "statement": sql_statement,
                    "db_user": active_role,
                    "blocked": False,
                    "status": "allowed",
                    "pgcode": None,
                    "elapsed_ms": elapsed_ms,
                    "executed_at": executed_at,
                    "message": "PERINGATAN: kueri ke skema bronze berhasil dieksekusi (RBAC tidak aktif).",
                }
            finally:
                if trans.is_active:
                    trans.rollback()
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        orig = getattr(exc, "orig", exc)
        pgcode = getattr(orig, "pgcode", None)
        lines = str(orig).strip().splitlines()
        raw_msg = lines[0] if lines else repr(orig)
        lowered = raw_msg.casefold()
        is_rbac_denied = (pgcode == "42501") or any(
            token in lowered
            for token in (
                "permission denied",
                "ijin ditolak",
                "izin ditolak",
                "insufficientprivilege",
            )
        )
        if is_rbac_denied:
            if pgcode == "42501" and "permission denied" not in lowered:
                display_msg = f"permission denied for schema bronze [SQLSTATE {pgcode}: {raw_msg}]"
            elif pgcode:
                display_msg = f"{raw_msg} [SQLSTATE {pgcode}]"
            else:
                display_msg = raw_msg
            return {
                "operation": op,
                "statement": sql_statement,
                "db_user": active_role,
                "blocked": True,
                "status": "blocked",
                "pgcode": pgcode or "42501",
                "elapsed_ms": elapsed_ms,
                "executed_at": executed_at,
                "message": display_msg,
            }

        logging.getLogger("eds.dashboard").warning(
            "Uji RBAC %s gagal karena error non-privilege: %s", op, raw_msg
        )
        return {
            "operation": op,
            "statement": sql_statement,
            "db_user": active_role,
            "blocked": False,
            "status": "error",
            "pgcode": pgcode,
            "elapsed_ms": elapsed_ms,
            "executed_at": executed_at,
            "message": f"Gagal mengeksekusi uji PostgreSQL: {raw_msg}",
        }


def _trigger_rbac_probe(operation: str) -> None:
    op = "DELETE" if str(operation).upper() == "DELETE" else "SELECT"
    attempt = int(st.session_state.get("rbac_probe_count", 0)) + 1
    result = _run_rbac_probe(op)
    result["attempt"] = attempt
    st.session_state["rbac_probe_count"] = attempt
    st.session_state["rbac_probe_result"] = result
    history = dict(st.session_state.get("rbac_probe_history", {}))
    history[op] = result
    st.session_state["rbac_probe_history"] = history


# ==================== THEME & PLOTLY STYLING ====================
def _apply_theme() -> None:
    st.markdown(
        """
        <style>
          @import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600;700&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap');

          :root {
            --bg-canvas: #F8FAFC;
            --bg-surface: #FFFFFF;
            --bg-muted: #F1F5F9;
            --border-subtle: #E2E8F0;
            --border-strong: #CBD5E1;
            --text-primary: #0F172A;
            --text-label: #334155;
            --text-secondary: #475569;
            --accent-brand: #0369A1;
            --accent-navy: #0F172A;
            --data-teal: #0D9488;
            --data-amber: #D97706;
            --data-crimson: #B91C1C;
            --data-neutral: #94A3B8;
            --font-sans: 'IBM Plex Sans', -apple-system, BlinkMacSystemFont, sans-serif;
            --font-mono: 'IBM Plex Mono', monospace;
          }

          html, body, [data-testid="stAppViewContainer"], .stApp {
            background-color: var(--bg-canvas);
            color: var(--text-primary);
            font-size: 16px;
            line-height: 1.5;
          }

          body, .stMarkdown, p, h1, h2, h3, h4, label, input, select, textarea,
          [data-testid="stWidgetLabel"], [data-testid="stCaptionContainer"] {
            font-family: var(--font-sans);
          }

          .mono {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
          }

          /* Preserve Streamlit Material icon font */
          [data-testid="stIconMaterial"],
          [data-testid="stSidebarCollapseButton"] span,
          [data-testid="stExpandSidebarButton"] span,
          [data-testid="collapsedControl"] span,
          [data-testid="stSidebarHeader"] span[translate="no"],
          .material-symbols-rounded {
            font-family: "Material Symbols Rounded" !important;
          }

          /* Hide unnecessary Streamlit chrome */
          [data-testid="stAppDeployButton"],
          #MainMenu,
          .stDeployButton,
          [data-testid="stDeployButton"],
          [data-testid="stMainMenu"] {
            display: none !important;
          }

          [data-testid="stExpandSidebarButton"],
          [data-testid="collapsedControl"],
          [data-testid="stSidebarCollapseButton"] {
            visibility: visible !important;
            opacity: 1 !important;
            pointer-events: auto !important;
          }

          [data-testid="stHeader"],
          [data-testid="stToolbar"],
          .stAppToolbar {
            background-color: transparent !important;
            pointer-events: none !important;
            height: 2.5rem !important;
          }

          .block-container {
            max-width: 1480px;
            padding-left: 2rem;
            padding-right: 2rem;
            padding-top: 2.35rem;
            padding-bottom: 2.75rem;
          }

          /* Softly rounded flat/matte pill & action buttons */
          [data-testid="stButton"] button,
          [data-testid="stDownloadButton"] button {
            font-family: var(--font-sans) !important;
            font-size: 0.92rem !important;
            font-weight: 500 !important;
            padding: 0.5rem 1rem !important;
            min-height: 42px;
            height: auto !important;
            line-height: 1.3 !important;
            white-space: normal !important;
            background-color: var(--bg-surface) !important;
            color: var(--text-primary) !important;
            border: 1px solid var(--border-strong) !important;
            border-radius: 999px !important;
            box-shadow: none !important;
            transition: border-color 150ms ease, background-color 150ms ease, color 150ms ease !important;
          }

          [data-testid="stButton"] button:hover,
          [data-testid="stDownloadButton"] button:hover {
            border-color: var(--accent-brand) !important;
            background-color: #F0F9FF !important;
            color: var(--accent-brand) !important;
          }

          [data-testid="stButton"] button[kind="primary"],
          [data-testid="stButton"] button[data-testid="stBaseButton-primary"] {
            background-color: var(--accent-brand) !important;
            color: #FFFFFF !important;
            border: 1px solid var(--accent-brand) !important;
            font-weight: 600 !important;
          }

          [data-testid="stButton"] button[kind="primary"] p,
          [data-testid="stButton"] button[data-testid="stBaseButton-primary"] p,
          [data-testid="stButton"] button[kind="primary"] span,
          [data-testid="stButton"] button[data-testid="stBaseButton-primary"] span {
            color: #FFFFFF !important;
          }

          [data-testid="stButton"] button[kind="primary"]:hover,
          [data-testid="stButton"] button[data-testid="stBaseButton-primary"]:hover {
            background-color: #075985 !important;
            border-color: #075985 !important;
            color: #FFFFFF !important;
          }

          /* Selectbox & Checkbox high-contrast flat matte styling */
          [data-baseweb="select"] > div {
            background-color: var(--bg-surface) !important;
            border: 1px solid var(--border-strong) !important;
            border-radius: 10px !important;
            box-shadow: none !important;
            color: var(--text-primary) !important;
            font-size: 0.95rem !important;
          }

          [data-baseweb="select"] input,
          [data-baseweb="select"] span {
            color: var(--text-primary) !important;
            font-size: 0.95rem !important;
          }

          [data-testid="stRadio"] label p,
          [data-testid="stCheckbox"] label p {
            color: var(--text-primary) !important;
            font-size: 0.92rem !important;
            font-weight: 500;
          }

          [data-testid="stWidgetLabel"] p {
            font-size: 0.90rem !important;
            font-weight: 600;
            color: var(--text-label) !important;
          }

          /* Sidebar styling */
          [data-testid="stSidebar"] {
            background-color: var(--bg-muted);
            border-right: 1px solid var(--border-subtle);
          }

          [data-testid="stSidebar"] p,
          [data-testid="stSidebar"] label,
          [data-testid="stSidebar"] span {
            color: var(--text-primary) !important;
          }

          [data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {
            color: var(--text-secondary) !important;
            font-size: 0.875rem !important;
          }

          /* Flat softly rounded bordered containers */
          [data-testid="stVerticalBlockBorderWrapper"] {
            background-color: var(--bg-surface) !important;
            border: 1px solid var(--border-strong) !important;
            border-radius: 14px !important;
            box-shadow: none !important;
            padding: 0.25rem 0.25rem;
          }

          [data-testid="stExpander"] {
            background-color: var(--bg-surface) !important;
            border: 1px solid var(--border-strong) !important;
            border-radius: 12px !important;
            box-shadow: none !important;
            margin-top: 0.5rem;
            margin-bottom: 0.85rem;
          }

          [data-testid="stExpander"] summary p {
            font-size: 0.95rem !important;
            font-weight: 600 !important;
            color: var(--text-primary) !important;
          }

          /* Tabs styling */
          [data-testid="stTabs"] [role="tablist"] {
            gap: 1.5rem;
            border-bottom: 1px solid var(--border-subtle);
            margin-bottom: 1.15rem;
          }

          [data-testid="stTabs"] [role="tab"],
          [data-testid="stTabs"] [role="tab"] p {
            background: transparent !important;
            border: none !important;
            color: var(--text-secondary) !important;
            font-family: var(--font-sans) !important;
            font-size: 0.95rem !important;
            font-weight: 600 !important;
          }

          [data-testid="stTabs"] [role="tab"][aria-selected="true"],
          [data-testid="stTabs"] [role="tab"][aria-selected="true"] p {
            color: var(--accent-brand) !important;
          }

          [data-testid="stTabs"] [data-baseweb="tab-highlight"] {
            background-color: var(--accent-brand) !important;
            height: 2px !important;
          }

          /* Dataframes */
          [data-testid="stDataFrame"] {
            border: 1px solid var(--border-subtle);
            border-radius: 10px;
            box-shadow: none !important;
            font-size: 0.90rem !important;
            --gdg-header-font-style: 600 14px 'IBM Plex Sans', sans-serif;
            --gdg-base-font-style: 14px 'IBM Plex Sans', sans-serif;
          }

          /* Top App Navigation Bar */
          .eds-brand-wrap {
            display: flex;
            align-items: center;
            gap: 0.7rem;
            min-height: 44px;
          }

          .eds-brand-mark {
            width: 24px;
            height: 24px;
            border-radius: 5px;
            background-color: var(--accent-navy);
            display: inline-block;
            flex-shrink: 0;
          }

          .eds-brand-name {
            font-family: var(--font-sans);
            font-size: 1.2rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            color: var(--text-primary);
            margin: 0;
          }

          .eds-top-meta {
            display: flex;
            align-items: center;
            justify-content: flex-end;
            gap: 0.55rem;
            min-height: 44px;
            flex-wrap: wrap;
          }

          .eds-meta-pill {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            color: var(--text-label);
            background: var(--bg-surface);
            border: 1px solid var(--border-strong);
            border-radius: 999px;
            padding: 5px 12px;
          }

          .eds-live-dot {
            width: 8px;
            height: 8px;
            border-radius: 999px;
            background-color: var(--data-teal);
            display: inline-block;
          }

          .eds-topbar-divider {
            border: none;
            border-top: 1px solid var(--border-subtle);
            margin: 0.65rem 0 1.2rem 0;
          }

          /* Left Inspector Components */
          .ins-head-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.5rem;
            flex-wrap: wrap;
            margin-bottom: 0.15rem;
          }

          .ins-country-title {
            font-family: var(--font-sans);
            font-size: 1.55rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            color: var(--text-primary);
            margin: 0;
            line-height: 1.2;
          }

          .ins-subtitle {
            font-family: var(--font-sans);
            font-size: 0.92rem;
            color: var(--text-secondary);
            margin: 0.1rem 0 0.85rem 0;
          }

          .ins-sim-badge {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 700;
            letter-spacing: 0.04em;
            text-transform: uppercase;
            padding: 4px 11px;
            border-radius: 999px;
            color: #FFFFFF;
            background-color: var(--sim-badge-bg, #B91C1C);
            white-space: nowrap;
          }

          .ins-active-pills {
            display: flex;
            flex-wrap: wrap;
            gap: 0.5rem;
            margin: 0.35rem 0 0.85rem 0;
          }

          .ins-pill-dark {
            font-family: var(--font-sans);
            font-size: 0.875rem;
            font-weight: 600;
            color: #FFFFFF;
            background: var(--accent-navy);
            border-radius: 999px;
            padding: 5px 14px;
          }

          .ins-pill-policy {
            font-family: var(--font-sans);
            font-size: 0.875rem;
            font-weight: 600;
            color: #FFFFFF;
            background: var(--pol-bg, #B91C1C);
            border-radius: 999px;
            padding: 5px 14px;
          }

          /* 3-Column Compact Metric Strip (Image 1) */
          .ins-metric-strip {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            border-top: 1px solid var(--border-subtle);
            border-bottom: 1px solid var(--border-subtle);
            padding: 0.9rem 0;
            margin: 0.35rem 0 0.95rem 0;
          }

          .ins-metric-cell {
            padding: 0 0.65rem;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
          }

          .ins-metric-cell:first-child {
            padding-left: 0;
          }

          .ins-metric-cell:last-child {
            padding-right: 0;
          }

          .ins-metric-cell + .ins-metric-cell {
            border-left: 1px solid var(--border-subtle);
          }

          .ins-metric-label {
            font-family: var(--font-sans);
            font-size: 0.85rem !important;
            font-weight: 500;
            line-height: 1.25 !important;
            min-height: 2.2rem;
            color: var(--text-label);
            margin: 0 0 0.25rem 0 !important;
          }

          .ins-metric-val-row {
            display: flex;
            align-items: center;
            gap: 7px;
            margin-bottom: 0.3rem;
          }

          .ins-status-sq {
            width: 11px;
            height: 11px;
            border-radius: 3px;
            display: inline-block;
            flex-shrink: 0;
          }

          .ins-metric-val {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 1.6rem !important;
            font-weight: 700 !important;
            line-height: 1.1 !important;
            color: var(--text-primary);
          }

          .ins-metric-unit {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            color: var(--text-secondary);
          }

          /* Slim rounded progress bars (Images 1, 2, 3) */
          .slim-track {
            width: 100%;
            height: 8px;
            background-color: var(--border-subtle);
            border-radius: 999px;
            overflow: hidden;
          }

          .slim-track-lg {
            height: 11px;
          }

          .slim-fill {
            height: 100%;
            border-radius: 999px;
          }

          .ins-section-label {
            font-family: var(--font-sans);
            font-size: 1rem;
            font-weight: 700;
            color: var(--text-primary);
            margin: 0.5rem 0 0.45rem 0;
          }

          .ins-control-kicker {
            font-family: var(--font-sans);
            font-size: 0.875rem;
            font-weight: 600;
            color: var(--text-secondary);
            margin: 0.4rem 0 0.35rem 0;
          }

          /* Horizontal bar list rows (Fleet age/tech & Benchmarks & 6-Dim DQ) */
          .bar-list {
            display: flex;
            flex-direction: column;
            gap: 0.7rem;
            margin: 0.5rem 0 0.35rem 0;
          }

          .bar-row {
            display: grid;
            grid-template-columns: 145px minmax(0, 1fr) 92px;
            align-items: center;
            gap: 0.7rem;
          }

          .bar-row-dq {
            grid-template-columns: 175px minmax(0, 1fr) 62px;
          }

          .bar-row-label {
            font-family: var(--font-sans);
            font-size: 0.90rem;
            font-weight: 500;
            color: var(--text-primary);
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
          }

          .bar-row-val {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 0.90rem;
            font-weight: 600;
            color: var(--text-primary);
            text-align: right;
            white-space: nowrap;
          }

          /* Deep Navy Projected Carbon Shift Block (Image 3) */
          .navy-shift-card {
            background-color: #0F172A;
            color: #F8FAFC;
            border-radius: 12px;
            padding: 1.05rem 1.2rem;
            margin: 0.45rem 0 1rem 0;
          }

          .navy-shift-kicker {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: #94A3B8;
            margin: 0 0 0.45rem 0;
          }

          .navy-shift-row {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 0.5rem;
          }

          .navy-shift-nums {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 1.8rem;
            font-weight: 700;
            color: #FFFFFF;
            line-height: 1.15;
          }

          .navy-shift-unit {
            font-family: var(--font-mono);
            font-size: 0.875rem;
            font-weight: 500;
            color: #CBD5E1;
            margin-left: 0.35rem;
          }

          .navy-delta-pill {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 0.875rem;
            font-weight: 700;
            padding: 4px 11px;
            border-radius: 999px;
            background-color: var(--delta-bg, #B91C1C);
            color: #FFFFFF;
          }

          .navy-shift-sub {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            color: #CBD5E1;
            margin: 0.55rem 0 0 0;
            padding-top: 0.5rem;
            border-top: 1px solid #1E293B;
          }

          /* Soft priority callout (no decorative side stripe) */
          .priority-box {
            background-color: var(--bg-muted);
            border: 1px solid var(--border-strong);
            border-radius: 10px;
            padding: 0.85rem 1rem;
            margin: 0.9rem 0 0.85rem 0;
            font-family: var(--font-sans);
            font-size: 0.92rem;
            line-height: 1.5;
            color: var(--text-primary);
          }

          .eds-micro-note {
            font-family: var(--font-sans);
            font-size: 0.875rem;
            color: var(--text-secondary);
            margin: 0.55rem 0 0 0;
            line-height: 1.48;
          }

          .eds-chart-title {
            font-family: var(--font-sans);
            font-size: 1.12rem;
            font-weight: 700;
            color: var(--text-primary);
            margin: 0 0 0.2rem 0;
          }

          .eds-chart-subtitle {
            font-family: var(--font-sans);
            font-size: 0.90rem;
            color: var(--text-secondary);
            margin: 0 0 0.65rem 0;
            line-height: 1.48;
          }

          .eds-chart-note {
            font-family: var(--font-sans);
            font-size: 0.875rem;
            color: var(--text-secondary);
            margin: 0.5rem 0 0 0;
            padding-top: 0.55rem;
            border-top: 1px solid var(--border-subtle);
            line-height: 1.5;
          }

          .eds-notice {
            background: var(--bg-surface);
            border: 1px solid var(--border-strong);
            border-radius: 10px;
            padding: 0.85rem 1.1rem;
            margin: 0.65rem 0 0.95rem 0;
            font-size: 0.92rem;
            color: var(--text-label);
            line-height: 1.5;
          }

          .eds-notice-warn {
            background: #FFFBEB;
            border-color: #FDE68A;
            color: #92400E;
          }

          .eds-notice-alert {
            background: #FEF2F2;
            border-color: #FECACA;
            color: #991B1B;
          }

          /* Map floating highlight chip */
          .map-sim-callout {
            display: inline-flex;
            align-items: center;
            gap: 8px;
            background: var(--bg-surface);
            border: 1px solid var(--border-strong);
            border-radius: 999px;
            padding: 5px 14px;
            font-family: var(--font-sans);
            font-size: 0.875rem;
            font-weight: 600;
            color: var(--text-primary);
            margin-bottom: 0.35rem;
          }

          .map-sim-dot {
            width: 9px;
            height: 9px;
            border-radius: 999px;
            display: inline-block;
          }

          /* ==================== VIEW 2: AUDIT & GOVERNANCE (Image 2) ==================== */
          .gov-kicker {
            font-family: var(--font-mono);
            font-size: 0.875rem;
            font-weight: 700;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: var(--data-teal);
            margin: 0 0 0.25rem 0;
          }

          .gov-title {
            font-family: var(--font-sans);
            font-size: 1.95rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            color: var(--text-primary);
            margin: 0 0 1rem 0;
            line-height: 1.2;
          }

          /* Medallion Pipeline Strip (Image 2) */
          .medallion-shell {
            background: var(--bg-surface);
            border: 1px solid var(--border-strong);
            border-radius: 14px;
            padding: 1rem 1.15rem;
            margin-bottom: 1.15rem;
            display: grid;
            grid-template-columns: 1fr auto 1fr auto 1fr;
            align-items: center;
            gap: 0.85rem;
          }

          @media (max-width: 900px) {
            .medallion-shell {
              grid-template-columns: 1fr;
            }
            .medallion-arrow {
              display: none;
            }
          }

          .medallion-stage {
            border-radius: 10px;
            padding: 0.95rem 1.1rem;
            text-align: center;
          }

          .medallion-bronze {
            background: var(--bg-muted);
            border: 1px solid var(--border-strong);
            color: var(--text-primary);
          }

          .medallion-silver {
            background: var(--bg-surface);
            border: 2px solid var(--accent-brand);
            color: var(--text-primary);
          }

          .medallion-gold {
            background: var(--accent-navy);
            border: 1px solid var(--accent-navy);
            color: #FFFFFF;
          }

          .medallion-stage-title {
            font-family: var(--font-mono);
            font-size: 1rem;
            font-weight: 700;
            letter-spacing: 0.04em;
            margin: 0 0 0.2rem 0;
          }

          .medallion-stage-sub {
            font-family: var(--font-sans);
            font-size: 0.875rem;
            margin: 0;
            opacity: 0.88;
          }

          .medallion-arrow {
            font-family: var(--font-mono);
            font-size: 1.35rem;
            font-weight: 600;
            color: var(--text-secondary);
          }

          /* Unified 3-Column Governance Impact Card (Image 2) */
          .gov-impact-card {
            background: var(--bg-surface);
            border: 1px solid var(--border-strong);
            border-radius: 14px;
            padding: 1.25rem 1.5rem;
            margin-bottom: 1.15rem;
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
          }

          @media (max-width: 900px) {
            .gov-impact-card {
              grid-template-columns: 1fr;
              gap: 1.15rem;
            }
          }

          .gov-impact-col {
            padding: 0 1.25rem;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            gap: 0.45rem;
          }

          .gov-impact-col:first-child {
            padding-left: 0;
          }

          .gov-impact-col:last-child {
            padding-right: 0;
          }

          @media (min-width: 901px) {
            .gov-impact-col + .gov-impact-col {
              border-left: 1px solid var(--border-subtle);
            }
          }

          .gov-impact-label {
            font-family: var(--font-sans);
            font-size: 0.98rem !important;
            font-weight: 700 !important;
            color: var(--text-primary);
            margin: 0 !important;
          }

          .gov-impact-num {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 2.3rem !important;
            font-weight: 700 !important;
            line-height: 1.12 !important;
            margin: 0.15rem 0 !important;
          }

          .gov-impact-sub {
            font-family: var(--font-sans);
            font-size: 0.90rem !important;
            color: var(--text-secondary);
            margin: 0 !important;
          }

          /* RBAC Role Pill & Matte Terminal Console (Image 2) */
          .rbac-role-pill {
            display: inline-flex;
            align-items: center;
            gap: 8px;
            background: #E6F7F5;
            border: 1px solid #99F6E4;
            color: #115E59;
            font-family: var(--font-mono);
            font-size: 0.875rem;
            font-weight: 600;
            padding: 6px 14px;
            border-radius: 999px;
            margin: 0.25rem 0 0.85rem 0;
          }

          .rbac-check-dot {
            width: 10px;
            height: 10px;
            border-radius: 999px;
            background: var(--data-teal);
            display: inline-block;
          }

          .rbac-console {
            background: var(--bg-canvas);
            border: 1px solid var(--border-strong);
            border-radius: 10px;
            padding: 0.9rem 1.05rem;
            margin-top: 0.8rem;
            display: grid;
            grid-template-columns: minmax(0, 1fr) auto;
            gap: 0.85rem;
            align-items: center;
          }

          @media (max-width: 720px) {
            .rbac-console {
              grid-template-columns: 1fr;
            }
          }

          .rbac-sql-line {
            font-family: var(--font-mono);
            font-size: 0.875rem;
            color: var(--text-primary);
            margin: 0 0 0.25rem 0;
            word-break: break-word;
          }

          .rbac-resp-line {
            font-family: var(--font-mono);
            font-size: 0.875rem;
            font-weight: 600;
            color: var(--data-crimson);
            margin: 0;
            word-break: break-word;
          }

          .rbac-verified-col {
            border-left: 1px solid var(--border-subtle);
            padding-left: 0.9rem;
            display: flex;
            flex-direction: column;
            align-items: flex-end;
            gap: 4px;
          }

          .rbac-verified-badge {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-family: var(--font-sans);
            font-size: 0.875rem;
            font-weight: 700;
            color: #115E59;
            white-space: nowrap;
          }

          .rbac-time-meta {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            color: var(--text-secondary);
            white-space: nowrap;
          }

          .rbac-history-row {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 0.65rem;
            margin-top: 0.75rem;
          }

          .rbac-hist-item {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.5rem;
            padding: 8px 12px;
            background: var(--bg-muted);
            border: 1px solid var(--border-subtle);
            border-radius: 8px;
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            color: var(--text-label);
            white-space: nowrap;
          }

          .rbac-hist-ok {
            color: #115E59;
            font-weight: 700;
          }

          .rbac-hist-wait {
            color: var(--text-secondary);
            font-weight: 600;
          }

          .rbac-hist-err {
            color: var(--data-crimson);
            font-weight: 700;
          }

          .eds-formula-bar {
            background: var(--bg-surface);
            border: 1px solid var(--border-strong);
            border-radius: 10px;
            padding: 0.8rem 1.15rem;
            margin: 0.35rem 0 1.05rem 0;
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 0.65rem;
            font-size: 0.92rem;
          }

          /* Contextual Policy Analysis Card & 4-Policy Comparison Matrix */
          .policy-card {
            background: var(--bg-surface);
            border: 1px solid var(--border-strong);
            border-radius: 14px;
            padding: 1.25rem 1.45rem;
            margin: 1.15rem 0 0.85rem 0;
          }

          .policy-card-head {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 0.65rem 1rem;
            padding-bottom: 0.85rem;
            margin-bottom: 1rem;
            border-bottom: 1px solid var(--border-subtle);
          }

          .policy-card-kicker {
            font-family: var(--font-mono);
            font-size: 0.8125rem !important;
            font-weight: 700;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: var(--accent-brand);
            margin: 0 0 0.2rem 0 !important;
          }

          .policy-card-title {
            font-family: var(--font-sans);
            font-size: 1.22rem !important;
            font-weight: 700;
            color: var(--text-primary);
            margin: 0 !important;
            line-height: 1.25;
          }

          .policy-badge {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 700;
            letter-spacing: 0.04em;
            color: #FFFFFF;
            background-color: var(--pol-badge-bg, #0F172A);
            border-radius: 999px;
            padding: 5px 14px;
            white-space: nowrap;
          }

          .policy-grid {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 0.9rem;
          }

          @media (max-width: 860px) {
            .policy-grid {
              grid-template-columns: 1fr;
            }
          }

          .policy-cell {
            background: var(--bg-canvas);
            border: 1px solid var(--border-subtle);
            border-radius: 10px;
            padding: 0.95rem 1.1rem;
          }

          .policy-cell-head {
            display: flex;
            align-items: center;
            gap: 8px;
            font-family: var(--font-sans);
            font-size: 0.92rem;
            font-weight: 700;
            color: var(--text-primary);
            margin: 0 0 0.4rem 0;
          }

          .policy-dot {
            width: 9px;
            height: 9px;
            border-radius: 999px;
            display: inline-block;
            flex-shrink: 0;
          }

          .policy-cell-body {
            font-family: var(--font-sans);
            font-size: 0.9375rem !important;
            line-height: 1.58 !important;
            color: var(--text-label);
            margin: 0 !important;
          }

          .policy-matrix-wrap {
            overflow-x: auto;
            margin-top: 0.25rem;
          }

          .policy-matrix-table {
            width: 100%;
            border-collapse: collapse;
            font-family: var(--font-sans);
            font-size: 0.90rem;
            line-height: 1.52;
            color: var(--text-primary);
          }

          .policy-matrix-table th {
            background: var(--bg-muted);
            color: var(--text-primary);
            font-weight: 700;
            text-align: left;
            padding: 0.75rem 0.9rem;
            border-bottom: 1px solid var(--border-strong);
            font-size: 0.875rem;
          }

          .policy-matrix-table td {
            padding: 0.8rem 0.9rem;
            border-bottom: 1px solid var(--border-subtle);
            vertical-align: top;
            color: var(--text-label);
          }

          .policy-matrix-table tr.policy-row-active td {
            background: #F0F9FF;
            color: var(--text-primary);
          }

          .policy-matrix-name {
            font-weight: 700;
            color: var(--text-primary);
            white-space: nowrap;
          }
        </style>
        """,
        unsafe_allow_html=True,
    )


def style_plotly_chart(
    fig: go.Figure,
    height: int = 460,
    *,
    xaxis_grid: bool = True,
    yaxis_grid: bool = False,
    margin_left: int = 72,
    margin_right: int = 78,
    margin_top: int = 44,
    margin_bottom: int = 50,
    show_legend: bool = True,
    hovermode: str = "closest",
) -> go.Figure:
    """Seragamkan seluruh grafik Plotly dengan gaya Editorial Flat/Matte."""
    fig.update_layout(
        title=None,
        height=height,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=FONT_SANS, size=14, color=COLOR_TEXT_PRIMARY),
        hovermode=hovermode,
        margin=dict(l=margin_left, r=margin_right, t=margin_top, b=margin_bottom),
        showlegend=show_legend,
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="left",
            x=0,
            title=None,
            font=dict(family=FONT_SANS, size=13, color=COLOR_TEXT_LABEL),
            bgcolor="rgba(0,0,0,0)",
            itemsizing="constant",
        ),
        hoverlabel=dict(
            bgcolor=COLOR_BG_SURFACE,
            bordercolor=COLOR_BORDER_STRONG,
            font=dict(family=FONT_SANS, size=13.5, color=COLOR_TEXT_PRIMARY),
        ),
    )
    fig.update_xaxes(
        showgrid=xaxis_grid,
        gridcolor=COLOR_BORDER,
        gridwidth=1,
        zeroline=False,
        linecolor=COLOR_BORDER_STRONG,
        automargin=True,
        title_standoff=14,
        tickfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_LABEL),
        title_font=dict(family=FONT_SANS, size=14, color=COLOR_TEXT_SECONDARY),
    )
    fig.update_yaxes(
        showgrid=yaxis_grid,
        gridcolor=COLOR_BORDER,
        gridwidth=1,
        zeroline=False,
        linecolor=COLOR_BORDER_STRONG,
        automargin=True,
        title_standoff=16,
        tickfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
        title_font=dict(family=FONT_SANS, size=14, color=COLOR_TEXT_SECONDARY),
    )
    return fig


def _empty_state(message: str) -> None:
    st.markdown(
        f'<div class="eds-notice">{html.escape(message)}</div>',
        unsafe_allow_html=True,
    )


def _render_slim_bar_rows(
    rows: list[tuple[str, float, float, str, str]],
    *,
    dq_layout: bool = False,
) -> None:
    """Render daftar batang horizontal ramping seragam (label, nilai, maks, warna, teks kanan)."""
    row_cls = "bar-row bar-row-dq" if dq_layout else "bar-row"
    items: list[str] = []
    for label, val, max_val, fill_color, right_text in rows:
        pct = max(0.0, min(100.0, (val / max_val * 100.0) if max_val > 0 else 0.0))
        if val > 0 and pct < 4.0:
            pct = 4.0
        items.append(
            f'<div class="{row_cls}">'
            f'  <span class="bar-row-label" title="{html.escape(label)}">{html.escape(label)}</span>'
            f'  <div class="slim-track slim-track-lg">'
            f'    <div class="slim-fill" style="width:{pct:.1f}%;background:{html.escape(fill_color)};"></div>'
            f"  </div>"
            f'  <span class="bar-row-val">{html.escape(right_text)}</span>'
            f"</div>"
        )
    st.markdown(f'<div class="bar-list">{"".join(items)}</div>', unsafe_allow_html=True)


# ==================== SESSION STATE & CALLBACKS ====================
def _init_session_state() -> None:
    st.session_state.setdefault("active_view", VIEW_MAP_SIM)
    st.session_state.setdefault("selected_subject", "FRA")
    st.session_state.setdefault("inspector_country_select", "FRA")
    st.session_state.setdefault("sim_age_limit", 40)
    st.session_state.setdefault("sim_policy", POLICY_BASELINE)
    st.session_state.setdefault("map_layer", MAP_LAYER_CARBON)
    st.session_state.setdefault("map_carbon_scope", "Semua Negara")
    st.session_state.setdefault("map_show_plants", True)


def _set_active_view(view_name: str) -> None:
    st.session_state["active_view"] = view_name


def _set_subject(code: str) -> None:
    st.session_state["selected_subject"] = code
    st.session_state["inspector_country_select"] = code


def _on_inspector_select_change() -> None:
    picked = str(st.session_state.get("inspector_country_select", "")).strip()
    if picked:
        st.session_state["selected_subject"] = picked


def _set_age_limit(age: int) -> None:
    st.session_state["sim_age_limit"] = int(age)


def _set_policy(policy_code: str) -> None:
    if policy_code in POLICY_MAP:
        st.session_state["sim_policy"] = policy_code


def _set_map_layer(layer: str) -> None:
    if layer in MAP_LAYERS:
        st.session_state["map_layer"] = layer


def _on_map_country_select() -> None:
    event = st.session_state.get("eds_world_map_chart")
    if not event:
        return
    selection = (
        event.get("selection")
        if isinstance(event, dict)
        else getattr(event, "selection", None)
    )
    if not selection:
        return
    points = (
        selection.get("points")
        if isinstance(selection, dict)
        else getattr(selection, "points", None)
    )
    if not points:
        return
    pt = points[0]
    if not isinstance(pt, dict):
        return
    iso = pt.get("location")
    if not iso:
        cdata = pt.get("customdata")
        if isinstance(cdata, (list, tuple)) and len(cdata) > 1:
            iso = cdata[1]
    if isinstance(iso, str) and len(iso.strip()) == 3:
        code = iso.strip().upper()
        st.session_state["selected_subject"] = code
        st.session_state["inspector_country_select"] = code


# ==================== SIDEBAR & TOP NAVIGATION ====================
def _sidebar_filters(snapshot: dict[str, Any]) -> dict[str, Any]:
    analytics = snapshot["analytics"]
    fleet = snapshot["fleet_detail"]
    carbon_all = snapshot.get("carbon_mix", pd.DataFrame())

    available_years = (
        sorted(
            pd.to_numeric(analytics["vintage_year"], errors="coerce")
            .dropna()
            .astype(int)
            .unique()
        )
        if not analytics.empty
        else [2023, 2024, 2025]
    )
    year_default = 2025 if 2025 in available_years else available_years[-1]

    st.sidebar.markdown("### Filter Eksplorasi Lanjutan")
    selected_year = st.sidebar.selectbox(
        "Tahun Rilis Data",
        options=available_years,
        index=available_years.index(year_default),
        format_func=lambda y: str(y),
    )

    region_set = set(analytics.get("region_name", pd.Series(dtype=str)).dropna().astype(str))
    if not carbon_all.empty and "region_name" in carbon_all.columns:
        region_set |= set(carbon_all["region_name"].dropna().astype(str))
    selected_region = st.sidebar.selectbox(
        "Wilayah", ["Semua wilayah", *sorted(region_set)], index=0
    )

    reactor_options = sorted(
        set(fleet.get("reactor_code", pd.Series(dtype=str)).dropna().astype(str))
    )
    selected_reactors = st.sidebar.multiselect(
        "Tipe Teknologi Reaktor",
        options=reactor_options,
        default=[],
        placeholder="Semua tipe reaktor",
    )
    st.sidebar.caption(
        "Sumber: snapshot Gold & audit Silver PostgreSQL. "
        "Koneksi baca saja (role_policy_analyst Read-Only)."
    )
    return {
        "year": int(selected_year),
        "region": selected_region,
        "reactor_types": selected_reactors if selected_reactors else reactor_options,
        "selected_reactors": selected_reactors,
    }


def _render_top_navbar(snapshot: dict[str, Any], filters: dict[str, Any]) -> str:
    """Render top navigation bar bersih dengan brand mark, 2 pil navigasi, dan badge snapshot."""
    active_view = str(st.session_state.get("active_view", VIEW_MAP_SIM))
    if active_view not in (VIEW_MAP_SIM, VIEW_AUDIT_RBAC):
        active_view = VIEW_MAP_SIM
        st.session_state["active_view"] = active_view

    audits = snapshot["audits"]
    batch_short = str(audits.iloc[0]["batch_id"])[:8] if not audits.empty else "N/A"

    nav_left, nav_mid, nav_right = st.columns([1.35, 1.5, 1.15], vertical_alignment="center")
    with nav_left:
        st.markdown(
            '<div class="eds-brand-wrap">'
            '  <span class="eds-brand-mark"></span>'
            '  <span class="eds-brand-name">Nuclear Fleet EDS</span>'
            "</div>",
            unsafe_allow_html=True,
        )
    with nav_mid:
        p1, p2 = st.columns(2, gap="small")
        with p1:
            st.button(
                VIEW_MAP_SIM,
                key="nav_pill_map",
                type="primary" if active_view == VIEW_MAP_SIM else "secondary",
                on_click=_set_active_view,
                args=(VIEW_MAP_SIM,),
                width="stretch",
                wrap=True,
            )
        with p2:
            st.button(
                VIEW_AUDIT_RBAC,
                key="nav_pill_audit",
                type="primary" if active_view == VIEW_AUDIT_RBAC else "secondary",
                on_click=_set_active_view,
                args=(VIEW_AUDIT_RBAC,),
                width="stretch",
                wrap=True,
            )
    with nav_right:
        region_tag = (
            f" · {html.escape(filters['region'])}"
            if filters["region"] != "Semua wilayah"
            else ""
        )
        st.markdown(
            '<div class="eds-top-meta">'
            f'  <span class="eds-meta-pill"><span class="eds-live-dot"></span>'
            f'Snapshot {filters["year"]}{region_tag}</span>'
            f'  <span class="eds-meta-pill">Batch {html.escape(batch_short)}</span>'
            "</div>",
            unsafe_allow_html=True,
        )

    st.markdown('<hr class="eds-topbar-divider">', unsafe_allow_html=True)
    return active_view


# ==================== VIEW 1: MAP & SIMULATOR (Images 1 & 3) ====================
def _build_subject_catalog(
    year_summary: pd.DataFrame,
    global_carbon: pd.DataFrame,
) -> tuple[list[str], dict[str, str], int]:
    """Susun daftar pilihan negara & Global secara terurut dengan label status armada jelas."""
    nuc_agg = (
        year_summary.groupby(["country_iso3", "country_name"], as_index=False).agg(
            total_units=("total_units", "sum"),
            total_capacity_gwe=("total_capacity_gwe", "sum"),
        )
        if not year_summary.empty
        else pd.DataFrame(columns=["country_iso3", "country_name", "total_units", "total_capacity_gwe"])
    )
    op_count = int(nuc_agg["total_units"].gt(0).sum()) if not nuc_agg.empty else 0
    global_label = f"Global ({op_count} Negara Nuklir)" if op_count > 0 else "Global (Armada Nuklir)"

    label_map: dict[str, str] = {"GLOBAL": global_label}
    nuclear_isos = set(nuc_agg["country_iso3"].astype(str).tolist())
    ember_isos = (
        set(global_carbon["country_iso3"].astype(str).tolist())
        if not global_carbon.empty
        else set()
    )

    # Prioritaskan 3 negara utama + Jerman di posisi paling mudah ditemukan
    for iso in ("FRA", "USA", "JPN"):
        if iso in nuclear_isos:
            row = nuc_agg.loc[nuc_agg["country_iso3"].eq(iso)].iloc[0]
            nm = _display_country_name(iso, str(row["country_name"]))
            label_map[iso] = f"{nm} ({iso}) — {int(row['total_units'])} Reaktor"

    if "DEU" in ember_isos:
        label_map["DEU"] = "Jerman (DEU) — 0 Reaktor · Phase-Out"

    other_nuc = nuc_agg.loc[~nuc_agg["country_iso3"].isin(["FRA", "USA", "JPN", "DEU"])].sort_values(
        ["total_capacity_gwe", "country_iso3"], ascending=[False, True]
    )
    for _, row in other_nuc.iterrows():
        iso = str(row["country_iso3"])
        nm = _display_country_name(iso, str(row["country_name"]))
        units_n = int(_number(row["total_units"], default=0))
        suffix = f"{units_n} Reaktor" if units_n > 0 else "Konstruksi / 0 Aktif"
        label_map[iso] = f"{nm} ({iso}) — {suffix}"

    if not global_carbon.empty:
        non_nuc = global_carbon.loc[
            ~global_carbon["country_iso3"].isin({"FRA", "USA", "JPN", "DEU"} | nuclear_isos)
        ].sort_values(
            ["total_generation_twh", "carbon_intensity_gco2_kwh", "country_iso3"],
            ascending=[False, False, True],
        )
        for _, row in non_nuc.iterrows():
            iso = str(row["country_iso3"])
            nm = _display_country_name(iso, str(row["country_name"]))
            ci_v = _number(row["carbon_intensity_gco2_kwh"], default=float("nan"))
            ci_txt = f" · {ci_v:.0f} gCO2/kWh" if math.isfinite(ci_v) else ""
            label_map[iso] = f"{nm} ({iso}) — Non-Nuklir (0 Reaktor{ci_txt})"

    ordered_codes = list(label_map.keys())
    return ordered_codes, label_map, op_count


def _render_inspector_panel(
    snapshot: dict[str, Any],
    filters: dict[str, Any],
    year_summary: pd.DataFrame,
    global_carbon: pd.DataFrame,
    catalog_codes: list[str],
    catalog_labels: dict[str, str],
    op_country_count: int,
) -> dict[str, Any]:
    """Render panel inspektor kiri (Image 1 saat Baseline & Image 3 saat Simulasi Aktif)."""
    year = int(filters["year"])
    selected_code = str(st.session_state.get("selected_subject", "FRA"))
    if selected_code not in catalog_codes:
        selected_code = "FRA" if "FRA" in catalog_codes else catalog_codes[0]
        st.session_state["selected_subject"] = selected_code
    if st.session_state.get("inspector_country_select") != selected_code:
        st.session_state["inspector_country_select"] = selected_code

    active_age = int(st.session_state.get("sim_age_limit", 40))
    if active_age not in (40, 50, 60):
        active_age = 40
        st.session_state["sim_age_limit"] = 40

    active_policy = str(st.session_state.get("sim_policy", POLICY_BASELINE))
    if active_policy not in POLICY_MAP:
        active_policy = POLICY_BASELINE
        st.session_state["sim_policy"] = POLICY_BASELINE

    nuclear_isos = (
        set(year_summary["country_iso3"].astype(str).tolist())
        if not year_summary.empty
        else set()
    )
    is_non_nuclear = selected_code != "GLOBAL" and selected_code not in nuclear_isos

    sim_map_override: dict[str, Any] = {
        "active": False,
        "iso3": selected_code,
        "label": "",
        "projected_ci": float("nan"),
        "delta_ci": 0.0,
    }

    with st.container(border=True):
        # Pemilih negara / Global di puncak kartu inspektor
        st.selectbox(
            "Negara / Cakupan",
            options=catalog_codes,
            format_func=lambda code: catalog_labels.get(code, code),
            key="inspector_country_select",
            on_change=_on_inspector_select_change,
            label_visibility="collapsed",
        )

        # ---- KASUS KHUSUS: NEGARA TANPA REAKTOR NUKLIR (mis. Jerman DEU, Polandia POL) ----
        if is_non_nuclear:
            match_c = global_carbon.loc[global_carbon["country_iso3"].eq(selected_code)]
            if match_c.empty:
                _empty_state("Data negara terpilih tidak tersedia pada tahun snapshot ini.")
                return sim_map_override

            row_c = match_c.iloc[0]
            indo_name = _display_country_name(selected_code, str(row_c["country_name"]))
            is_deu = selected_code == "DEU"
            ci_val = _number(row_c["carbon_intensity_gco2_kwh"], default=float("nan"))
            fossil_pct = _number(row_c["fossil_share_pct"], default=0.0)
            renew_pct = _number(row_c["renewable_share_pct"], default=0.0)
            has_ci = math.isfinite(ci_val)
            ci_color = _ci_semantic_color(ci_val) if has_ci else COLOR_NEUTRAL

            badge_text = "PASCA PHASE-OUT" if is_deu else "NON-NUKLIR"
            subtitle_txt = (
                "0 Reaktor Aktif · Penutupan Total April 2023"
                if is_deu
                else "0 Reaktor Aktif · Tanpa Armada Nuklir IAEA"
            )

            st.markdown(
                f'<div class="ins-head-row">'
                f'  <h2 class="ins-country-title">{html.escape(indo_name)} ({html.escape(selected_code)})</h2>'
                f'  <span class="ins-sim-badge" style="--sim-badge-bg:{COLOR_AGING_MID};">{badge_text}</span>'
                f"</div>"
                f'<p class="ins-subtitle">{html.escape(subtitle_txt)}</p>',
                unsafe_allow_html=True,
            )

            st.markdown(
                f'<div class="ins-metric-strip">'
                f'  <div class="ins-metric-cell">'
                f'    <p class="ins-metric-label">Intensitas Karbon</p>'
                f'    <div class="ins-metric-val-row">'
                f'      <span class="ins-status-sq" style="background:{ci_color};"></span>'
                f'      <span class="ins-metric-val">{_format_number(ci_val, 0) if has_ci else "-"}</span>'
                f"    </div>"
                f'    <span class="ins-metric-unit">gCO2/kWh</span>'
                f"  </div>"
                f'  <div class="ins-metric-cell">'
                f'    <p class="ins-metric-label">Pangsa Fosil</p>'
                f'    <div class="ins-metric-val-row">'
                f'      <span class="ins-metric-val">{fossil_pct:.0f}%</span>'
                f"    </div>"
                f'    <div class="slim-track"><div class="slim-fill" style="width:{min(100.0, max(0.0, fossil_pct)):.1f}%;background:{COLOR_RISK_HIGH};"></div></div>'
                f"  </div>"
                f'  <div class="ins-metric-cell">'
                f'    <p class="ins-metric-label">Terbarukan</p>'
                f'    <div class="ins-metric-val-row">'
                f'      <span class="ins-metric-val">{renew_pct:.0f}%</span>'
                f"    </div>"
                f'    <div class="slim-track"><div class="slim-fill" style="width:{min(100.0, max(0.0, renew_pct)):.1f}%;background:{COLOR_CLEAN_GRID};"></div></div>'
                f"  </div>"
                f"</div>",
                unsafe_allow_html=True,
            )

            fra_row = global_carbon.loc[global_carbon["country_iso3"].eq("FRA")]
            fra_ci = (
                _number(fra_row.iloc[0]["carbon_intensity_gco2_kwh"], default=BENCHMARK_FRANCE_CI)
                if not fra_row.empty
                else BENCHMARK_FRANCE_CI
            )
            deu_row = global_carbon.loc[global_carbon["country_iso3"].eq("DEU")]
            deu_ci = (
                _number(deu_row.iloc[0]["carbon_intensity_gco2_kwh"], default=BENCHMARK_GERMANY_CI)
                if not deu_row.empty
                else BENCHMARK_GERMANY_CI
            )

            if has_ci:
                st.markdown(
                    '<p class="ins-section-label">vs. Benchmark Jaringan (gCO2/kWh)</p>',
                    unsafe_allow_html=True,
                )
                max_bm = max(ci_val, fra_ci, deu_ci, WORLD_CARBON_REFERENCE, 1.0)
                bm_rows: list[tuple[str, float, float, str, str]] = [
                    (f"{indo_name} (0 unit)", ci_val, max_bm, ci_color, f"{ci_val:.0f}"),
                    ("Prancis (57 unit)", fra_ci, max_bm, COLOR_CLEAN_GRID, f"{fra_ci:.0f}"),
                ]
                if not is_deu:
                    bm_rows.append(("Jerman (Phase-Out)", deu_ci, max_bm, COLOR_AGING_MID, f"{deu_ci:.0f}"))
                bm_rows.append(("Rata-Rata Dunia", WORLD_CARBON_REFERENCE, max_bm, COLOR_NEUTRAL, "458"))
                _render_slim_bar_rows(bm_rows)

            ratio_fra = (ci_val / fra_ci) if (has_ci and fra_ci > 0) else 0.0
            if is_deu:
                note_html = (
                    f"<strong>Bukti Empiris Phase-Out:</strong> Meski terbarukan mencapai "
                    f'<span class="mono">{renew_pct:.1f}%</span>, ketiadaan beban dasar nuklir membuat '
                    f'emisi Jerman bertahan di <span class="mono">{ci_val:.0f} gCO2/kWh</span> '
                    f'(<span class="mono">{ratio_fra:.1f}x</span> Prancis).'
                )
            else:
                note_html = (
                    f"<strong>Konteks Non-Nuklir:</strong> {html.escape(indo_name)} memiliki "
                    f'<span class="mono">0</span> reaktor aktif IAEA dengan emisi '
                    f'<span class="mono">{_format_number(ci_val, 0)} gCO2/kWh</span>; '
                    f"pilih negara berarmada nuklir untuk menguji simulasi pensiun reaktor."
                )
            st.markdown(f'<div class="priority-box">{note_html}</div>', unsafe_allow_html=True)

            st.button(
                "Tinjau Bukti Integritas Data & Audit →",
                key="ins_non_nuc_goto_audit",
                type="primary",
                on_click=_set_active_view,
                args=(VIEW_AUDIT_RBAC,),
                width="stretch",
                wrap=True,
            )
            return sim_map_override

        # ---- NEGARA BERARMADA NUKLIR ATAU GLOBAL ----
        if selected_code == "GLOBAL":
            subject_summary = year_summary.loc[year_summary["total_units"].gt(0)].copy()
            if subject_summary.empty:
                subject_summary = year_summary.copy()
            subject_title = f"Global ({op_country_count} Negara)"
            subject_short = "Global"
        else:
            subject_summary = year_summary.loc[
                year_summary["country_iso3"].eq(selected_code)
            ].copy()
            raw_nm = (
                str(subject_summary.iloc[0]["country_name"])
                if not subject_summary.empty
                else selected_code
            )
            subject_short = _display_country_name(selected_code, raw_nm)
            subject_title = f"{subject_short} ({selected_code})"

        if subject_summary.empty:
            _empty_state("Belum ada data armada nuklir untuk cakupan yang dipilih.")
            return sim_map_override

        sub_agg = subject_summary.groupby(["country_iso3", "country_name"], as_index=False).agg(
            total_units=("total_units", "sum"),
            total_capacity_gwe=("total_capacity_gwe", "sum"),
            total_units_over_40y=("total_units_over_40y", "sum"),
            capacity_at_risk_gwe=("capacity_at_risk_gwe", "sum"),
            units_under_30_years=("units_under_30_years", "sum"),
            units_30_to_40_years=("units_30_to_40_years", "sum"),
            units_over_40_years=("units_over_40_years", "sum"),
            nuclear_share_pct=("nuclear_share_pct", "first"),
            carbon_intensity_gco2_kwh=("carbon_intensity_gco2_kwh", "first"),
            total_generation_twh=("total_generation_twh", "first"),
        )

        total_units = int(sub_agg["total_units"].sum())
        total_cap = float(sub_agg["total_capacity_gwe"].sum())
        units_over_40 = int(sub_agg["total_units_over_40y"].sum())
        risk_cap_40 = float(sub_agg["capacity_at_risk_gwe"].sum())
        u_under_30 = int(sub_agg["units_under_30_years"].fillna(0).sum())
        u_30_40 = int(sub_agg["units_30_to_40_years"].fillna(0).sum())
        aged_unit_pct = (units_over_40 / total_units * 100.0) if total_units > 0 else 0.0

        # Baseline CI & Nuclear share tertimbang pembangkitan (ZeroDivisionError-safe)
        ci_ser = pd.to_numeric(sub_agg["carbon_intensity_gco2_kwh"], errors="coerce")
        nuc_ser = pd.to_numeric(sub_agg["nuclear_share_pct"], errors="coerce")
        gen_w = pd.to_numeric(sub_agg["total_generation_twh"], errors="coerce")

        has_valid_ci = bool(ci_ser.notna().any())
        if has_valid_ci:
            w_ci = ci_ser.notna() & gen_w.notna() & gen_w.gt(0)
            baseline_ci = (
                float((ci_ser[w_ci] * gen_w[w_ci]).sum() / gen_w[w_ci].sum())
                if w_ci.any()
                else float(ci_ser.dropna().mean())
            )
        else:
            baseline_ci = float("nan")

        has_valid_nuc = bool(nuc_ser.notna().any())
        if has_valid_nuc:
            w_nuc = nuc_ser.notna() & gen_w.notna() & gen_w.gt(0)
            nuclear_share = (
                float((nuc_ser[w_nuc] * gen_w[w_nuc]).sum() / gen_w[w_nuc].sum())
                if w_nuc.any()
                else float(nuc_ser.dropna().mean())
            )
        else:
            nuclear_share = 0.0

        is_sim_active = active_policy != POLICY_BASELINE

        # Hitung skenario bila simulasi aktif
        sim_totals: dict[str, float | int] = {}
        sim_delta_ci = 0.0
        sim_proj_ci = baseline_ci
        sim_retired_gwe = risk_cap_40
        sim_delta_pct = 0.0
        if is_sim_active:
            policy_spec = POLICY_MAP[active_policy]
            _, sim_totals = _calculate_retirement_scenario(
                snapshot["plants"],
                subject_summary,
                year=year,
                retirement_age=active_age,
                scenario=policy_spec["scenario"],
            )
            sim_proj_ci = _number(sim_totals.get("projected_ci"), default=0.0)
            sim_delta_ci = _number(sim_totals.get("delta_ci"), default=0.0)
            sim_retired_gwe = _number(sim_totals.get("retired_capacity_gwe"), default=0.0)
            sim_base_ci = _number(sim_totals.get("baseline_ci"), default=0.0)
            if has_valid_ci and sim_base_ci > 0:
                baseline_ci = sim_base_ci
                sim_delta_pct = sim_delta_ci / sim_base_ci * 100.0
            else:
                sim_delta_pct = 0.0

            sim_map_override = {
                "active": bool(has_valid_ci and selected_code != "GLOBAL"),
                "iso3": selected_code,
                "label": subject_short,
                "projected_ci": sim_proj_ci,
                "delta_ci": sim_delta_ci,
                "policy_label": policy_spec["short_label"],
                "age": active_age,
            }

        # Header Inspektor (Image 1 vs Image 3)
        if is_sim_active:
            sim_badge_color = (
                COLOR_RISK_HIGH
                if (has_valid_ci and (sim_proj_ci > WORLD_CARBON_REFERENCE or sim_delta_ci >= 50.0))
                else (
                    COLOR_AGING_MID
                    if (has_valid_ci and sim_delta_ci >= 10.0)
                    else COLOR_CLEAN_GRID
                )
            )
            st.markdown(
                f'<div class="ins-head-row">'
                f'  <h2 class="ins-country-title">{html.escape(subject_title)}</h2>'
                f'  <span class="ins-sim-badge" style="--sim-badge-bg:{sim_badge_color};">SIMULASI AKTIF</span>'
                f"</div>"
                f'<p class="ins-subtitle"><span class="mono">{total_units:,}</span> Reaktor Aktif &middot; '
                f'<span class="mono">{total_cap:.1f} GW(e)</span></p>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                f'<div class="ins-head-row">'
                f'  <h2 class="ins-country-title">{html.escape(subject_title)}</h2>'
                f"</div>"
                f'<p class="ins-subtitle"><span class="mono">{total_units:,}</span> Reaktor Aktif &middot; '
                f'<span class="mono">{total_cap:.1f} GW(e)</span></p>',
                unsafe_allow_html=True,
            )

        # ---- KARTU 3 METRIK RINGKAS (Selalu tampil saat Baseline; tampil saat Simulasi bila ringkas) ----
        if not is_sim_active:
            ci_sq_color = _ci_semantic_color(baseline_ci) if has_valid_ci else COLOR_NEUTRAL
            st.markdown(
                f'<div class="ins-metric-strip">'
                f'  <div class="ins-metric-cell">'
                f'    <p class="ins-metric-label">Intensitas Karbon</p>'
                f'    <div class="ins-metric-val-row">'
                f'      <span class="ins-status-sq" style="background:{ci_sq_color};"></span>'
                f'      <span class="ins-metric-val">{_format_number(baseline_ci, 0) if has_valid_ci else "-"}</span>'
                f"    </div>"
                f'    <span class="ins-metric-unit">gCO2/kWh</span>'
                f"  </div>"
                f'  <div class="ins-metric-cell">'
                f'    <p class="ins-metric-label">Pangsa Nuklir</p>'
                f'    <div class="ins-metric-val-row">'
                f'      <span class="ins-metric-val">{f"{nuclear_share:.0f}%" if has_valid_nuc else "-"}</span>'
                f"    </div>"
                f'    <div class="slim-track"><div class="slim-fill" style="width:{min(100.0, max(0.0, nuclear_share)):.1f}%;background:{COLOR_ACCENT_BRAND};"></div></div>'
                f"  </div>"
                f'  <div class="ins-metric-cell">'
                f'    <p class="ins-metric-label">Usia &gt;40 Thn</p>'
                f'    <div class="ins-metric-val-row">'
                f'      <span class="ins-metric-val">{aged_unit_pct:.0f}%</span>'
                f"    </div>"
                f'    <div class="slim-track"><div class="slim-fill" style="width:{min(100.0, max(0.0, aged_unit_pct)):.1f}%;background:{COLOR_AGING_MID};"></div></div>'
                f"  </div>"
                f"</div>",
                unsafe_allow_html=True,
            )

        # ---- KONTROL SIMULASI PENSIUN ----
        st.markdown('<p class="ins-section-label">Simulasi Pensiun Reaktor</p>', unsafe_allow_html=True)
        st.markdown('<p class="ins-control-kicker">Batas Usia</p>', unsafe_allow_html=True)
        age_cols = st.columns(3, gap="small")
        for col, age_val in zip(age_cols, (40, 50, 60)):
            with col:
                st.button(
                    f"{age_val} Thn",
                    key=f"ins_age_{age_val}",
                    type="primary" if active_age == age_val else "secondary",
                    on_click=_set_age_limit,
                    args=(age_val,),
                    width="stretch",
                    wrap=True,
                )

        st.markdown('<p class="ins-control-kicker">Kebijakan Pengganti</p>', unsafe_allow_html=True)
        pol_r1 = st.columns(2, gap="small")
        pol_r2 = st.columns(2, gap="small")
        pol_slots = [*pol_r1, *pol_r2]
        for col, spec in zip(pol_slots, POLICY_SPECS):
            with col:
                st.button(
                    spec["short_label"],
                    key=f"ins_pol_{spec['code'].lower()}",
                    type="primary" if active_policy == spec["code"] else "secondary",
                    on_click=_set_policy,
                    args=(spec["code"],),
                    width="stretch",
                    wrap=True,
                )

        # ---- BAGIAN BAWAH INSPEKTOR: BASELINE (Image 1) vs SIMULASI AKTIF (Image 3) ----
        if not is_sim_active:
            st.markdown(
                '<p class="ins-section-label" style="margin-top:0.95rem;">Armada menurut Usia &amp; Teknologi</p>',
                unsafe_allow_html=True,
            )
            non_risk_cap = max(0.0, total_cap - risk_cap_40)
            non_risk_units = u_under_30 + u_30_40
            cap_30_40 = (
                non_risk_cap * (u_30_40 / non_risk_units)
                if non_risk_units > 0
                else 0.0
            )
            cap_under_30 = max(0.0, non_risk_cap - cap_30_40)

            fleet_rows: list[tuple[str, float, float, str, str]] = [
                ("Usia >40 Thn", risk_cap_40, max(total_cap, 1.0), COLOR_AGING_MID, f"{risk_cap_40:.1f} GW"),
                ("Usia 30–40 Thn", cap_30_40, max(total_cap, 1.0), COLOR_LOW_CARBON, f"{cap_30_40:.1f} GW"),
                ("Usia <30 Thn", cap_under_30, max(total_cap, 1.0), COLOR_CLEAN_GRID, f"{cap_under_30:.1f} GW"),
            ]

            # Tambahkan teknologi reaktor teratas untuk cakupan aktif
            fd = snapshot["fleet_detail"]
            fd_scope = fd.loc[fd["vintage_year"].eq(year)].copy()
            if selected_code != "GLOBAL":
                fd_scope = fd_scope.loc[fd_scope["country_iso3"].eq(selected_code)]
            if filters["reactor_types"]:
                fd_scope = fd_scope.loc[fd_scope["reactor_code"].isin(filters["reactor_types"])]
            if not fd_scope.empty:
                tech_top = (
                    fd_scope.groupby("reactor_code", as_index=False)
                    .agg(cap=("total_capacity_gwe", "sum"), units=("total_units", "sum"))
                    .sort_values(["cap", "units"], ascending=[False, False])
                    .head(2)
                )
                for _, trow in tech_top.iterrows():
                    t_cap = float(trow["cap"])
                    t_code = str(trow["reactor_code"])
                    fleet_rows.append(
                        (f"Armada {t_code}", t_cap, max(total_cap, 1.0), COLOR_ACCENT_BRAND, f"{t_cap:.1f} GW")
                    )

            _render_slim_bar_rows(fleet_rows)
            st.markdown(
                '<p class="eds-micro-note">Pilih salah satu opsi <strong>Kebijakan Pengganti</strong> '
                "di atas untuk langsung melihat proyeksi lonjakan intensitas karbon dan benchmark jaringan.</p>",
                unsafe_allow_html=True,
            )
        else:
            # Image 3: Solid Deep Navy Projected Carbon Shift Card
            delta_bg = (
                COLOR_RISK_HIGH
                if (has_valid_ci and (sim_proj_ci > WORLD_CARBON_REFERENCE or sim_delta_ci >= 50.0))
                else (COLOR_AGING_MID if (has_valid_ci and sim_delta_ci >= 10.0) else COLOR_CLEAN_GRID)
            )
            policy_label = POLICY_MAP[active_policy]["short_label"]
            if has_valid_ci:
                sign_ci = "+" if sim_delta_ci >= 0 else ""
                sign_pct = "+" if sim_delta_pct >= 0 else ""
                navy_body = (
                    f'<div class="navy-shift-row">'
                    f'  <div><span class="navy-shift-nums">{baseline_ci:.0f} &rarr; {sim_proj_ci:.0f}</span>'
                    f'  <span class="navy-shift-unit">gCO2/kWh</span></div>'
                    f'  <span class="navy-delta-pill" style="--delta-bg:{delta_bg};">'
                    f"  {sign_ci}{sim_delta_ci:.0f} ({sign_pct}{sim_delta_pct:.0f}%)</span>"
                    f"</div>"
                )
            else:
                navy_body = (
                    f'<div class="navy-shift-row">'
                    f'  <span class="navy-shift-nums">{sim_retired_gwe:.1f} GW(e)</span>'
                    f'  <span class="navy-delta-pill" style="--delta-bg:#475569;">Baseline Ember N/A</span>'
                    f"</div>"
                )

            st.markdown(
                f'<div class="navy-shift-card">'
                f'  <p class="navy-shift-kicker">PROYEKSI PERUBAHAN KARBON &bull; {active_age} THN &bull; {html.escape(policy_label.upper())}</p>'
                f"  {navy_body}"
                f'  <p class="navy-shift-sub">Kapasitas terdampak: {sim_retired_gwe:.1f} GW(e) '
                f'({ _number(sim_totals.get("retired_share_pct"), 0.0):.1f}% armada)</p>'
                f"</div>",
                unsafe_allow_html=True,
            )

            # vs. Grid Benchmarks slim horizontal bars (Image 3)
            if has_valid_ci:
                deu_row = global_carbon.loc[global_carbon["country_iso3"].eq("DEU")]
                deu_actual = (
                    _number(deu_row.iloc[0]["carbon_intensity_gco2_kwh"], default=BENCHMARK_GERMANY_CI)
                    if not deu_row.empty
                    else BENCHMARK_GERMANY_CI
                )
                max_ref = max(baseline_ci, sim_proj_ci, deu_actual, WORLD_CARBON_REFERENCE, 1.0)
                st.markdown(
                    '<p class="ins-section-label">vs. Benchmark Jaringan</p>',
                    unsafe_allow_html=True,
                )
                bench_rows: list[tuple[str, float, float, str, str]] = [
                    ("Baseline Saat Ini", baseline_ci, max_ref, COLOR_CLEAN_GRID if baseline_ci < 100 else "#64748B", f"{baseline_ci:.0f}"),
                    ("Pasca-Pensiun", sim_proj_ci, max_ref, delta_bg, f"{sim_proj_ci:.0f}"),
                    ("Jerman Aktual", deu_actual, max_ref, COLOR_AGING_MID, f"{deu_actual:.0f}"),
                    ("Rata-Rata Dunia", WORLD_CARBON_REFERENCE, max_ref, COLOR_NEUTRAL, "458"),
                ]
                if selected_code != "FRA":
                    bench_rows.insert(
                        0, ("Prancis Aktual", BENCHMARK_FRANCE_CI, max_ref, COLOR_CLEAN_GRID, "41")
                    )
                _render_slim_bar_rows(bench_rows)
                st.markdown(
                    '<p class="eds-micro-note">Acuan faktor emisi: <span class="mono">Nuklir 12</span> '
                    '&middot; <span class="mono">Terbarukan 25</span> &middot; '
                    '<span class="mono">Gas Alam 490 gCO2/kWh</span>.</p>',
                    unsafe_allow_html=True,
                )

            # Priority decision brief (2-3 crisp lines)
            if sim_retired_gwe <= 0.0:
                prio_html = (
                    f'<strong>Prioritas:</strong> Belum ada unit melewati batas '
                    f'<span class="mono">{active_age} thn</span> (<span class="mono">0.0 GW(e)</span>); '
                    f"siapkan evaluasi perpanjangan izin dini sebelum unit memasuki dekade ke-4."
                )
            elif active_policy == POLICY_RENEWABLE:
                prio_html = (
                    f'<strong>Prioritas:</strong> Perpanjangan izin '
                    f'<span class="mono">{units_over_40:,}</span> unit tua atau pembangunan '
                    f'<span class="mono">{sim_retired_gwe:.1f} GW(e)</span> daya bersih beban dasar '
                    f"menahan emisi tetap rendah (<span class=\"mono\">{sim_proj_ci:.0f} gCO2/kWh</span>)."
                )
            else:
                prio_html = (
                    f'<strong>Prioritas:</strong> Perpanjang izin '
                    f'<span class="mono">{units_over_40:,}</span> unit tua, atau bangun terlebih dahulu '
                    f'<span class="mono">{sim_retired_gwe:.1f} GW(e)</span> beban dasar bersih '
                    f'agar emisi tidak melonjak <span class="mono">{sim_delta_ci:+.0f} gCO2/kWh</span>.'
                )
            st.markdown(f'<div class="priority-box">{prio_html}</div>', unsafe_allow_html=True)

            st.button(
                "Tinjau Bukti Integritas Data & Audit →",
                key="ins_goto_audit",
                type="primary",
                on_click=_set_active_view,
                args=(VIEW_AUDIT_RBAC,),
                width="stretch",
                wrap=True,
            )

    return sim_map_override


def _render_world_map_stage(
    snapshot: dict[str, Any],
    filters: dict[str, Any],
    year_summary: pd.DataFrame,
    global_carbon: pd.DataFrame,
    sim_override: dict[str, Any],
    op_country_count: int,
) -> None:
    """Render panggung peta dunia interaktif di kolom kanan (Image 1 & Image 3)."""
    active_layer = str(st.session_state.get("map_layer", MAP_LAYER_CARBON))
    if active_layer not in MAP_LAYERS:
        active_layer = MAP_LAYER_CARBON
        st.session_state["map_layer"] = active_layer

    selected_code = str(st.session_state.get("selected_subject", "FRA"))

    # Baris kontrol atas peta: sakelar lapisan pil di kanan atas + overlay WRI
    ctrl_info, ctrl_pills = st.columns([1.05, 2.25], vertical_alignment="center")
    with ctrl_info:
        if sim_override.get("active"):
            delta_v = _number(sim_override.get("delta_ci"), default=0.0)
            dot_c = COLOR_RISK_HIGH if delta_v >= 50.0 else (COLOR_AGING_MID if delta_v >= 10.0 else COLOR_CLEAN_GRID)
            st.markdown(
                f'<div class="map-sim-callout">'
                f'  <span class="map-sim-dot" style="background:{dot_c};"></span>'
                f'  <span>{html.escape(str(sim_override["label"]))} &middot; '
                f'Simulasi <span class="mono">{delta_v:+.0f} gCO2/kWh</span></span>'
                f"</div>",
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<p class="eds-micro-note" style="margin:0;">'
                "Klik negara pada peta atau pil di bawah untuk melihat detail.</p>",
                unsafe_allow_html=True,
            )

    with ctrl_pills:
        p_cols = st.columns([1.22, 1.0, 1.0], gap="small")
        for col, layer_name in zip(p_cols, MAP_LAYERS):
            with col:
                st.button(
                    layer_name,
                    key=f"map_layer_btn_{layer_name}",
                    type="primary" if active_layer == layer_name else "secondary",
                    on_click=_set_map_layer,
                    args=(layer_name,),
                    width="stretch",
                    wrap=True,
                )

    sub_left, sub_right = st.columns([2.2, 1.1], vertical_alignment="center")
    with sub_left:
        if active_layer == MAP_LAYER_CARBON:
            carbon_scope = st.radio(
                "Tampilkan negara:",
                options=["Semua Negara", "Berarmada Nuklir", "Tanpa Reaktor"],
                horizontal=True,
                key="map_carbon_scope",
                label_visibility="collapsed",
            )
        else:
            carbon_scope = "Berarmada Nuklir"
    with sub_right:
        show_plants = st.checkbox(
            "Titik PLTN Aktif (WRI)",
            key="map_show_plants",
        )

    # Susun dataframe choropleth sesuai lapisan aktif
    if active_layer == MAP_LAYER_CARBON and not global_carbon.empty:
        map_df = global_carbon.copy()
        if carbon_scope == "Berarmada Nuklir":
            map_df = map_df.loc[map_df["has_nuclear_fleet"]]
        elif carbon_scope == "Tanpa Reaktor":
            map_df = map_df.loc[~map_df["has_nuclear_fleet"]]

        # Terapkan nilai simulasi langsung ke negara yang sedang disimulasikan pada peta!
        map_df["plot_value"] = map_df["carbon_intensity_gco2_kwh"]
        if sim_override.get("active") and math.isfinite(_number(sim_override.get("projected_ci"), float("nan"))):
            mask_sim = map_df["country_iso3"].eq(sim_override["iso3"])
            map_df.loc[mask_sim, "plot_value"] = float(sim_override["projected_ci"])

        colorscale = [[0.0, "#0D9488"], [0.48, "#D97706"], [1.0, "#B91C1C"]]
        colorbar_title = "gCO2/kWh"
        zmin, zmax = 0.0, 720.0
    else:
        if year_summary.empty:
            _empty_state("Belum ada data armada nuklir untuk ditampilkan pada peta.")
            return
        map_df = year_summary.groupby(["country_iso3", "country_name"], as_index=False).agg(
            total_units=("total_units", "sum"),
            total_capacity_gwe=("total_capacity_gwe", "sum"),
            total_units_over_40y=("total_units_over_40y", "sum"),
            capacity_at_risk_gwe=("capacity_at_risk_gwe", "sum"),
            carbon_intensity_gco2_kwh=("carbon_intensity_gco2_kwh", "first"),
        )
        map_df["has_nuclear_fleet"] = map_df["total_units"].gt(0)
        map_df["nuclear_status_detail"] = [
            (
                f"ADA REAKTOR NUKLIR ({int(u)} unit · {float(cap):.1f} GW(e))"
                if int(u) > 0
                else "KONSTRUKSI / 0 UNIT AKTIF IAEA"
            )
            for u, cap in zip(map_df["total_units"], map_df["total_capacity_gwe"])
        ]
        if active_layer == MAP_LAYER_AGING:
            map_df["plot_value"] = map_df["capacity_at_risk_gwe"]
            colorscale = [[0.0, "#E0F2FE"], [0.45, "#D97706"], [1.0, "#B91C1C"]]
            colorbar_title = "GW(e) >40 Thn"
        else:
            map_df["plot_value"] = map_df["total_capacity_gwe"]
            colorscale = [[0.0, "#E0F2FE"], [1.0, "#0369A1"]]
            colorbar_title = "Kapasitas GW(e)"
        zmin, zmax = None, None

    choropleth_df = map_df.dropna(subset=["plot_value"]).copy()
    if choropleth_df.empty:
        _empty_state("Tidak ada negara dengan data valid pada kombinasi filter peta saat ini.")
        return

    choropleth_df["aging_pct"] = (
        choropleth_df["total_units_over_40y"]
        / choropleth_df["total_units"].where(choropleth_df["total_units"].gt(0))
        * 100.0
    ).fillna(0.0)
    choropleth_df["carbon_disp"] = choropleth_df["carbon_intensity_gco2_kwh"].map(
        lambda v: f"{float(v):.1f} gCO2/kWh" if pd.notna(v) and math.isfinite(float(v)) else "Tidak tersedia"
    )

    # Garis tepi tegas pada negara terpilih & negara berarmada nuklir aktif
    line_colors: list[str] = []
    line_widths: list[float] = []
    for iso, has_nuc in zip(choropleth_df["country_iso3"], choropleth_df["has_nuclear_fleet"]):
        if str(iso) == selected_code:
            line_colors.append("#0F172A")
            line_widths.append(2.2)
        elif bool(has_nuc):
            line_colors.append("#1E293B")
            line_widths.append(1.1)
        else:
            line_colors.append("#CBD5E1")
            line_widths.append(0.5)

    choropleth_kwargs: dict[str, Any] = dict(
        locations=choropleth_df["country_iso3"],
        locationmode="ISO-3",
        z=choropleth_df["plot_value"],
        colorscale=colorscale,
        marker_line_color=line_colors,
        marker_line_width=line_widths,
        colorbar=dict(
            title=dict(
                text=colorbar_title,
                font=dict(family=FONT_SANS, size=13, color=COLOR_TEXT_SECONDARY),
            ),
            thickness=12,
            len=0.72,
            outlinewidth=0,
            x=1.01,
            tickfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_LABEL),
        ),
        customdata=choropleth_df[
            [
                "country_name",
                "country_iso3",
                "nuclear_status_detail",
                "total_capacity_gwe",
                "total_units",
                "total_units_over_40y",
                "aging_pct",
                "capacity_at_risk_gwe",
                "carbon_disp",
            ]
        ].values,
        hovertemplate=(
            "<b>%{customdata[0]} (%{customdata[1]})</b><br>"
            "<b>%{customdata[2]}</b><br>"
            "Intensitas Karbon: %{customdata[8]}<br>"
            "Kapasitas Aktif: %{customdata[3]:.1f} GW(e) (%{customdata[4]:.0f} unit)<br>"
            "Usia &gt;40 Thn: %{customdata[5]:.0f} unit (%{customdata[6]:.1f}%) &middot; "
            "Berisiko: %{customdata[7]:.1f} GW(e)<extra></extra>"
        ),
        name=active_layer,
    )
    if zmin is not None and zmax is not None:
        choropleth_kwargs["zmin"] = zmin
        choropleth_kwargs["zmax"] = zmax

    fig_map = go.Figure(go.Choropleth(**choropleth_kwargs))

    # Overlay titik lokasi PLTN aktif WRI hanya pada negara dengan total_units > 0
    active_nuclear_isos = set(
        choropleth_df.loc[choropleth_df["has_nuclear_fleet"], "country_iso3"].astype(str).tolist()
    )
    plotted_plants = 0
    plants_df = snapshot.get("plants", pd.DataFrame())
    if show_plants and not plants_df.empty and active_nuclear_isos:
        scoped_plants = plants_df.loc[plants_df["country_iso3"].isin(active_nuclear_isos)].copy()
        scoped_plants["latitude"] = pd.to_numeric(scoped_plants["latitude"], errors="coerce")
        scoped_plants["longitude"] = pd.to_numeric(scoped_plants["longitude"], errors="coerce")
        scoped_plants["capacity_gwe"] = pd.to_numeric(scoped_plants["capacity_gwe"], errors="coerce").fillna(0.0)
        scoped_plants = scoped_plants.dropna(subset=["latitude", "longitude"])
        scoped_plants = scoped_plants.loc[
            scoped_plants["latitude"].between(-90.0, 90.0)
            & scoped_plants["longitude"].between(-180.0, 180.0)
        ]
        if not scoped_plants.empty:
            plotted_plants = len(scoped_plants)
            scoped_plants["comm_str"] = scoped_plants["commissioning_year"].map(
                lambda y: str(int(float(y))) if pd.notna(y) and str(y).strip() != "" else "Tidak tercatat"
            )
            fig_map.add_trace(
                go.Scattergeo(
                    lat=scoped_plants["latitude"],
                    lon=scoped_plants["longitude"],
                    mode="markers",
                    name="Lokasi PLTN Aktif",
                    marker=dict(
                        size=7,
                        color=COLOR_TEXT_PRIMARY,
                        opacity=0.88,
                        line=dict(width=1.2, color="#FFFFFF"),
                    ),
                    customdata=scoped_plants[
                        ["plant_name", "country_iso3", "capacity_gwe", "comm_str"]
                    ].values,
                    hovertemplate=(
                        "<b>%{customdata[0]}</b> (%{customdata[1]})<br>"
                        "Kapasitas: %{customdata[2]:.2f} GW(e)<br>"
                        "Tahun Komisioning: %{customdata[3]}<extra></extra>"
                    ),
                    showlegend=False,
                )
            )

    geo_cfg: dict[str, Any] = dict(
        projection_type="natural earth",
        showframe=False,
        showcoastlines=True,
        coastlinecolor="#CBD5E1",
        showcountries=True,
        countrycolor="#E2E8F0",
        showland=True,
        landcolor="#EEF2F6",
        showocean=True,
        oceancolor="#F8FAFC",
        bgcolor="rgba(0,0,0,0)",
    )
    if filters["region"] != "Semua wilayah":
        geo_cfg["fitbounds"] = "locations"
    else:
        geo_cfg["lataxis_range"] = [-56, 76]

    fig_map.update_layout(
        title=None,
        height=520,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=FONT_SANS, size=14, color=COLOR_TEXT_PRIMARY),
        margin=dict(l=0, r=0, t=4, b=4),
        geo=geo_cfg,
        hoverlabel=dict(
            bgcolor=COLOR_BG_SURFACE,
            bordercolor=COLOR_BORDER_STRONG,
            font=dict(family=FONT_SANS, size=13.5, color=COLOR_TEXT_PRIMARY),
        ),
    )
    st.plotly_chart(
        fig_map,
        key="eds_world_map_chart",
        width="stretch",
        theme=None,
        config=PLOTLY_CONFIG,
        on_select=_on_map_country_select,
        selection_mode="points",
    )

    # Baris tombol cepat fokus negara di bawah peta (Image 3)
    quick_items = (
        ("GLOBAL", f"Global ({op_country_count})"),
        ("FRA", "Prancis"),
        ("USA", "Amerika Serikat"),
        ("JPN", "Jepang"),
        ("DEU", "Jerman (DEU)"),
    )
    q_cols = st.columns(5, gap="small")
    for col, (q_code, q_label) in zip(q_cols, quick_items):
        with col:
            st.button(
                q_label,
                key=f"quick_pill_{q_code.lower()}",
                type="primary" if selected_code == q_code else "secondary",
                on_click=_set_subject,
                args=(q_code,),
                width="stretch",
                wrap=True,
            )

    nuc_cnt = int(choropleth_df["has_nuclear_fleet"].sum())
    non_cnt = len(choropleth_df) - nuc_cnt
    st.markdown(
        f'<p class="eds-chart-note">Menampilkan <span class="mono">{len(choropleth_df)}</span> negara '
        f'(<span class="mono">{nuc_cnt}</span> berarmada nuklir bergaris batas gelap + '
        f'<span class="mono">{plotted_plants}</span> titik PLTN aktif, '
        f'<span class="mono">{non_cnt}</span> tanpa reaktor aktif termasuk Jerman). '
        f"Klik negara mana pun pada peta untuk membuka profilnya di panel kiri.</p>",
        unsafe_allow_html=True,
    )


@st.fragment
def _render_carbon_comparison_chart(
    global_carbon: pd.DataFrame,
    filters: dict[str, Any],
) -> None:
    """Fragment grafik perbandingan intensitas karbon yang membedakan tegas Nuklir vs Non-Nuklir."""
    with st.container(border=True):
        st.markdown(
            '<p class="eds-chart-title">Intensitas Karbon: Berarmada Nuklir vs Tanpa Reaktor</p>'
            '<p class="eds-chart-subtitle">Batang solid biru baja menunjukkan negara berarmada nuklir aktif; '
            'batang arsir diagonal merah menunjukkan negara tanpa reaktor nuklir termasuk Jerman.</p>',
            unsafe_allow_html=True,
        )

        if global_carbon.empty or "carbon_intensity_gco2_kwh" not in global_carbon.columns:
            _empty_state("Belum ada data intensitas karbon Ember untuk cakupan ini.")
            return

        valid_carbon = global_carbon.dropna(subset=["carbon_intensity_gco2_kwh"]).copy()
        if valid_carbon.empty:
            _empty_state("Belum ada data intensitas karbon Ember untuk cakupan ini.")
            return

        nuc_all = valid_carbon.loc[valid_carbon["has_nuclear_fleet"]]
        non_nuc_all = valid_carbon.loc[~valid_carbon["has_nuclear_fleet"]]
        avg_nuc = float(nuc_all["carbon_intensity_gco2_kwh"].mean()) if not nuc_all.empty else float("nan")
        avg_non = float(non_nuc_all["carbon_intensity_gco2_kwh"].mean()) if not non_nuc_all.empty else float("nan")

        st.markdown(
            f'<div class="eds-notice" style="margin:0.2rem 0 0.7rem 0;padding:9px 13px;background:#F8FAFC;">'
            f'Rata-rata <span class="mono">{filters["year"]}</span>: '
            f'<strong style="color:{COLOR_ACCENT_BRAND};">Berarmada Nuklir</strong> '
            f'(<span class="mono">{len(nuc_all)}</span> negara) = '
            f'<strong class="mono">{_format_number(avg_nuc, 1)} gCO2/kWh</strong> &nbsp;|&nbsp; '
            f'<strong style="color:{COLOR_RISK_HIGH};">Tanpa Reaktor</strong> '
            f'(<span class="mono">{len(non_nuc_all)}</span> negara) = '
            f'<strong class="mono">{_format_number(avg_non, 1)} gCO2/kWh</strong>'
            f"</div>",
            unsafe_allow_html=True,
        )

        view_mode = st.radio(
            "Tampilan Emisi:",
            options=[
                "Benchmark Nuklir vs Non-Nuklir (termasuk Jerman)",
                "Top 12 Emisi Tertinggi (Semua Negara)",
                "Hanya Negara Berarmada Nuklir",
            ],
            index=0,
            horizontal=True,
            key="carbon_comparison_view_mode",
            label_visibility="collapsed",
        )

        if view_mode == "Hanya Negara Berarmada Nuklir":
            subset = (
                nuc_all.sort_values(["carbon_intensity_gco2_kwh", "country_iso3"], ascending=[False, True])
                .head(12)
                .copy()
            )
        elif view_mode == "Top 12 Emisi Tertinggi (Semua Negara)":
            subset = (
                valid_carbon.sort_values(["carbon_intensity_gco2_kwh", "country_iso3"], ascending=[False, True])
                .head(12)
                .copy()
            )
        else:
            bench = valid_carbon.loc[valid_carbon["country_iso3"].isin(_CARBON_BENCHMARK_ISOS)].copy()
            if len(bench) < 6:
                top_n = nuc_all.sort_values("carbon_intensity_gco2_kwh", ascending=False).head(6)
                top_nn = non_nuc_all.sort_values("carbon_intensity_gco2_kwh", ascending=False).head(6)
                bench = pd.concat([bench, top_n, top_nn], ignore_index=True).drop_duplicates(
                    subset=["country_iso3"]
                )
            subset = (
                bench.sort_values(["carbon_intensity_gco2_kwh", "country_iso3"], ascending=[False, True])
                .head(12)
                .copy()
            )

        if subset.empty:
            _empty_state("Tidak ada data pada pilihan tampilan ini.")
            return

        subset["y_label"] = [
            _short_country_label(str(name), str(iso))
            for iso, name in zip(subset["country_iso3"], subset["country_name"])
        ]
        subset["bar_text"] = [
            (
                f"{float(ci):.0f} ({int(u)} unit)"
                if int(u) > 0
                else (
                    f"{float(ci):.0f} (0 · Phase-Out)"
                    if str(iso) == "DEU"
                    else f"{float(ci):.0f} (0 unit)"
                )
            )
            for iso, ci, u in zip(
                subset["country_iso3"],
                subset["carbon_intensity_gco2_kwh"],
                subset["total_units"],
            )
        ]

        ordered_labels = subset["y_label"].tolist()
        max_ci = max(float(subset["carbon_intensity_gco2_kwh"].max()), WORLD_CARBON_REFERENCE, 1.0)
        nuc_sub = subset.loc[subset["has_nuclear_fleet"]]
        non_sub = subset.loc[~subset["has_nuclear_fleet"]]

        fig_ci = go.Figure()
        if not nuc_sub.empty:
            fig_ci.add_trace(
                go.Bar(
                    name="Ada Reaktor Nuklir (IAEA)",
                    y=nuc_sub["y_label"],
                    x=nuc_sub["carbon_intensity_gco2_kwh"],
                    orientation="h",
                    marker=dict(color=COLOR_ACCENT_BRAND, line=dict(width=0)),
                    text=nuc_sub["bar_text"],
                    textposition="outside",
                    textfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
                    cliponaxis=False,
                    customdata=nuc_sub[
                        ["country_name", "nuclear_status_detail", "nuclear_share_pct", "fossil_share_pct"]
                    ].values,
                    hovertemplate=(
                        "<b>%{customdata[0]}</b><br>"
                        "<b>%{customdata[1]}</b><br>"
                        "Intensitas karbon: %{x:.1f} gCO2/kWh<br>"
                        "Nuklir: %{customdata[2]:.1f}% · Fosil: %{customdata[3]:.1f}%<extra></extra>"
                    ),
                )
            )
        if not non_sub.empty:
            fig_ci.add_trace(
                go.Bar(
                    name="Tanpa Reaktor Nuklir (0 unit)",
                    y=non_sub["y_label"],
                    x=non_sub["carbon_intensity_gco2_kwh"],
                    orientation="h",
                    marker=dict(
                        color="#FEE2E2",
                        line=dict(color=COLOR_RISK_HIGH, width=1.2),
                        pattern=dict(
                            shape="/",
                            bgcolor="#FEE2E2",
                            fgcolor=COLOR_RISK_HIGH,
                            solidity=0.35,
                        ),
                    ),
                    text=non_sub["bar_text"],
                    textposition="outside",
                    textfont=dict(family=FONT_MONO, size=13, color=COLOR_RISK_HIGH),
                    cliponaxis=False,
                    customdata=non_sub[
                        ["country_name", "nuclear_status_detail", "fossil_share_pct", "renewable_share_pct"]
                    ].values,
                    hovertemplate=(
                        "<b>%{customdata[0]}</b><br>"
                        "<b>%{customdata[1]}</b><br>"
                        "Intensitas karbon: %{x:.1f} gCO2/kWh<br>"
                        "Fosil: %{customdata[2]:.1f}% · Terbarukan: %{customdata[3]:.1f}%<extra></extra>"
                    ),
                )
            )

        fig_ci.add_vline(
            x=WORLD_CARBON_REFERENCE,
            line_dash="dot",
            line_color=COLOR_TEXT_SECONDARY,
            line_width=1.5,
            annotation_text="Dunia: 458",
            annotation_position="top right",
            annotation_yshift=6,
            annotation_font=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_SECONDARY),
        )
        fig_ci.update_layout(barmode="overlay")
        style_plotly_chart(
            fig_ci,
            height=500,
            xaxis_grid=True,
            yaxis_grid=False,
            margin_left=158,
            margin_right=142,
            margin_top=52,
            show_legend=True,
            hovermode="y unified",
        )
        fig_ci.update_xaxes(title_text="Intensitas karbon (gCO2/kWh)", range=[0, max_ci * 1.48])
        fig_ci.update_yaxes(
            title_text=None,
            categoryorder="array",
            categoryarray=ordered_labels,
            autorange="reversed",
        )
        st.plotly_chart(
            fig_ci,
            key="eds_carbon_intensity_chart",
            width="stretch",
            theme=None,
            config=PLOTLY_CONFIG,
        )


def _render_lower_analytics_tabs(
    snapshot: dict[str, Any],
    filters: dict[str, Any],
    year_summary: pd.DataFrame,
    global_carbon: pd.DataFrame,
) -> None:
    """Bagian analisis mendalam di bawah panggung utama (Perbandingan Lintas Negara & Matriks 9 Skenario)."""
    st.markdown('<div style="height:0.65rem;"></div>', unsafe_allow_html=True)
    comp_tab, matrix_tab = st.tabs(
        [
            "Perbandingan Negara & Profil Teknologi",
            "Matriks 9 Skenario & Ekspor CSV",
        ]
    )

    with comp_tab:
        if year_summary.empty:
            _empty_state("Belum ada data armada nuklir untuk cakupan filter saat ini.")
        else:
            country_agg = year_summary.groupby(["country_iso3", "country_name"], as_index=False).agg(
                total_units=("total_units", "sum"),
                total_capacity_gwe=("total_capacity_gwe", "sum"),
                total_units_over_40y=("total_units_over_40y", "sum"),
                capacity_at_risk_gwe=("capacity_at_risk_gwe", "sum"),
                carbon_intensity_gco2_kwh=("carbon_intensity_gco2_kwh", "first"),
            )
            c_left, c_right = st.columns(2, gap="medium")
            with c_left:
                with st.container(border=True):
                    st.markdown(
                        '<p class="eds-chart-title">Kapasitas Nuklir per Negara (Top 12)</p>'
                        '<p class="eds-chart-subtitle">Kapasitas operasional dalam GW(e). '
                        "Top 3 negara dengan paparan terbesar disorot secara otomatis.</p>",
                        unsafe_allow_html=True,
                    )
                    top12 = country_agg.sort_values(
                        ["total_capacity_gwe", "country_iso3"], ascending=[False, True]
                    ).head(12).copy()
                    top12["y_label"] = [
                        _short_country_label(str(n), str(i))
                        for n, i in zip(top12["country_name"], top12["country_iso3"])
                    ]
                    ordered_cap = top12["y_label"].tolist()
                    max_cap = max(float(top12["total_capacity_gwe"].max()), 1.0)
                    bar_colors = [
                        COLOR_ACCENT_BRAND if idx < 3 else COLOR_BORDER_STRONG
                        for idx in range(len(top12))
                    ]
                    fig_cap = go.Figure(
                        go.Bar(
                            y=top12["y_label"],
                            x=top12["total_capacity_gwe"],
                            orientation="h",
                            marker=dict(color=bar_colors, line=dict(width=0)),
                            text=top12["total_capacity_gwe"].map(lambda v: f"{v:.1f} GW"),
                            textposition="outside",
                            textfont=dict(
                                family=FONT_MONO,
                                size=13,
                                color=[
                                    COLOR_TEXT_PRIMARY if idx < 3 else COLOR_TEXT_SECONDARY
                                    for idx in range(len(top12))
                                ],
                            ),
                            cliponaxis=False,
                            customdata=top12[
                                ["country_name", "total_units", "total_units_over_40y", "capacity_at_risk_gwe"]
                            ].values,
                            hovertemplate=(
                                "<b>%{customdata[0]}</b><br>"
                                "Kapasitas: %{x:.2f} GW(e) (%{customdata[1]:.0f} unit)<br>"
                                "Usia &gt;40 Thn: %{customdata[2]:.0f} unit (%{customdata[3]:.1f} GW berisiko)"
                                "<extra></extra>"
                            ),
                        )
                    )
                    style_plotly_chart(
                        fig_cap,
                        height=500,
                        xaxis_grid=True,
                        yaxis_grid=False,
                        margin_left=158,
                        margin_right=92,
                        show_legend=False,
                        hovermode="y unified",
                    )
                    fig_cap.update_xaxes(title_text="Kapasitas operasional (GW(e))", range=[0, max_cap * 1.28])
                    fig_cap.update_yaxes(
                        title_text=None,
                        categoryorder="array",
                        categoryarray=ordered_cap,
                        autorange="reversed",
                    )
                    st.plotly_chart(
                        fig_cap,
                        key="eds_fleet_capacity_chart",
                        width="stretch",
                        theme=None,
                        config=PLOTLY_CONFIG,
                    )

            with c_right:
                _render_carbon_comparison_chart(global_carbon, filters)

            # Profil Penuaan Teknologi Reaktor
            aging = snapshot["aging"].copy()
            if not aging.empty:
                aging = aging.loc[aging["vintage_year"].eq(filters["year"])]
                if filters["region"] != "Semua wilayah":
                    aging = aging.loc[aging["region_name"].eq(filters["region"])]
                if filters["reactor_types"]:
                    aging = aging.loc[aging["reactor_code"].isin(filters["reactor_types"])]

            if not aging.empty:
                aging_grouped = aging.groupby(
                    ["country_iso3", "country_name", "reactor_code"], as_index=False
                ).agg(
                    total_units=("total_units", "sum"),
                    units_under_30_years=("units_under_30_years", "sum"),
                    units_30_to_40_years=("units_30_to_40_years", "sum"),
                    units_over_40_years=("units_over_40_years", "sum"),
                )
                reactor_summary = (
                    aging_grouped.groupby("reactor_code", as_index=False)
                    .agg(
                        total_units=("total_units", "sum"),
                        units_under_30=("units_under_30_years", "sum"),
                        units_30_to_40=("units_30_to_40_years", "sum"),
                        units_over_40=("units_over_40_years", "sum"),
                    )
                    .sort_values(["total_units", "reactor_code"], ascending=[False, True])
                )
                reactor_summary["share_over_40_pct"] = (
                    reactor_summary["units_over_40"]
                    / reactor_summary["total_units"].where(reactor_summary["total_units"].gt(0))
                    * 100.0
                ).fillna(0.0)

                country_aging = aging_grouped.groupby(
                    ["country_iso3", "country_name"], as_index=False
                ).agg(total_units=("total_units", "sum"), units_over_40=("units_over_40_years", "sum"))
                country_aging["share_over_40_pct"] = (
                    country_aging["units_over_40"]
                    / country_aging["total_units"].where(country_aging["total_units"].gt(0))
                    * 100.0
                ).fillna(0.0)
                top_oldest = (
                    country_aging.loc[country_aging["units_over_40"].gt(0)]
                    .sort_values(["units_over_40", "share_over_40_pct", "country_iso3"], ascending=[False, False, True])
                    .head(10)
                    .copy()
                )

                ag_left, ag_right = st.columns(2, gap="medium")
                with ag_left:
                    with st.container(border=True):
                        st.markdown(
                            '<p class="eds-chart-title">Distribusi Usia per Tipe Teknologi Reaktor</p>'
                            '<p class="eds-chart-subtitle">Komposisi unit operasional (&lt;30, 30–40, &gt;40 tahun) '
                            "lintas PWR, PHWR, BWR, dan tipe lainnya.</p>",
                            unsafe_allow_html=True,
                        )
                        ordered_tech = reactor_summary["reactor_code"].tolist()
                        max_tech = max(float(reactor_summary["total_units"].max()), 1.0)
                        fig_tech = go.Figure()
                        for col_n, lbl, clr in (
                            ("units_under_30", "<30 Tahun", COLOR_LOW_CARBON),
                            ("units_30_to_40", "30–40 Tahun", COLOR_AGING_MID),
                            ("units_over_40", ">40 Tahun", COLOR_RISK_HIGH),
                        ):
                            fig_tech.add_trace(
                                go.Bar(
                                    name=lbl,
                                    y=reactor_summary["reactor_code"],
                                    x=reactor_summary[col_n],
                                    orientation="h",
                                    marker=dict(color=clr, line=dict(width=0)),
                                    customdata=reactor_summary[["total_units", "share_over_40_pct"]].values,
                                    hovertemplate="%{x:,.0f} unit (Total %{customdata[0]:,.0f} · >40 thn: %{customdata[1]:.1f}%)",
                                )
                            )
                        tech_ann = [
                            dict(
                                x=float(r["total_units"]),
                                y=r["reactor_code"],
                                text=f"{int(r['total_units'])}",
                                xanchor="left",
                                xshift=7,
                                showarrow=False,
                                font=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
                            )
                            for _, r in reactor_summary.iterrows()
                        ]
                        fig_tech.update_layout(barmode="stack", annotations=tech_ann)
                        style_plotly_chart(
                            fig_tech,
                            height=460,
                            xaxis_grid=True,
                            yaxis_grid=False,
                            margin_left=72,
                            margin_right=68,
                            hovermode="y unified",
                        )
                        fig_tech.update_xaxes(title_text="Jumlah unit operasional", range=[0, max_tech * 1.22])
                        fig_tech.update_yaxes(
                            title_text=None,
                            categoryorder="array",
                            categoryarray=ordered_tech,
                            autorange="reversed",
                        )
                        st.plotly_chart(
                            fig_tech,
                            key="eds_aging_by_type_chart",
                            width="stretch",
                            theme=None,
                            config=PLOTLY_CONFIG,
                        )

                with ag_right:
                    with st.container(border=True):
                        st.markdown(
                            '<p class="eds-chart-title">Top 10 Negara dengan Unit Tertua (&gt;40 Tahun)</p>'
                            '<p class="eds-chart-subtitle">Jumlah unit melewati usia desain 40 tahun; '
                            "Top 3 negara dengan paparan tertinggi disorot otomatis.</p>",
                            unsafe_allow_html=True,
                        )
                        if top_oldest.empty:
                            _empty_state("Belum ada unit berusia >40 tahun pada cakupan filter ini.")
                        else:
                            top_oldest["y_label"] = [
                                _short_country_label(str(n), str(i))
                                for n, i in zip(top_oldest["country_name"], top_oldest["country_iso3"])
                            ]
                            ordered_old = top_oldest["y_label"].tolist()
                            max_old = max(float(top_oldest["units_over_40"].max()), 1.0)
                            old_colors = [
                                COLOR_RISK_HIGH if idx < 3 else COLOR_BORDER_STRONG
                                for idx in range(len(top_oldest))
                            ]
                            fig_old = go.Figure(
                                go.Bar(
                                    y=top_oldest["y_label"],
                                    x=top_oldest["units_over_40"],
                                    orientation="h",
                                    marker=dict(color=old_colors, line=dict(width=0)),
                                    text=[
                                        f"{int(u)} unit ({p:.0f}%)"
                                        for u, p in zip(top_oldest["units_over_40"], top_oldest["share_over_40_pct"])
                                    ],
                                    textposition="outside",
                                    textfont=dict(
                                        family=FONT_MONO,
                                        size=13,
                                        color=[
                                            COLOR_TEXT_PRIMARY if idx < 3 else COLOR_TEXT_SECONDARY
                                            for idx in range(len(top_oldest))
                                        ],
                                    ),
                                    cliponaxis=False,
                                    customdata=top_oldest[
                                        ["country_name", "total_units", "share_over_40_pct"]
                                    ].values,
                                    hovertemplate=(
                                        "<b>%{customdata[0]}</b><br>"
                                        "Unit >40 thn: %{x:,.0f} dari %{customdata[1]:,.0f} (%{customdata[2]:.1f}%)"
                                        "<extra></extra>"
                                    ),
                                )
                            )
                            style_plotly_chart(
                                fig_old,
                                height=460,
                                xaxis_grid=True,
                                yaxis_grid=False,
                                margin_left=160,
                                margin_right=118,
                                show_legend=False,
                                hovermode="y unified",
                            )
                            fig_old.update_xaxes(title_text="Jumlah unit >40 tahun", range=[0, max_old * 1.44])
                            fig_old.update_yaxes(
                                title_text=None,
                                categoryorder="array",
                                categoryarray=ordered_old,
                                autorange="reversed",
                            )
                            st.plotly_chart(
                                fig_old,
                                key="eds_aging_top_countries_chart",
                                width="stretch",
                                theme=None,
                                config=PLOTLY_CONFIG,
                            )

                with st.expander("Ringkasan Tabel Penuaan per Teknologi"):
                    st.dataframe(
                        reactor_summary,
                        column_config={
                            "reactor_code": st.column_config.TextColumn("Tipe Reaktor"),
                            "total_units": st.column_config.NumberColumn("Total Unit", format="%d"),
                            "units_under_30": st.column_config.NumberColumn("<30 Tahun", format="%d"),
                            "units_30_to_40": st.column_config.NumberColumn("30–40 Tahun", format="%d"),
                            "units_over_40": st.column_config.NumberColumn(">40 Tahun", format="%d"),
                            "share_over_40_pct": st.column_config.NumberColumn("Porsi >40 Thn (%)", format="%.1f%%"),
                        },
                        hide_index=True,
                        row_height=40,
                        width="stretch",
                    )

    with matrix_tab:
        if year_summary.empty:
            _empty_state("Belum ada data armada untuk membangun matriks skenario.")
        else:
            active_age = int(st.session_state.get("sim_age_limit", 40))
            active_pol = str(st.session_state.get("sim_policy", POLICY_BASELINE))
            active_scenario = (
                POLICY_MAP[active_pol]["scenario"]
                if active_pol != POLICY_BASELINE
                else SCENARIO_GAS
            )

            st.markdown(
                f'<div class="eds-formula-bar">'
                f'  <span class="mono"><strong>&Delta;CI = Pangsa_Nuklir_Pensiun &times; (EF_Pengganti &minus; 12)</strong></span>'
                f'  <span>Acuan simulasi grafik: <strong>{active_age} Thn &middot; {html.escape(active_scenario)}</strong></span>'
                f"</div>",
                unsafe_allow_html=True,
            )

            matrix_df, export_df = _build_scenario_matrix(
                snapshot["plants"], year_summary, year=filters["year"]
            )
            st.dataframe(
                matrix_df,
                column_config={
                    "Batas Usia": st.column_config.TextColumn("Batas Usia"),
                    "Kapasitas Terdampak (GW(e))": st.column_config.NumberColumn(
                        "Kapasitas Terdampak (GW(e))", format="%.1f"
                    ),
                    "100% Gas Alam (490)": st.column_config.TextColumn("100% Gas Alam (490 gCO2/kWh)"),
                    "Bauran Jaringan Nasional": st.column_config.TextColumn("Bauran Jaringan Nasional"),
                    "100% Energi Terbarukan (25)": st.column_config.TextColumn("100% Terbarukan (25 gCO2/kWh)"),
                },
                hide_index=True,
                row_height=40,
                width="stretch",
            )
            csv_bytes = export_df.to_csv(index=False).encode("utf-8")
            st.download_button(
                label="Unduh Matriks Proyeksi 9 Skenario (CSV)",
                data=csv_bytes,
                file_name=f"eds_decommissioning_9_scenarios_{filters['year']}.csv",
                mime="text/csv",
                key="download_scenario_matrix_csv",
            )

            sim_rows, _ = _calculate_retirement_scenario(
                snapshot["plants"],
                year_summary,
                year=filters["year"],
                retirement_age=active_age,
                scenario=active_scenario,
            )
            plot_rows = (
                sim_rows.dropna(subset=["carbon_intensity_gco2_kwh"])
                .groupby(["country_iso3", "country_name"], as_index=False)
                .agg(
                    carbon_intensity_gco2_kwh=("carbon_intensity_gco2_kwh", "first"),
                    projected_ci_gco2_kwh=("projected_ci_gco2_kwh", "first"),
                    delta_ci_gco2_kwh=("delta_ci_gco2_kwh", "first"),
                )
                .sort_values(["delta_ci_gco2_kwh", "projected_ci_gco2_kwh", "country_iso3"], ascending=[False, False, True])
                .head(12)
                .copy()
            )
            if not plot_rows.empty:
                plot_rows["y_label"] = [
                    _short_country_label(str(n), str(i))
                    for n, i in zip(plot_rows["country_name"], plot_rows["country_iso3"])
                ]
                ordered_sim = plot_rows["y_label"].tolist()
                max_x = max(
                    float(plot_rows["carbon_intensity_gco2_kwh"].max()),
                    float(plot_rows["projected_ci_gco2_kwh"].max()),
                    WORLD_CARBON_REFERENCE,
                    1.0,
                )
                with st.container(border=True):
                    st.markdown(
                        '<p class="eds-chart-title">Top 12 Negara dengan Kenaikan Emisi (&Delta;CI) Terbesar</p>'
                        '<p class="eds-chart-subtitle">Perbandingan Baseline vs Pasca-Dekomisioning (gCO2/kWh). '
                        "Top 3 negara dengan lonjakan tertinggi disorot otomatis.</p>",
                        unsafe_allow_html=True,
                    )
                    fig_sim = go.Figure()
                    fig_sim.add_trace(
                        go.Bar(
                            name="Baseline",
                            y=plot_rows["y_label"],
                            x=plot_rows["carbon_intensity_gco2_kwh"],
                            orientation="h",
                            marker=dict(
                                color=["#64748B" if i < 3 else COLOR_BORDER for i in range(len(plot_rows))],
                                line=dict(width=0),
                            ),
                            text=plot_rows["carbon_intensity_gco2_kwh"].map(lambda v: f"{v:.0f}"),
                            textposition="outside",
                            textfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_SECONDARY),
                            cliponaxis=False,
                        )
                    )
                    fig_sim.add_trace(
                        go.Bar(
                            name="Pasca-Dekomisioning (Top 3 Disorot)",
                            y=plot_rows["y_label"],
                            x=plot_rows["projected_ci_gco2_kwh"],
                            orientation="h",
                            marker=dict(
                                color=[COLOR_RISK_HIGH if i < 3 else COLOR_BORDER_STRONG for i in range(len(plot_rows))],
                                line=dict(width=0),
                            ),
                            text=[
                                f"{v:.0f} ({d:+.0f})" if abs(d) >= 0.5 else f"{v:.0f}"
                                for v, d in zip(plot_rows["projected_ci_gco2_kwh"], plot_rows["delta_ci_gco2_kwh"])
                            ],
                            textposition="outside",
                            textfont=dict(
                                family=FONT_MONO,
                                size=13,
                                color=[COLOR_TEXT_PRIMARY if i < 3 else COLOR_TEXT_SECONDARY for i in range(len(plot_rows))],
                            ),
                            cliponaxis=False,
                        )
                    )
                    fig_sim.add_vline(
                        x=WORLD_CARBON_REFERENCE,
                        line_dash="dot",
                        line_color=COLOR_TEXT_SECONDARY,
                        line_width=1.5,
                        annotation_text="Dunia: 458",
                        annotation_position="top right",
                        annotation_yshift=8,
                        annotation_font=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_SECONDARY),
                    )
                    fig_sim.update_layout(barmode="group", bargap=0.22, bargroupgap=0.10)
                    style_plotly_chart(
                        fig_sim,
                        height=500,
                        xaxis_grid=True,
                        yaxis_grid=False,
                        margin_left=168,
                        margin_right=112,
                        margin_top=52,
                        hovermode="y unified",
                    )
                    fig_sim.update_xaxes(title_text="Intensitas karbon (gCO2/kWh)", range=[0, max_x * 1.30])
                    fig_sim.update_yaxes(
                        title_text=None,
                        categoryorder="array",
                        categoryarray=ordered_sim,
                        autorange="reversed",
                    )
                    st.plotly_chart(
                        fig_sim,
                        key="eds_simulator_chart",
                        width="stretch",
                        theme=None,
                        config=PLOTLY_CONFIG,
                    )

            wri_scope = snapshot["plants"].loc[
                snapshot["plants"]["country_iso3"].isin(year_summary["country_iso3"])
            ].copy()
            if not wri_scope.empty:
                wri_scope["usia_tahun"] = filters["year"] - pd.to_numeric(
                    wri_scope["commissioning_year"], errors="coerce"
                )
                with st.expander("Rincian Pembangkit Tingkat Unit (WRI gold.dim_plant)"):
                    st.dataframe(
                        wri_scope[
                            [
                                "country_iso3",
                                "country_name",
                                "plant_name",
                                "capacity_gwe",
                                "commissioning_year",
                                "usia_tahun",
                                "is_year_imputed",
                            ]
                        ].sort_values(["usia_tahun", "capacity_gwe"], ascending=[False, False]),
                        column_config={
                            "country_iso3": st.column_config.TextColumn("ISO-3"),
                            "country_name": st.column_config.TextColumn("Negara"),
                            "plant_name": st.column_config.TextColumn("Nama Pembangkit"),
                            "capacity_gwe": st.column_config.NumberColumn("Kapasitas (GW(e))", format="%.2f"),
                            "commissioning_year": st.column_config.NumberColumn("Tahun Komisioning", format="%d"),
                            "usia_tahun": st.column_config.NumberColumn("Usia (Thn)", format="%d"),
                            "is_year_imputed": st.column_config.CheckboxColumn("Tahun Imputasi"),
                        },
                        hide_index=True,
                        row_height=40,
                        width="stretch",
                    )


def _render_policy_analysis_panel() -> None:
    """Render Panel Analisis Dampak & Pertimbangan Kebijakan yang sinkron dengan kebijakan aktif."""
    active_policy = str(st.session_state.get("sim_policy", POLICY_BASELINE))
    if active_policy not in POLICY_ANALYSIS_DETAILS:
        active_policy = POLICY_BASELINE

    detail = POLICY_ANALYSIS_DETAILS[active_policy]
    st.markdown(
        f"""
        <section class="policy-card">
          <div class="policy-card-head">
            <div>
              <div class="policy-card-kicker">ANALISIS DAMPAK &amp; PERTIMBANGAN KEBIJAKAN</div>
              <div class="policy-card-title">Kebijakan Pengganti Aktif: {html.escape(detail["name"])}</div>
            </div>
            <span class="policy-badge" style="--pol-badge-bg:{html.escape(detail["badge_bg"])};">
              {html.escape(detail["badge_text"])}
            </span>
          </div>
          <div class="policy-grid">
            <div class="policy-cell">
              <div class="policy-cell-head">
                <span class="policy-dot" style="background:{COLOR_ACCENT_BRAND};"></span>
                <span>Mekanisme &amp; Dampak Emisi (&Delta;CI)</span>
              </div>
              <div class="policy-cell-body">{html.escape(detail["mekanisme"])}</div>
            </div>
            <div class="policy-cell">
              <div class="policy-cell-head">
                <span class="policy-dot" style="background:{COLOR_CLEAN_GRID};"></span>
                <span>Kelebihan Utama</span>
              </div>
              <div class="policy-cell-body">{html.escape(detail["kelebihan"])}</div>
            </div>
            <div class="policy-cell">
              <div class="policy-cell-head">
                <span class="policy-dot" style="background:{COLOR_RISK_HIGH};"></span>
                <span>Kekurangan &amp; Risiko</span>
              </div>
              <div class="policy-cell-body">{html.escape(detail["kekurangan"])}</div>
            </div>
            <div class="policy-cell">
              <div class="policy-cell-head">
                <span class="policy-dot" style="background:{COLOR_TEXT_PRIMARY};"></span>
                <span>Pertimbangan Strategis Manajemen</span>
              </div>
              <div class="policy-cell-body">{html.escape(detail["pertimbangan"])}</div>
            </div>
          </div>
        </section>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("Bandingkan Dampak, Kelebihan & Kekurangan Semua Kebijakan", expanded=False):
        rows_html: list[str] = []
        for code in (POLICY_BASELINE, POLICY_GAS, POLICY_GRID, POLICY_RENEWABLE):
            item = POLICY_ANALYSIS_DETAILS[code]
            row_cls = ' class="policy-row-active"' if code == active_policy else ""
            active_tag = " (Aktif)" if code == active_policy else ""
            rows_html.append(
                f"<tr{row_cls}>"
                f'  <td class="policy-matrix-name">{html.escape(item["name"])}{active_tag}</td>'
                f'  <td>{html.escape(item["mekanisme"])}</td>'
                f'  <td>{html.escape(item["kelebihan"])}</td>'
                f'  <td>{html.escape(item["kekurangan"])}</td>'
                f'  <td>{html.escape(item["pertimbangan"])}</td>'
                f"</tr>"
            )
        st.markdown(
            f"""
            <div class="policy-matrix-wrap">
              <table class="policy-matrix-table">
                <thead>
                  <tr>
                    <th style="width:14%;">Kebijakan</th>
                    <th style="width:24%;">Mekanisme &amp; Dampak Emisi (&Delta;CI)</th>
                    <th style="width:20%;">Kelebihan Utama</th>
                    <th style="width:21%;">Kekurangan &amp; Risiko</th>
                    <th style="width:21%;">Pertimbangan Strategis Manajemen</th>
                  </tr>
                </thead>
                <tbody>
                  {"".join(rows_html)}
                </tbody>
              </table>
            </div>
            """,
            unsafe_allow_html=True,
        )


def _render_map_simulator_view(snapshot: dict[str, Any], filters: dict[str, Any]) -> None:
    """Tampilan utama: Peta Dunia Interaktif berdampingan dengan Panel Inspektor & Simulator."""
    year = int(filters["year"])
    year_summary = _build_country_summary(
        snapshot,
        year=year,
        region=filters["region"],
        countries=None,
        reactor_types=filters["reactor_types"],
    )
    global_carbon = _build_global_carbon_comparison(
        snapshot,
        year=year,
        region=filters["region"],
        countries=None,
    )
    catalog_codes, catalog_labels, op_country_count = _build_subject_catalog(
        year_summary, global_carbon
    )

    left_col, right_col = st.columns([1.05, 1.95], gap="large")
    with left_col:
        sim_override = _render_inspector_panel(
            snapshot,
            filters,
            year_summary,
            global_carbon,
            catalog_codes,
            catalog_labels,
            op_country_count,
        )
    with right_col:
        _render_world_map_stage(
            snapshot,
            filters,
            year_summary,
            global_carbon,
            sim_override,
            op_country_count,
        )

    _render_policy_analysis_panel()
    _render_lower_analytics_tabs(snapshot, filters, year_summary, global_carbon)


# ==================== VIEW 2: DATA AUDIT & RBAC (Image 2) ====================
@st.fragment
def _render_rbac_governance_probe() -> None:
    """Fragment terisolasi untuk uji langsung RBAC PostgreSQL (SELECT & DELETE ke bronze)."""
    st.markdown(
        '<p class="eds-chart-title">Verifikasi Keamanan RBAC PostgreSQL</p>'
        '<div class="rbac-role-pill">'
        '  <span class="rbac-check-dot"></span>'
        "  <span>Role Aktif: eds_policy_analyst (Read-Only)</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    b1, b2 = st.columns(2, gap="small")
    with b1:
        st.button(
            "Uji SELECT ke bronze.raw_wri_plants",
            key="rbac_test_select_btn",
            type="primary",
            on_click=_trigger_rbac_probe,
            args=("SELECT",),
            width="stretch",
            wrap=True,
        )
    with b2:
        st.button(
            "Uji DELETE ke bronze.raw_wri_plants",
            key="rbac_test_delete_btn",
            type="secondary",
            on_click=_trigger_rbac_probe,
            args=("DELETE",),
            width="stretch",
            wrap=True,
        )

    probe = st.session_state.get("rbac_probe_result")
    if probe:
        stmt = html.escape(str(probe.get("statement", "")))
        msg = html.escape(str(probe.get("message", "")))
        exec_at = html.escape(str(probe.get("executed_at", "-")))
        elapsed_ms = _number(probe.get("elapsed_ms"), default=0.0)
        attempt_no = int(probe.get("attempt", 1))
        status = str(probe.get("status", "blocked" if probe.get("blocked") else "allowed"))

        if status == "blocked":
            badge_html = (
                '<span class="rbac-verified-badge">'
                '<span class="rbac-check-dot"></span>Terverifikasi</span>'
                f'<span class="rbac-time-meta">Uji #{attempt_no} &middot; {exec_at} &middot; {elapsed_ms:.1f} ms</span>'
            )
            resp_prefix = "DITOLAK: "
        elif status == "error":
            badge_html = (
                f'<span class="rbac-verified-badge" style="color:{COLOR_RISK_HIGH};">Error Koneksi</span>'
                f'<span class="rbac-time-meta">Uji #{attempt_no} &middot; {exec_at}</span>'
            )
            resp_prefix = "ERROR: "
        else:
            badge_html = (
                f'<span class="rbac-verified-badge" style="color:{COLOR_RISK_HIGH};">Tidak Terproteksi</span>'
                f'<span class="rbac-time-meta">Uji #{attempt_no} &middot; {exec_at}</span>'
            )
            resp_prefix = "PERINGATAN: "

        st.markdown(
            f'<div class="rbac-console">'
            f"  <div>"
            f'    <p class="rbac-sql-line">{stmt};</p>'
            f'    <p class="rbac-resp-line">{resp_prefix}{msg}</p>'
            f"  </div>"
            f'  <div class="rbac-verified-col">{badge_html}</div>'
            f"</div>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<div class="rbac-console">'
            "  <div>"
            '    <p class="rbac-sql-line">SELECT COUNT(*) FROM bronze.raw_wri_plants;</p>'
            '    <p class="eds-micro-note" style="margin:0;">Klik tombol di atas untuk menguji langsung penolakan akses PostgreSQL (SQLSTATE 42501).</p>'
            "  </div>"
            '  <div class="rbac-verified-col"><span class="rbac-time-meta">Siap diuji</span></div>'
            "</div>",
            unsafe_allow_html=True,
        )

    history = st.session_state.get("rbac_probe_history", {})
    hist_items: list[str] = []
    for op_code, op_label in (("SELECT", "SELECT bronze"), ("DELETE", "DELETE bronze")):
        rec = history.get(op_code)
        if rec is None:
            st_html = '<span class="rbac-hist-wait">Belum diuji</span>'
        elif rec.get("status") == "blocked" or rec.get("blocked"):
            st_html = '<span class="rbac-hist-ok">DITOLAK 42501</span>'
        else:
            st_html = '<span class="rbac-hist-err">PERLU PERIKSA</span>'
        hist_items.append(f'<div class="rbac-hist-item"><span>{op_label}</span>{st_html}</div>')

    st.markdown(f'<div class="rbac-history-row">{"".join(hist_items)}</div>', unsafe_allow_html=True)


def _render_audit_governance_view(snapshot: dict[str, Any]) -> None:
    """Tampilan Tata Kelola, Kualitas Data & Audit RBAC mengikuti arah desain Image 2."""
    audits = snapshot["audits"].copy()
    quarantine = snapshot["quarantine"].copy()
    lineage = snapshot.get("lineage", pd.DataFrame()).copy()
    plants_df = snapshot.get("plants", pd.DataFrame())

    if audits.empty:
        _empty_state(
            "Belum ada audit pipeline. Jalankan python run_pipeline.py setelah migrasi database."
        )
        return

    latest_batch = str(audits.iloc[0]["batch_id"])
    latest_time = audits.iloc[0]["evaluated_at"]
    try:
        latest_time_str = pd.to_datetime(latest_time).strftime("%Y-%m-%d %H:%M UTC")
    except Exception:
        latest_time_str = str(latest_time)

    audits = audits.loc[audits["batch_id"].astype(str).eq(latest_batch)].copy()

    # Hitung 3 metrik dampak utama
    total_plants = len(plants_df)
    imputed_plants = (
        int(plants_df["is_year_imputed"].fillna(False).astype(bool).sum())
        if not plants_df.empty and "is_year_imputed" in plants_df.columns
        else 0
    )
    imputed_pct = (imputed_plants / total_plants * 100.0) if total_plants > 0 else 0.0

    quarantine_copy = quarantine.copy()
    if not quarantine_copy.empty and "raw_payload" in quarantine_copy.columns:
        quarantine_copy["raw_payload_json"] = quarantine_copy["raw_payload"].map(
            lambda value: json.dumps(value, ensure_ascii=False, default=str)
        )
        anomaly_mask = quarantine_copy["raw_payload_json"].str.contains("1164", regex=False, na=False)
        anomaly_1164_count = int(anomaly_mask.sum())
    else:
        anomaly_mask = pd.Series(dtype=bool)
        anomaly_1164_count = 0

    applicable = audits.loc[audits["total_records"].gt(0)].copy()
    scores = (
        applicable.groupby("dq_dimension", as_index=False).agg(
            total_records=("total_records", "sum"),
            passed_records=("passed_records", "sum"),
            failed_records=("failed_records", "sum"),
        )
        if not applicable.empty
        else pd.DataFrame(columns=["dq_dimension", "total_records", "passed_records", "failed_records"])
    )
    if not scores.empty:
        scores["score_pct"] = (
            scores["passed_records"]
            / scores["total_records"].where(scores["total_records"].gt(0))
            * 100.0
        ).fillna(0.0)
        scores["dq_dimension"] = pd.Categorical(
            scores["dq_dimension"], categories=_DIMENSION_ORDER, ordered=True
        )
        scores = scores.sort_values("dq_dimension")
        overall_dq_pct = float(scores["score_pct"].mean())
        dims_count = int(scores["dq_dimension"].nunique())
    else:
        overall_dq_pct = 0.0
        dims_count = 0

    if not lineage.empty:
        latest_lineage = lineage.loc[lineage["batch_id"].astype(str).eq(latest_batch)].copy()
        if latest_lineage.empty:
            latest_lineage = (
                lineage.sort_values("last_ingested_at", ascending=False)
                .drop_duplicates(subset=["dataset_code"], keep="first")
                .copy()
            )
        latest_lineage = latest_lineage.sort_values("dataset_code")
        total_raw_rows = int(pd.to_numeric(latest_lineage["raw_row_count"], errors="coerce").fillna(0).sum())
    else:
        latest_lineage = pd.DataFrame()
        total_raw_rows = 0

    # Header Tata Kelola (Image 2)
    h_left, h_right = st.columns([2.2, 1.0], vertical_alignment="bottom")
    with h_left:
        st.markdown(
            '<p class="gov-kicker">ENTERPRISE DATA SYSTEM &bull; TATA KELOLA</p>'
            '<h1 class="gov-title">Integritas Lakehouse, Kualitas Data &amp; Audit RBAC</h1>',
            unsafe_allow_html=True,
        )
    with h_right:
        st.markdown(
            '<div class="eds-top-meta" style="margin-bottom:1rem;">'
            f'  <span class="eds-meta-pill">Evaluasi: {html.escape(latest_time_str)}</span>'
            "</div>",
            unsafe_allow_html=True,
        )

    # Medallion Pipeline Strip: 01 BRONZE -> 02 SILVER -> 03 GOLD (Image 2)
    raw_sub = (
        f"WRI CSV &bull; IAEA 25 Tabel PDF &bull; Ember CSV ({total_raw_rows:,} baris)"
        if total_raw_rows > 0
        else "WRI CSV &bull; IAEA 25 Tabel PDF &bull; Ember CSV"
    )
    st.markdown(
        f"""
        <div class="medallion-shell">
          <div class="medallion-stage medallion-bronze">
            <p class="medallion-stage-title">01 BRONZE</p>
            <p class="medallion-stage-sub">{raw_sub}</p>
          </div>
          <div class="medallion-arrow">&rarr;</div>
          <div class="medallion-stage medallion-silver">
            <p class="medallion-stage-title">02 SILVER</p>
            <p class="medallion-stage-sub">Gerbang DQ 6 Dimensi &amp; Karantina Anomali ({len(quarantine_copy):,} log)</p>
          </div>
          <div class="medallion-arrow">&rarr;</div>
          <div class="medallion-stage medallion-gold">
            <p class="medallion-stage-title">03 GOLD</p>
            <p class="medallion-stage-sub">Star Schema Terverifikasi &amp; Analitik</p>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Unified 3-Column Governance Impact Card (Image 2)
    st.markdown(
        f"""
        <div class="gov-impact-card">
          <div class="gov-impact-col">
            <div class="gov-impact-label">Anomali Terkarantina</div>
            <div class="gov-impact-num" style="color:{COLOR_RISK_HIGH};">1,164 GW</div>
            <div class="gov-impact-sub">Anomali cetak PDF IAEA ditahan di <span class="mono">dq_quarantine_log</span> ({anomaly_1164_count} event)</div>
          </div>
          <div class="gov-impact-col">
            <div class="gov-impact-label">Imputasi WRI Ditandai</div>
            <div class="gov-impact-num" style="color:{COLOR_AGING_MID};">{imputed_pct:.1f}%</div>
            <div class="slim-track slim-track-lg"><div class="slim-fill" style="width:{min(100.0, imputed_pct):.1f}%;background:{COLOR_AGING_MID};"></div></div>
            <div class="gov-impact-sub"><span class="mono">{imputed_plants}/{total_plants}</span> pembangkit bertanda <span class="mono">is_year_imputed</span></div>
          </div>
          <div class="gov-impact-col">
            <div class="gov-impact-label">Kesehatan DQ Keseluruhan</div>
            <div class="gov-impact-num" style="color:{COLOR_CLEAN_GRID};">{overall_dq_pct:.1f}%</div>
            <div class="slim-track slim-track-lg"><div class="slim-fill" style="width:{min(100.0, overall_dq_pct):.1f}%;background:{COLOR_CLEAN_GRID};"></div></div>
            <div class="gov-impact-sub"><span class="mono">{dims_count}</span> dimensi dievaluasi &middot; batch <span class="mono">{html.escape(latest_batch[:8])}</span></div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 2-Column Bottom Split: 6 Dimensi DQ (kiri) + Verifikasi RBAC PostgreSQL (kanan) (Image 2)
    g_left, g_right = st.columns([1.05, 0.95], gap="large")
    with g_left:
        with st.container(border=True):
            st.markdown(
                '<p class="eds-chart-title">Dimensi Kualitas Data</p>'
                '<p class="eds-chart-subtitle">Persentase kelulusan agregat lintas sumber DS-01 (WRI), '
                "DS-02 (IAEA), dan DS-03 (Ember) pada batch aktif.</p>",
                unsafe_allow_html=True,
            )
            if scores.empty:
                _empty_state("Belum ada skor dimensi DQ pada batch ini.")
            else:
                dq_rows: list[tuple[str, float, float, str, str]] = []
                for idx, (_, srow) in enumerate(scores.iterrows()):
                    dim_code = str(srow["dq_dimension"])
                    dim_name = _DIMENSION_LABELS.get(dim_code, dim_code)
                    pct = float(srow["score_pct"])
                    if pct >= 98.0:
                        clr = COLOR_CLEAN_GRID if idx % 2 == 0 else COLOR_ACCENT_BRAND
                    elif pct >= 85.0:
                        clr = COLOR_AGING_MID
                    else:
                        clr = COLOR_RISK_HIGH
                    dq_rows.append((f"{dim_name} ({dim_code})", pct, 100.0, clr, f"{pct:.1f}%"))
                _render_slim_bar_rows(dq_rows, dq_layout=True)

    with g_right:
        with st.container(border=True):
            _render_rbac_governance_probe()

    # Rincian Teknis & Silsilah Data dalam Expander Rapi (menjaga layar utama tetap lapang)
    with st.expander("Manifest Sumber Data & Silsilah Bronze-to-Gold (gold.vw_data_lineage_summary)"):
        if latest_lineage.empty:
            _empty_state("Manifest silsilah Bronze belum tersedia.")
        else:
            latest_lineage["origin_mode"] = latest_lineage["source_file"].map(
                lambda name: (
                    "Fallback Sampel"
                    if str(name).casefold().startswith("sample_")
                    else "Berkas Asli (data/raw)"
                )
            )
            st.dataframe(
                latest_lineage[
                    [
                        "dataset_code",
                        "source_name",
                        "bronze_table",
                        "source_file",
                        "origin_mode",
                        "raw_row_count",
                        "batch_id",
                        "last_ingested_at",
                    ]
                ],
                column_config={
                    "dataset_code": st.column_config.TextColumn("Kode"),
                    "source_name": st.column_config.TextColumn("Sumber Data"),
                    "bronze_table": st.column_config.TextColumn("Tabel Bronze"),
                    "source_file": st.column_config.TextColumn("Berkas Fisik"),
                    "origin_mode": st.column_config.TextColumn("Status Sumber"),
                    "raw_row_count": st.column_config.NumberColumn("Baris Mentah", format="%d"),
                    "batch_id": st.column_config.TextColumn("Batch ID"),
                    "last_ingested_at": st.column_config.DatetimeColumn("Ingesti Terakhir"),
                },
                hide_index=True,
                row_height=40,
                width="stretch",
            )

        lineage_matrix = pd.DataFrame(
            [
                {
                    "sumber_eksternal": "DS-01 (WRI GPPD v1.3.0 CSV)",
                    "tabel_bronze": "bronze.raw_wri_plants",
                    "tabel_gold": "gold.dim_plant",
                    "atribut_kunci": "gppd_idnr, commissioning_year, is_year_imputed",
                },
                {
                    "sumber_eksternal": "DS-02 (IAEA RDS-2 PDF)",
                    "tabel_bronze": "bronze.raw_iaea_reactors",
                    "tabel_gold": "gold.fact_nuclear_fleet_status",
                    "atribut_kunci": "operational_units, operational_capacity_gwe, units_over_40_years",
                },
                {
                    "sumber_eksternal": "DS-03 (Ember & OWID CSV)",
                    "tabel_bronze": "bronze.raw_ember_emissions",
                    "tabel_gold": "gold.fact_country_carbon_mix",
                    "atribut_kunci": "nuclear_share_pct, carbon_intensity_gco2_kwh",
                },
            ]
        )
        st.dataframe(
            lineage_matrix,
            column_config={
                "sumber_eksternal": st.column_config.TextColumn("Sumber Eksternal"),
                "tabel_bronze": st.column_config.TextColumn("Tabel Bronze"),
                "tabel_gold": st.column_config.TextColumn("Target Star Schema (Gold)"),
                "atribut_kunci": st.column_config.TextColumn("Atribut Kunci Terlacak"),
            },
            hide_index=True,
            row_height=40,
            width="stretch",
        )

    with st.expander(f"Log Karantina Anomali (silver.dq_quarantine_log — {len(quarantine_copy):,} baris)"):
        if quarantine_copy.empty:
            _empty_state("Tidak ada baris karantina pada batch terbaru.")
        else:
            if anomaly_mask.any():
                st.markdown(
                    '<div class="eds-notice eds-notice-alert">'
                    "<strong>Anomali fisik terdeteksi:</strong> catatan cetak "
                    '<span class="mono">1,164.00 GW(e)</span> tertangkap oleh aturan DQ-05 dan ditahan '
                    "di tabel karantina sehingga tidak masuk ke fakta analitik Gold."
                    "</div>",
                    unsafe_allow_html=True,
                )
            st.dataframe(
                quarantine_copy[
                    [
                        "dataset_code",
                        "rule_id",
                        "error_reason",
                        "review_status",
                        "quarantined_at",
                        "raw_payload_json",
                    ]
                ],
                column_config={
                    "dataset_code": st.column_config.TextColumn("Sumber"),
                    "rule_id": st.column_config.TextColumn("Aturan DQ"),
                    "error_reason": st.column_config.TextColumn("Alasan"),
                    "review_status": st.column_config.TextColumn("Status"),
                    "quarantined_at": st.column_config.DatetimeColumn("Dikarantina"),
                    "raw_payload_json": st.column_config.TextColumn("Payload Sumber (JSONB)"),
                },
                hide_index=True,
                row_height=40,
                width="stretch",
            )

    with st.expander("Rincian Skor Audit per Sumber (silver.audit_dq_log)"):
        if not scores.empty:
            fig_dq = go.Figure(
                go.Bar(
                    x=scores["dq_dimension"].astype(str),
                    y=scores["score_pct"],
                    marker=dict(
                        color=[
                            COLOR_CLEAN_GRID if v >= 98.0 else (COLOR_AGING_MID if v >= 85.0 else COLOR_RISK_HIGH)
                            for v in scores["score_pct"].tolist()
                        ],
                        line=dict(width=0),
                    ),
                    text=scores["score_pct"].map(lambda v: f"{v:.1f}%"),
                    textposition="outside",
                    textfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
                    cliponaxis=False,
                )
            )
            style_plotly_chart(
                fig_dq,
                height=400,
                xaxis_grid=False,
                yaxis_grid=True,
                margin_right=28,
                show_legend=False,
                hovermode="x unified",
            )
            fig_dq.update_xaxes(title_text=None)
            fig_dq.update_yaxes(title_text="Skor lulus (%)", range=[0, 118])
            st.plotly_chart(
                fig_dq,
                key="eds_dq_chart",
                width="stretch",
                theme=None,
                config=PLOTLY_CONFIG,
            )

        st.dataframe(
            audits.sort_values(["dq_dimension", "dataset_code"]),
            column_config={
                "audit_id": st.column_config.NumberColumn("ID", format="%d"),
                "batch_id": st.column_config.TextColumn("Batch ID"),
                "dataset_code": st.column_config.TextColumn("Sumber"),
                "dq_dimension": st.column_config.TextColumn("Dimensi DQ"),
                "total_records": st.column_config.NumberColumn("Diuji", format="%d"),
                "passed_records": st.column_config.NumberColumn("Lulus", format="%d"),
                "failed_records": st.column_config.NumberColumn("Gagal", format="%d"),
                "score_pct": st.column_config.NumberColumn("Skor (%)", format="%.2f"),
                "evaluated_at": st.column_config.DatetimeColumn("Waktu Evaluasi"),
            },
            hide_index=True,
            row_height=40,
            width="stretch",
        )


# ==================== ENTRYPOINT ====================
def main() -> None:
    st.set_page_config(
        page_title="Nuclear Fleet EDS | Fleet & Carbon Intelligence",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    _apply_theme()
    _init_session_state()

    try:
        snapshot = _load_snapshot()
    except Exception as e:
        logging.getLogger("eds.dashboard").exception("Dashboard gagal memuat snapshot")
        st.error(
            "Data belum dapat dimuat. Pastikan PostgreSQL aktif, migrasi sudah dijalankan, "
            "dan akun `POLICY_ANALYST_DB_USER` memiliki akses baca ke Silver dan Gold."
        )
        with st.expander("Detail Error Teknis"):
            st.exception(e)
        st.stop()

    filters = _sidebar_filters(snapshot)
    active_view = _render_top_navbar(snapshot, filters)

    if active_view == VIEW_MAP_SIM:
        _render_map_simulator_view(snapshot, filters)
    else:
        _render_audit_governance_view(snapshot)


if __name__ == "__main__":
    main()

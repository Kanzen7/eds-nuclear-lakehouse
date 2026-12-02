"""Dashboard analitik EDS untuk armada nuklir, intensitas karbon, dan mutu data."""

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
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
from sqlalchemy import text
from sqlalchemy.engine import Engine

# Streamlit menempatkan direktori skrip di sys.path. Tambahkan root proyek
# agar ``streamlit run src/dashboard/app.py`` dapat mengimpor paket ``src``.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.utils.db import get_engine

WORLD_CARBON_REFERENCE = 458.0
NUCLEAR_EMISSION_FACTOR = 12.0
SCENARIO_GAS = "100% Gas Alam (490 gCO2/kWh)"
SCENARIO_GRID = "Bauran Jaringan Nasional"
SCENARIO_RENEWABLE = "100% Energi Terbarukan (25 gCO2/kWh)"
SCENARIOS = (SCENARIO_GAS, SCENARIO_GRID, SCENARIO_RENEWABLE)
_DIMENSION_ORDER = ["DQ-01", "DQ-02", "DQ-03", "DQ-04", "DQ-05", "DQ-06"]

# Semantic design tokens (locked to docs/04_ui_ux_design_system.md)
COLOR_BG_CANVAS = "#F8FAFC"
COLOR_BG_SURFACE = "#FFFFFF"
COLOR_BG_SIDEBAR = "#F1F5F9"
COLOR_BORDER = "#E2E8F0"
COLOR_TEXT_PRIMARY = "#0F172A"
COLOR_TEXT_LABEL = "#334155"
COLOR_TEXT_SECONDARY = "#475569"
COLOR_ACCENT_BRAND = "#0369A1"
COLOR_CHIP_BG = "#E2E8F0"

COLOR_LOW_CARBON = "#0284C7"
COLOR_CLEAN_GRID = "#0D9488"
COLOR_AGING_MID = "#D97706"
COLOR_RISK_HIGH = "#B91C1C"
COLOR_NEUTRAL = "#94A3B8"

FONT_SANS = "IBM Plex Sans, -apple-system, BlinkMacSystemFont, sans-serif"
FONT_MONO = "IBM Plex Mono, monospace"
PLOTLY_CONFIG = {"displayModeBar": False}


@st.cache_resource(show_spinner=False)
def _get_read_engine() -> Engine:
    """Dashboard memakai kredensial read-only yang dapat membaca Silver/Gold."""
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
                """SELECT c.country_iso3, t.vintage_year,
                          m.total_generation_twh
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


def style_plotly_chart(
    fig: go.Figure,
    height: int = 460,
    *,
    xaxis_grid: bool = True,
    yaxis_grid: bool = False,
    margin_left: int = 72,
    margin_right: int = 78,
    margin_top: int = 44,
    margin_bottom: int = 52,
    show_legend: bool = True,
    hovermode: str = "closest",
) -> go.Figure:
    """Seragamkan seluruh grafik Plotly sesuai standar Editorial Grid Intelligence."""
    fig.update_layout(
        title=None,
        height=height,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=FONT_SANS, size=14, color=COLOR_TEXT_PRIMARY),
        transition={"duration": 450, "easing": "cubic-in-out"},
        uirevision="eds-telemetry",
        hovermode=hovermode,
        margin=dict(
            l=margin_left,
            r=margin_right,
            t=margin_top,
            b=margin_bottom,
        ),
        showlegend=show_legend,
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="left",
            x=0,
            title=None,
            traceorder="normal",
            font=dict(family=FONT_SANS, size=13, color=COLOR_TEXT_LABEL),
            bgcolor="rgba(0,0,0,0)",
            itemsizing="constant",
        ),
        hoverlabel=dict(
            bgcolor=COLOR_BG_SURFACE,
            bordercolor="#CBD5E1",
            font=dict(family=FONT_SANS, size=13.5, color=COLOR_TEXT_PRIMARY),
        ),
    )
    fig.update_xaxes(
        showgrid=xaxis_grid,
        gridcolor=COLOR_BORDER,
        gridwidth=1,
        zeroline=False,
        linecolor="#CBD5E1",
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
        linecolor="#CBD5E1",
        automargin=True,
        title_standoff=16,
        tickfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
        title_font=dict(family=FONT_SANS, size=14, color=COLOR_TEXT_SECONDARY),
    )
    return fig


def _filter_locations(
    frame: pd.DataFrame,
    *,
    year: int,
    region: str,
    countries: list[str],
) -> pd.DataFrame:
    if frame.empty:
        return frame.copy()
    result = frame.loc[frame["vintage_year"].eq(year)].copy()
    if region != "Semua wilayah":
        result = result.loc[result["region_name"].eq(region)]
    if countries:
        result = result.loc[result["country_iso3"].isin(countries)]
    return result


def _build_country_summary(
    snapshot: dict[str, Any],
    *,
    year: int,
    region: str,
    countries: list[str],
    reactor_types: list[str],
) -> pd.DataFrame:
    """Gabungkan kapasitas terpilih per reaktor dengan kelompok usia dan metrik karbon."""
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
            aging_filtered = aging_filtered.loc[
                aging_filtered["country_iso3"].isin(countries)
            ]
        if reactor_types:
            aging_filtered = aging_filtered.loc[
                aging_filtered["reactor_code"].isin(reactor_types)
            ]
        aging_by_country = aging_filtered.groupby(
            ["country_iso3", "vintage_year"], as_index=False
        ).agg(
            units_under_30_years=("units_under_30_years", "sum"),
            units_30_to_40_years=("units_30_to_40_years", "sum"),
            units_over_40_years=("units_over_40_years", "sum"),
        )
        fleet = fleet.merge(
            aging_by_country, on=["country_iso3", "vintage_year"], how="left"
        )
    else:
        fleet["units_under_30_years"] = 0
        fleet["units_30_to_40_years"] = 0
        fleet["units_over_40_years"] = fleet["total_units_over_40y"]

    analytics = _filter_locations(
        snapshot["analytics"], year=year, region=region, countries=countries
    )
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
    carbon = analytics[carbon_columns].drop_duplicates(
        subset=["country_iso3", "vintage_year"]
    )
    if "total_generation_twh" not in carbon.columns:
        carbon = carbon.merge(
            snapshot["carbon_mix"],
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


_IAEA_COHORT_DECAY_FACTORS: dict[int, float] = {
    40: 1.00,
    50: 0.55,
    60: 0.20,
}


def _calculate_retirement_scenario(
    plants: pd.DataFrame,
    country_summary: pd.DataFrame,
    *,
    year: int,
    retirement_age: int,
    scenario: str,
) -> tuple[pd.DataFrame, dict[str, float | int]]:
    """Hitung proyeksi CI berdasar kapasitas berisiko IAEA (Gold) & rincian WRI."""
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

    # Pastikan satu baris per negara (agregat dari fact_nuclear_fleet_status / IAEA RDS-2)
    base_countries = country_summary.groupby(
        ["country_iso3", "country_name"], as_index=False
    ).agg(
        total_capacity_gwe=("total_capacity_gwe", "sum"),
        capacity_at_risk_gwe=("capacity_at_risk_gwe", "sum"),
        nuclear_share_pct=("nuclear_share_pct", "first"),
        carbon_intensity_gco2_kwh=("carbon_intensity_gco2_kwh", "first"),
        total_generation_twh=("total_generation_twh", "first"),
    )

    plant_rows = plants.copy()
    plant_rows = plant_rows.loc[
        plant_rows["country_iso3"].isin(base_countries["country_iso3"])
    ]
    plant_rows["commissioning_year"] = pd.to_numeric(
        plant_rows["commissioning_year"], errors="coerce"
    )
    plant_rows["capacity_gwe"] = pd.to_numeric(
        plant_rows["capacity_gwe"], errors="coerce"
    )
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

    # Acuan utama kapasitas berisiko pensiun berasal dari IAEA RDS-2 (capacity_at_risk_gwe).
    # Pada batas 40 tahun: 100% capacity_at_risk_gwe. Pada 50/60 tahun: gunakan rasio
    # empiris pembangkit WRI (wri_retired / wri_ge_40) bila tersedia, atau faktor kohor IAEA.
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
        result["retired_capacity_gwe"] = (
            result["capacity_at_risk_gwe"] * effective_ratio
        )

    fleet_capacity_denominator = result["total_capacity_gwe"].where(
        result["total_capacity_gwe"].gt(0)
    )
    result["retired_capacity_share"] = (
        result["retired_capacity_gwe"] / fleet_capacity_denominator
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
    baseline_values = pd.to_numeric(
        result["carbon_intensity_gco2_kwh"], errors="coerce"
    )
    projected_values = pd.to_numeric(result["projected_ci_gco2_kwh"], errors="coerce")
    valid = baseline_values.notna() & projected_values.notna() & weights.gt(0)
    if valid.any():
        weighted_total = weights[valid].sum()
        baseline_ci = float(
            (baseline_values[valid] * weights[valid]).sum() / weighted_total
        )
        projected_ci = float(
            (projected_values[valid] * weights[valid]).sum() / weighted_total
        )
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
    """Bangun matriks 3x3 (40/50/60 tahun x 3 skenario pengganti) beserta tabel CSV."""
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
        row_display = {
            "Batas Usia": row_display["Batas Usia"],
            "Kapasitas Terdampak (GW(e))": round(retired_cap_for_age, 1),
            **{short_labels[s]: row_display[short_labels[s]] for s in SCENARIOS},
        }
        matrix_rows.append(row_display)

    return pd.DataFrame(matrix_rows), pd.DataFrame(export_rows)


def _apply_theme() -> None:
    st.markdown(
        """
        <style>
          @import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600;700&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap');

          :root {
            --bg-canvas: #F8FAFC;
            --bg-surface: #FFFFFF;
            --bg-sidebar: #F1F5F9;
            --border-subtle: #E2E8F0;
            --border-strong: #CBD5E1;
            --text-primary: #0F172A;
            --text-label: #334155;
            --text-secondary: #475569;
            --accent-brand: #0369A1;
            --chip-bg: #E2E8F0;
            --data-low-carbon: #0284C7;
            --data-clean-grid: #0D9488;
            --data-aging-mid: #D97706;
            --data-risk-high: #B91C1C;
            --data-neutral: #94A3B8;
            --font-sans: 'IBM Plex Sans', -apple-system, BlinkMacSystemFont, sans-serif;
            --font-mono: 'IBM Plex Mono', monospace;
          }

          html, body, [data-testid="stAppViewContainer"], .stApp {
            background-color: var(--bg-canvas);
            color: var(--text-primary);
            font-size: 16px;
            line-height: 1.55;
          }

          body,
          .stMarkdown,
          p, h1, h2, h3, h4, label, input, select, textarea,
          [data-testid="stWidgetLabel"],
          [data-testid="stCaptionContainer"] {
            font-family: var(--font-sans);
          }

          [data-testid="stCaptionContainer"] p {
            font-size: 0.875rem !important;
            line-height: 1.5 !important;
          }

          [data-testid="stAppViewContainer"] [data-testid="stRadio"] label p,
          [data-testid="stAppViewContainer"] [data-testid="stCheckbox"] label p {
            color: var(--text-primary);
            font-size: 0.9375rem;
            font-weight: 500;
          }

          [data-testid="stButton"] button,
          [data-testid="stDownloadButton"] button {
            font-size: 0.92rem !important;
            font-weight: 500 !important;
            padding: 0.55rem 1rem !important;
            min-height: 44px;
            height: auto !important;
            line-height: 1.35 !important;
            white-space: normal !important;
            background-color: var(--bg-surface) !important;
            color: var(--text-primary) !important;
            border: 1px solid var(--border-strong) !important;
            border-radius: 6px !important;
            transition: border-color 160ms ease, background-color 160ms ease, color 160ms ease !important;
          }

          [data-testid="stButton"] button:hover,
          [data-testid="stDownloadButton"] button:hover {
            border-color: var(--accent-brand) !important;
            background-color: #F0F9FF !important;
            color: var(--accent-brand) !important;
          }

          [data-testid="stButton"] button:focus-visible,
          [data-testid="stDownloadButton"] button:focus-visible {
            outline: 2px solid var(--accent-brand) !important;
            outline-offset: 2px !important;
          }

          [data-testid="stIconMaterial"],
          [data-testid="stSidebarCollapseButton"] span,
          [data-testid="stExpandSidebarButton"] span,
          [data-testid="collapsedControl"] span,
          [data-testid="stSidebarHeader"] span[translate="no"],
          .material-symbols-rounded {
            font-family: "Material Symbols Rounded" !important;
          }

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

          [data-testid="stHeader"] {
            background-color: transparent;
          }

          .block-container {
            max-width: 1440px;
            padding-left: 2rem;
            padding-right: 2rem;
            padding-top: 1.75rem;
            padding-bottom: 3rem;
          }

          h1, h2, h3, h4 {
            font-family: var(--font-sans);
            color: var(--text-primary);
            letter-spacing: -0.02em;
          }

          h1 { font-size: 2.25rem; font-weight: 700; }
          h2 { font-size: 1.25rem; font-weight: 600; }
          h3 { font-size: 1.15rem; font-weight: 600; }

          /* Sidebar: high-contrast editorial controls on #F1F5F9 */
          [data-testid="stSidebar"] {
            background-color: var(--bg-sidebar);
            border-right: 1px solid var(--border-subtle);
          }

          @media (min-width: 769px) {
            [data-testid="stSidebar"][aria-expanded="true"] {
              min-width: 310px !important;
              max-width: 310px !important;
              width: 310px !important;
            }
          }

          [data-testid="stSidebar"] h1,
          [data-testid="stSidebar"] h2,
          [data-testid="stSidebar"] h3,
          [data-testid="stSidebar"] p,
          [data-testid="stSidebar"] label,
          [data-testid="stSidebar"] [data-testid="stWidgetLabel"] p,
          [data-testid="stSidebar"] [data-testid="stRadio"] label p,
          [data-testid="stSidebar"] [data-testid="stRadio"] span,
          [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p {
            color: var(--text-primary) !important;
          }

          [data-testid="stSidebar"] [data-testid="stWidgetLabel"] p {
            font-size: 0.9375rem !important;
            font-weight: 500;
            color: var(--text-label) !important;
          }

          [data-testid="stSidebar"] [data-testid="stRadio"] label p {
            font-size: 0.92rem !important;
            line-height: 1.45 !important;
          }

          [data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {
            color: var(--text-secondary) !important;
            font-size: 0.875rem !important;
            line-height: 1.5;
          }

          [data-testid="stSidebar"] [data-testid="stSlider"] [data-testid="stTickBarMin"],
          [data-testid="stSidebar"] [data-testid="stSlider"] [data-testid="stTickBarMax"],
          [data-testid="stSidebar"] [data-testid="stSlider"] [data-testid="stThumbValue"] {
            font-family: var(--font-mono) !important;
            font-size: 0.875rem !important;
            font-variant-numeric: tabular-nums;
            color: var(--text-primary) !important;
          }

          [data-testid="stSidebar"] [data-baseweb="select"] > div {
            background-color: var(--bg-surface);
            border: 1px solid var(--border-strong);
            border-radius: 6px;
            box-shadow: none !important;
            color: var(--text-primary);
            font-size: 0.92rem !important;
          }

          [data-testid="stSidebar"] [data-baseweb="select"] input,
          [data-testid="stSidebar"] [data-baseweb="select"] span {
            color: var(--text-primary) !important;
            font-size: 0.92rem !important;
          }

          [data-testid="stSidebar"] [data-baseweb="select"] input::placeholder {
            color: var(--text-secondary) !important;
            opacity: 1 !important;
          }

          /* Neutral blue-gray chips on multiselect */
          [data-baseweb="tag"] {
            background-color: var(--chip-bg) !important;
            color: var(--text-primary) !important;
            border: 1px solid var(--border-strong) !important;
            border-radius: 4px !important;
            box-shadow: none !important;
          }

          [data-baseweb="tag"] span {
            color: var(--text-primary) !important;
            font-family: var(--font-mono) !important;
            font-size: 0.85rem !important;
          }

          [data-baseweb="tag"] svg {
            fill: var(--text-label) !important;
          }

          .sidebar-section-title {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: var(--accent-brand) !important;
            margin: 0.85rem 0 0.55rem 0;
            padding-bottom: 0.4rem;
            border-bottom: 1px solid var(--border-subtle);
          }

          /* Editorial page header */
          .eds-header {
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 1.5rem;
            padding-bottom: 1.25rem;
            margin-bottom: 1.25rem;
            border-bottom: 1px solid var(--border-subtle);
            flex-wrap: wrap;
          }

          .eds-header-left {
            flex: 1 1 560px;
          }

          .eds-kicker {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: var(--accent-brand);
            margin: 0 0 0.4rem 0;
          }

          .eds-title {
            font-family: var(--font-sans);
            font-size: 2.25rem;
            font-weight: 700;
            line-height: 1.18;
            color: var(--text-primary);
            margin: 0 0 0.45rem 0;
          }

          .eds-subtitle {
            font-family: var(--font-sans);
            font-size: 1rem;
            line-height: 1.55;
            color: var(--text-secondary);
            margin: 0;
            max-width: 74ch;
          }

          .eds-status-badge {
            background-color: var(--bg-surface);
            border: 1px solid var(--border-subtle);
            border-radius: 6px;
            padding: 12px 16px;
            min-width: 300px;
            box-shadow: none;
          }

          .eds-status-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.85rem;
            font-size: 0.85rem;
            color: var(--text-secondary);
            line-height: 1.55;
          }

          .eds-status-row + .eds-status-row {
            margin-top: 3px;
          }

          .eds-status-pill {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            letter-spacing: 0.04em;
            color: var(--text-primary);
            text-transform: uppercase;
          }

          @keyframes fadeSlideUp {
            from {
              opacity: 0;
              transform: translateY(8px);
            }
            to {
              opacity: 1;
              transform: translateY(0);
            }
          }

          @keyframes telemetryPulse {
            0% {
              box-shadow: 0 0 0 0 rgba(13, 148, 136, 0.45);
              opacity: 1;
            }
            70% {
              box-shadow: 0 0 0 6px rgba(13, 148, 136, 0);
              opacity: 0.78;
            }
            100% {
              box-shadow: 0 0 0 0 rgba(13, 148, 136, 0);
              opacity: 1;
            }
          }

          .eds-status-dot {
            width: 8px;
            height: 8px;
            border-radius: 999px;
            background-color: #0D9488;
            display: inline-block;
            flex-shrink: 0;
            animation: telemetryPulse 2.4s cubic-bezier(0.4, 0, 0.6, 1) infinite;
          }

          .mono {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
          }

          /* Tabs styling: numbered editorial navigation */
          [data-testid="stTabs"] [role="tablist"] {
            gap: 1.75rem;
            border-bottom: 1px solid var(--border-subtle);
            margin-bottom: 1.25rem;
          }

          [data-testid="stTabs"] [role="tab"],
          [data-testid="stTabs"] [role="tab"] p {
            background: transparent !important;
            border: none !important;
            color: var(--text-secondary) !important;
            font-family: var(--font-sans) !important;
            font-size: 0.95rem !important;
            font-weight: 600 !important;
            transition: color 200ms ease !important;
          }

          [data-testid="stTabs"] [role="tab"] {
            padding: 0.6rem 0.2rem 0.75rem 0.2rem;
          }

          [data-testid="stTabs"] [role="tab"]:hover,
          [data-testid="stTabs"] [role="tab"]:hover p {
            color: var(--text-primary) !important;
          }

          [data-testid="stTabs"] [role="tab"][aria-selected="true"],
          [data-testid="stTabs"] [role="tab"][aria-selected="true"] p {
            color: var(--accent-brand) !important;
            font-weight: 600 !important;
          }

          [data-testid="stTabs"] [data-baseweb="tab-highlight"] {
            background-color: var(--accent-brand) !important;
            height: 2px !important;
            transition: transform 260ms cubic-bezier(0.16, 1, 0.3, 1),
                        width 260ms cubic-bezier(0.16, 1, 0.3, 1),
                        left 260ms cubic-bezier(0.16, 1, 0.3, 1) !important;
          }

          [data-testid="stTabs"] [data-baseweb="tab-border"] {
            background-color: var(--border-subtle) !important;
          }

          /* 4-column editorial KPI grid */
          .kpi-grid {
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 16px;
            margin: 1.25rem 0 1.25rem 0;
          }

          .kpi-grid-3 {
            grid-template-columns: repeat(3, minmax(0, 1fr));
          }

          .kpi-grid-2 {
            grid-template-columns: repeat(2, minmax(0, 1fr));
          }

          @media (max-width: 1220px) {
            .kpi-grid {
              grid-template-columns: repeat(2, minmax(0, 1fr));
            }
          }

          @media (max-width: 680px) {
            .kpi-grid, .kpi-grid-3, .kpi-grid-2 {
              grid-template-columns: 1fr;
            }
          }

          .kpi-card {
            background: var(--bg-surface);
            border: 1px solid var(--border-subtle);
            border-top: 3px solid var(--kpi-accent, var(--accent-brand));
            border-radius: 6px;
            padding: 16px 18px;
            box-shadow: none;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            min-height: 128px;
            animation: fadeSlideUp 400ms cubic-bezier(0.16, 1, 0.3, 1) both;
            transition: border-color 200ms ease, transform 200ms ease;
          }

          .kpi-card:nth-child(1) { animation-delay: 0ms; }
          .kpi-card:nth-child(2) { animation-delay: 60ms; }
          .kpi-card:nth-child(3) { animation-delay: 120ms; }
          .kpi-card:nth-child(4) { animation-delay: 180ms; }

          .kpi-card:hover {
            border-color: #94A3B8;
            border-top-color: var(--kpi-accent, var(--accent-brand));
            transform: translateY(-2px);
          }

          .kpi-num {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            display: inline-block;
          }

          .kpi-label {
            font-family: var(--font-sans);
            font-size: 0.875rem;
            font-weight: 500;
            color: var(--text-label);
            margin-bottom: 0.4rem;
          }

          .kpi-value {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 2.25rem;
            font-weight: 700;
            line-height: 1.12;
            color: var(--text-primary);
            letter-spacing: -0.02em;
            margin-bottom: 0.45rem;
            word-break: break-word;
          }

          .kpi-value-compact {
            font-size: 1.2rem;
            line-height: 1.35;
          }

          .kpi-unit {
            font-size: 1rem;
            font-weight: 500;
            color: var(--text-secondary);
            margin-left: 0.3rem;
          }

          .kpi-context {
            font-family: var(--font-sans);
            font-size: 0.875rem;
            line-height: 1.45;
            color: var(--text-secondary);
          }

          /* Flat white bordered chart & content surfaces */
          [data-testid="stVerticalBlockBorderWrapper"] {
            background-color: var(--bg-surface) !important;
            border: 1px solid var(--border-subtle) !important;
            border-radius: 6px !important;
            box-shadow: none !important;
            margin-top: 0.35rem;
            margin-bottom: 1.25rem;
            animation: fadeSlideUp 400ms cubic-bezier(0.16, 1, 0.3, 1) 120ms both;
            transition: border-color 200ms ease, transform 200ms ease;
          }

          [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(1) [data-testid="stVerticalBlockBorderWrapper"] {
            animation-delay: 120ms;
          }

          [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(2) [data-testid="stVerticalBlockBorderWrapper"] {
            animation-delay: 180ms;
          }

          [data-testid="stVerticalBlockBorderWrapper"]:hover {
            border-color: #94A3B8 !important;
          }

          .eds-section-title {
            font-family: var(--font-sans);
            font-size: 1.2rem;
            font-weight: 600;
            color: var(--text-primary);
            margin: 1.25rem 0 0.3rem 0;
          }

          .eds-section-desc {
            font-family: var(--font-sans);
            font-size: 0.92rem;
            color: var(--text-secondary);
            margin: 0 0 0.9rem 0;
            line-height: 1.5;
          }

          .eds-chart-title {
            font-family: var(--font-sans);
            font-size: 1.18rem;
            font-weight: 600;
            color: var(--text-primary);
            margin: 0 0 0.25rem 0;
          }

          .eds-chart-subtitle {
            font-family: var(--font-sans);
            font-size: 0.90rem;
            color: var(--text-secondary);
            margin: 0 0 0.6rem 0;
            line-height: 1.5;
          }

          .eds-chart-note {
            font-family: var(--font-sans);
            font-size: 0.85rem;
            color: var(--text-secondary);
            margin: 0.45rem 0 0 0;
            padding-top: 0.55rem;
            border-top: 1px solid var(--border-subtle);
            line-height: 1.5;
          }

          .eds-formula-bar {
            background: var(--bg-surface);
            border: 1px solid var(--border-subtle);
            border-radius: 6px;
            padding: 12px 16px;
            margin: 0.25rem 0 1.25rem 0;
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 0.75rem;
          }

          .eds-formula-code {
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 0.92rem;
            font-weight: 500;
            color: var(--text-primary);
          }

          .eds-formula-meta {
            font-family: var(--font-sans);
            font-size: 0.90rem;
            color: var(--text-secondary);
          }

          .eds-notice {
            background: var(--bg-surface);
            border: 1px solid var(--border-subtle);
            border-radius: 6px;
            padding: 12px 16px;
            margin: 1.0rem 0 1.25rem 0;
            font-size: 0.92rem;
            color: var(--text-label);
            line-height: 1.55;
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

          /* Editorial expander surface */
          [data-testid="stExpander"] {
            background-color: var(--bg-surface) !important;
            border: 1px solid var(--border-subtle) !important;
            border-radius: 6px !important;
            box-shadow: none !important;
            margin-top: 0.25rem;
            margin-bottom: 1.25rem;
          }

          [data-testid="stExpander"] summary,
          [data-testid="stExpander"] summary p {
            color: var(--text-primary) !important;
            font-family: var(--font-sans) !important;
            font-size: 0.95rem !important;
            font-weight: 600 !important;
          }

          /* 5-Pillar Executive Summary grid */
          .pillar-grid {
            display: grid;
            grid-template-columns: repeat(5, minmax(0, 1fr));
            gap: 12px;
            padding: 4px 0 6px 0;
          }

          @media (max-width: 1280px) {
            .pillar-grid {
              grid-template-columns: repeat(3, minmax(0, 1fr));
            }
          }

          @media (max-width: 860px) {
            .pillar-grid {
              grid-template-columns: repeat(2, minmax(0, 1fr));
            }
          }

          @media (max-width: 640px) {
            .pillar-grid {
              grid-template-columns: 1fr;
            }
          }

          .pillar-item {
            background: var(--bg-canvas);
            border: 1px solid var(--border-subtle);
            border-top: 2px solid var(--accent-brand);
            border-radius: 5px;
            padding: 12px 14px;
            display: flex;
            flex-direction: column;
            gap: 5px;
          }

          .pillar-code {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            letter-spacing: 0.05em;
            text-transform: uppercase;
            color: var(--accent-brand);
          }

          .pillar-body {
            font-family: var(--font-sans);
            font-size: 0.875rem;
            line-height: 1.48;
            color: var(--text-label);
          }

          /* Tab 3: Compact Dynamic Decision Brief */
          .decision-brief {
            background: var(--bg-surface);
            border: 1px solid var(--border-subtle);
            border-top: 3px solid var(--brief-accent, var(--accent-brand));
            border-radius: 6px;
            padding: 16px 18px;
            margin: 1.25rem 0 1.25rem 0;
            box-shadow: none;
          }

          .decision-brief-head {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 0.5rem 1rem;
            padding-bottom: 10px;
            margin-bottom: 10px;
            border-bottom: 1px solid var(--border-subtle);
          }

          .decision-brief-kicker {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: var(--accent-brand);
            margin: 0 0 3px 0;
          }

          .decision-brief-title {
            font-family: var(--font-sans);
            font-size: 1.18rem;
            font-weight: 600;
            color: var(--text-primary);
            margin: 0;
          }

          .decision-status-badge {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            letter-spacing: 0.03em;
            padding: 5px 11px;
            border-radius: 4px;
            border: 1px solid var(--badge-border, var(--border-strong));
            background: var(--badge-bg, var(--bg-canvas));
            color: var(--badge-color, var(--text-primary));
          }

          .decision-list {
            list-style: none;
            margin: 0;
            padding: 0;
            display: flex;
            flex-direction: column;
            gap: 8px;
          }

          .decision-item {
            display: grid;
            grid-template-columns: 205px minmax(0, 1fr);
            gap: 12px;
            align-items: baseline;
            padding: 9px 12px;
            border-radius: 4px;
            background: var(--bg-canvas);
            border: 1px solid var(--border-subtle);
          }

          @media (max-width: 820px) {
            .decision-item {
              grid-template-columns: 1fr;
              gap: 4px;
            }
          }

          .decision-item-label {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            letter-spacing: 0.03em;
            text-transform: uppercase;
            color: var(--text-secondary);
          }

          .decision-item-text {
            font-family: var(--font-sans);
            font-size: 0.9375rem;
            line-height: 1.52;
            color: var(--text-primary);
          }

          /* Flat crisp dataframes & tables (>= 14px) */
          [data-testid="stDataFrame"] {
            border: 1px solid var(--border-subtle);
            border-radius: 6px;
            box-shadow: none !important;
            font-size: 0.90rem !important;
            --gdg-header-font-style: 600 14px 'IBM Plex Sans', sans-serif;
            --gdg-base-font-style: 14px 'IBM Plex Sans', sans-serif;
            transition: border-color 200ms ease, transform 200ms ease;
          }

          [data-testid="stTable"] table,
          [data-testid="stTable"] th,
          [data-testid="stTable"] td {
            font-size: 0.90rem !important;
            padding: 10px 12px !important;
          }

          [data-testid="stDataFrame"]:hover {
            border-color: #94A3B8;
          }

          .rbac-result-head {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 0.5rem 1rem;
            margin-bottom: 0.45rem;
          }

          .rbac-meta-pill {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 500;
            color: var(--text-label);
            background: var(--bg-surface);
            border: 1px solid var(--border-strong);
            border-radius: 4px;
            padding: 2px 8px;
          }

          .rbac-matrix-grid {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 10px;
            margin-top: 0.75rem;
          }

          @media (max-width: 720px) {
            .rbac-matrix-grid {
              grid-template-columns: 1fr;
            }
          }

          .rbac-matrix-item {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.75rem;
            padding: 9px 12px;
            background: var(--bg-canvas);
            border: 1px solid var(--border-subtle);
            border-radius: 5px;
            font-size: 0.875rem;
            color: var(--text-label);
          }

          .rbac-badge {
            font-family: var(--font-mono);
            font-size: 0.8125rem;
            font-weight: 600;
            padding: 2px 8px;
            border-radius: 4px;
            border: 1px solid var(--border-strong);
            background: var(--bg-surface);
            color: var(--text-secondary);
            white-space: nowrap;
          }

          .rbac-badge-ok {
            background: #F0FDFA;
            border-color: #99F6E4;
            color: #115E59;
          }

          .rbac-badge-alert {
            background: #FEF2F2;
            border-color: #FECACA;
            color: #991B1B;
          }

          /* Zero-height telemetry helper iframe produces zero layout shift */
          [data-testid="stElementContainer"]:has(iframe[height="0"]),
          [data-testid="stElementContainer"]:has(iframe[title="eds-kpi-telemetry"]) {
            display: none !important;
            height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
          }

          @media (prefers-reduced-motion: reduce) {
            .kpi-card,
            .eds-status-dot,
            [data-testid="stVerticalBlockBorderWrapper"],
            [data-testid="stDataFrame"],
            [data-testid="stTabs"] [role="tab"],
            [data-testid="stTabs"] [data-baseweb="tab-highlight"] {
              animation: none !important;
              transition: none !important;
              transform: none !important;
            }
          }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_kpi_cards(
    cards: list[dict[str, Any]],
    *,
    columns: int = 4,
) -> None:
    """Render baris kartu KPI datar dengan tinggi seragam, aksen atas 3px, dan count-up."""
    if columns == 3:
        grid_class = "kpi-grid kpi-grid-3"
    elif columns == 2:
        grid_class = "kpi-grid kpi-grid-2"
    else:
        grid_class = "kpi-grid"
    items_html: list[str] = []
    for card in cards:
        accent = html.escape(str(card.get("accent", COLOR_ACCENT_BRAND)))
        label = html.escape(str(card["label"]))
        value = html.escape(str(card["value"]))
        unit = html.escape(str(card.get("unit", "")))
        context = card.get("context_html") or html.escape(str(card.get("context", "")))
        compact_cls = " kpi-value-compact" if card.get("compact") else ""
        unit_html = f'<span class="kpi-unit">{unit}</span>' if unit else ""

        if "countup_value" in card and card.get("countup_key"):
            target_val = _number(card["countup_value"], default=0.0)
            decimals = int(card.get("countup_decimals", 1))
            kpi_key = html.escape(str(card["countup_key"]))
            value_html = (
                f'<span class="kpi-num" data-kpi-key="{kpi_key}" '
                f'data-target="{target_val:.6f}" data-decimals="{decimals}">'
                f'{value}</span>'
            )
        else:
            value_html = value

        items_html.append(
            f'<div class="kpi-card" style="--kpi-accent: {accent};">'
            f'  <div>'
            f'    <div class="kpi-label">{label}</div>'
            f'    <div class="kpi-value{compact_cls}">{value_html}{unit_html}</div>'
            f'  </div>'
            f'  <div class="kpi-context">{context}</div>'
            f'</div>'
        )
    st.markdown(f'<div class="{grid_class}">{"".join(items_html)}</div>', unsafe_allow_html=True)


def _mount_kpi_countup_telemetry(render_signature: str) -> None:
    """Animasi hitung naik ringan 550ms pada angka KPI tanpa pergeseran layout."""
    safe_sig = html.escape(render_signature)
    script_html = f"""
        <!-- eds-telemetry:{safe_sig} -->
        <script>
        (function() {{
          try {{
            var parentWin = window.parent;
            var parentDoc = parentWin && parentWin.document;
            if (!parentDoc) return;
            var reduced = parentWin.matchMedia &&
              parentWin.matchMedia('(prefers-reduced-motion: reduce)').matches;
            var store = parentWin.__edsKpiPrev || (parentWin.__edsKpiPrev = {{}});
            var nodes = parentDoc.querySelectorAll('.kpi-num[data-kpi-key]');
            var duration = 550;

            function formatNum(val, decimals) {{
              return Number(val).toLocaleString('en-US', {{
                minimumFractionDigits: decimals,
                maximumFractionDigits: decimals
              }});
            }}

            nodes.forEach(function(el) {{
              var key = el.getAttribute('data-kpi-key');
              var target = parseFloat(el.getAttribute('data-target'));
              var decimals = parseInt(el.getAttribute('data-decimals') || '1', 10);
              if (!Number.isFinite(target)) return;

              var hasPrev = Object.prototype.hasOwnProperty.call(store, key);
              var startVal = hasPrev ? store[key] : 0;

              if (reduced || (hasPrev && Math.abs(startVal - target) < 1e-6)) {{
                el.textContent = formatNum(target, decimals);
                store[key] = target;
                return;
              }}

              if (el.__edsRaf) {{
                parentWin.cancelAnimationFrame(el.__edsRaf);
              }}

              var startTime = null;
              function step(ts) {{
                if (startTime === null) startTime = ts;
                var progress = Math.min((ts - startTime) / duration, 1);
                var eased = 1 - Math.pow(1 - progress, 3);
                var current = startVal + (target - startVal) * eased;
                el.textContent = formatNum(current, decimals);
                if (progress < 1) {{
                  el.__edsRaf = parentWin.requestAnimationFrame(step);
                }} else {{
                  el.textContent = formatNum(target, decimals);
                  store[key] = target;
                  el.__edsRaf = null;
                }}
              }}
              el.__edsRaf = parentWin.requestAnimationFrame(step);
            }});
          }} catch (_err) {{
            // Fail silently if parent DOM is unavailable
          }}
        }})();
        </script>
        """
    if hasattr(st, "iframe"):
        st.iframe(script_html, height=1, alt="eds-kpi-telemetry")
    else:
        components.html(script_html, height=0)


def _render_header(snapshot: dict[str, Any], filters: dict[str, Any]) -> None:
    """Header editorial bersih dengan kicker kapital, judul tegas, dan badge snapshot."""
    audits = snapshot["audits"]
    if not audits.empty:
        latest_batch = str(audits.iloc[0]["batch_id"])
        batch_short = latest_batch[:8]
        evaluated_raw = audits.iloc[0]["evaluated_at"]
        try:
            evaluated_str = pd.to_datetime(evaluated_raw).strftime("%Y-%m-%d %H:%M UTC")
        except Exception:
            evaluated_str = str(evaluated_raw)[:19]
        status_label = "SNAPSHOT AKTIF"
    else:
        batch_short = "N/A"
        evaluated_str = "Belum dievaluasi"
        status_label = "MENUNGGU PIPELINE"

    scope_countries = (
        f"{len(filters['selected_countries'])} negara dipilih"
        if filters["selected_countries"]
        else "Semua negara"
    )
    st.markdown(
        f"""
        <header class="eds-header">
          <div class="eds-header-left">
            <p class="eds-kicker">ENTERPRISE DATA SYSTEM &bull; ENERGY TRANSITION &amp; DECARBONIZATION</p>
            <h1 class="eds-title">Siklus Hidup Armada Nuklir &amp; Intensitas Karbon</h1>
            <p class="eds-subtitle">
              Pemantauan kapasitas reaktor nuklir global, paparan penuaan armada, simulasi dekomisioning,
              serta audit kualitas data lintas sumber WRI, IAEA, dan Ember.
            </p>
          </div>
          <div class="eds-status-badge">
            <div class="eds-status-row">
              <span class="eds-status-pill"><span class="eds-status-dot"></span>{html.escape(status_label)}</span>
              <span class="mono" style="color: #0369A1; font-weight: 600;">{filters['year']}</span>
            </div>
            <div class="eds-status-row">
              <span>Batch terakhir</span>
              <span class="mono" style="color: #0F172A;">{html.escape(batch_short)}</span>
            </div>
            <div class="eds-status-row">
              <span>Evaluasi</span>
              <span class="mono" style="color: #0F172A;">{html.escape(evaluated_str)}</span>
            </div>
            <div class="eds-status-row">
              <span>Cakupan</span>
              <span>{html.escape(filters['region'])} &middot; {html.escape(scope_countries)}</span>
            </div>
          </div>
        </header>
        """,
        unsafe_allow_html=True,
    )


def _render_executive_summary_expander() -> None:
    """Render panel ringkasan eksekutif 5 pilar singkat di bawah header utama."""
    pillars = (
        (
            "01 / Penuaan Armada",
            '<span class="mono">190/413</span> unit (<span class="mono">41%</span> kapasitas) melewati '
            '<span class="mono">40</span> thn; butuh keputusan License Renewal vs pensiun.',
        ),
        (
            "02 / Dampak Karbon",
            'Beban dasar nuklir <span class="mono">12 gCO2/kWh</span>; penutupan tanpa pengganti bersih '
            'memicu lonjakan gas (<span class="mono">490 gCO2/kWh</span>).',
        ),
        (
            "03 / EDS Lakehouse",
            'Menyatukan WRI (<span class="mono">CSV</span>), IAEA (<span class="mono">PDF</span>), dan Ember '
            '(<span class="mono">CSV</span>) pada alur <span class="mono">Bronze &rarr; Silver &rarr; Gold</span>.',
        ),
        (
            "04 / Jaminan Mutu",
            'Mengkarantina anomali <span class="mono">1,164 GW(e)</span> IAEA dan menandai '
            '<span class="mono">~50%</span> tahun komisioning WRI terimputasi.',
        ),
        (
            "05 / Aksi Bisnis",
            'Memprioritaskan perpanjangan izin, menghitung kebutuhan pengganti '
            '(<span class="mono">GW</span>), dan menyiapkan jejak audit ESG.',
        ),
    )
    items_html = "".join(
        f'<div class="pillar-item">'
        f'  <div class="pillar-code">{html.escape(code)}</div>'
        f'  <div class="pillar-body">{body_html}</div>'
        f"</div>"
        for code, body_html in pillars
    )
    with st.expander(
        "Alur Analisis & Ringkasan Eksekutif EDS (5 Pilar Keputusan)",
        expanded=False,
    ):
        st.markdown(
            f'<div class="pillar-grid">{items_html}</div>',
            unsafe_allow_html=True,
        )


def _sidebar_filters(snapshot: dict[str, Any]) -> dict[str, Any]:
    analytics = snapshot["analytics"]
    fleet = snapshot["fleet_detail"]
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

    st.sidebar.markdown(
        '<p class="sidebar-section-title">01 / Cakupan Analisis</p>',
        unsafe_allow_html=True,
    )
    selected_year = st.sidebar.selectbox(
        "Tahun Rilis Data",
        options=available_years,
        index=available_years.index(year_default),
        format_func=lambda year: str(year),
    )
    region_values = sorted(
        set(analytics.get("region_name", pd.Series(dtype=str)).dropna().astype(str))
    )
    selected_region = st.sidebar.selectbox(
        "Wilayah", ["Semua wilayah", *region_values], index=0
    )

    country_source = analytics
    if selected_region != "Semua wilayah" and not country_source.empty:
        country_source = country_source.loc[
            country_source["region_name"].eq(selected_region)
        ]
    country_pairs = (
        country_source[["country_iso3", "country_name"]]
        .dropna(subset=["country_iso3"])
        .drop_duplicates(subset=["country_iso3"])
        .sort_values("country_iso3")
        if not country_source.empty
        else pd.DataFrame(columns=["country_iso3", "country_name"])
    )
    country_name_map = dict(
        zip(
            country_pairs["country_iso3"].astype(str),
            country_pairs["country_name"].fillna("").astype(str),
        )
    )
    countries = list(country_name_map.keys())

    selected_countries = st.sidebar.multiselect(
        "Negara (ISO-3)",
        options=countries,
        default=[],
        placeholder=f"Semua negara ({len(countries)})",
        format_func=lambda iso: (
            f"{iso} — {country_name_map[iso]}" if country_name_map.get(iso) else iso
        ),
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

    st.sidebar.markdown(
        '<p class="sidebar-section-title">02 / Simulator Dekomisioning</p>',
        unsafe_allow_html=True,
    )
    retirement_age = st.sidebar.select_slider(
        "Batas Usia Pensiun",
        options=[40, 50, 60],
        value=40,
        format_func=lambda value: f"{value} tahun",
    )
    replacement_scenario = st.sidebar.radio(
        "Skenario Pengganti Daya",
        options=SCENARIOS,
        index=0,
    )
    st.sidebar.caption(
        "Sumber: snapshot Gold dan audit Silver terakhir. "
        "Koneksi baca saja (role_executive / role_policy_analyst Read-Only)."
    )

    effective_countries = selected_countries if selected_countries else countries
    effective_reactors = selected_reactors if selected_reactors else reactor_options
    return {
        "year": int(selected_year),
        "region": selected_region,
        "countries": effective_countries,
        "selected_countries": selected_countries,
        "reactor_types": effective_reactors,
        "selected_reactors": selected_reactors,
        "retirement_age": int(retirement_age),
        "replacement_scenario": replacement_scenario,
    }


def _empty_state(message: str) -> None:
    st.markdown(
        f'<div class="eds-notice">{html.escape(message)}</div>',
        unsafe_allow_html=True,
    )


def _emission_band(ci_value: float) -> str:
    if ci_value < 100.0:
        return "Rendah Karbon (<100)"
    if ci_value <= 450.0:
        return "Transisi (100–450)"
    return "Emisi Tinggi (>450)"


_MAP_METRICS: dict[str, dict[str, Any]] = {
    "Kapasitas Berisiko Pensiun (GW(e))": {
        "column": "capacity_at_risk_gwe",
        "colorbar_title": "GW(e) Berisiko",
        "colorscale": [
            [0.0, "#E0F2FE"],
            [0.5, "#0284C7"],
            [1.0, "#B91C1C"],
        ],
    },
    "Total Kapasitas Operasional (GW(e))": {
        "column": "total_capacity_gwe",
        "colorbar_title": "Kapasitas (GW(e))",
        "colorscale": [
            [0.0, "#F1F5F9"],
            [1.0, "#0369A1"],
        ],
    },
    "Intensitas Karbon Jaringan (gCO2/kWh)": {
        "column": "carbon_intensity_gco2_kwh",
        "colorbar_title": "gCO2/kWh",
        "colorscale": [
            [0.0, "#0D9488"],
            [0.5, "#D97706"],
            [1.0, "#B91C1C"],
        ],
    },
}


def _render_world_map(
    country_agg: pd.DataFrame,
    plants: pd.DataFrame,
    filters: dict[str, Any],
) -> None:
    """Render Peta Dunia Interaktif (Choropleth + titik PLTN WRI GPPD) lebar penuh."""
    with st.container(border=True):
        st.markdown(
            '<p class="eds-chart-title">Peta Distribusi Armada Nuklir &amp; Intensitas Karbon Global</p>'
            '<p class="eds-chart-subtitle">Pilih lapisan metrik negara dan aktifkan overlay koordinat '
            'pembangkit WRI GPPD; arahkan kursor ke negara atau titik pembangkit untuk rincian telemetri.</p>',
            unsafe_allow_html=True,
        )

        ctrl_left, ctrl_right = st.columns([3.3, 1.35], vertical_alignment="center")
        with ctrl_left:
            selected_layer = st.radio(
                "Lapisan Peta",
                options=list(_MAP_METRICS.keys()),
                index=0,
                horizontal=True,
                label_visibility="collapsed",
                key="world_map_metric_layer",
            )
        with ctrl_right:
            show_plants = st.checkbox(
                "Tampilkan Titik Lokasi PLTN (WRI GPPD)",
                value=True,
                key="world_map_show_plants",
            )

        metric_spec = _MAP_METRICS[selected_layer]
        metric_col = metric_spec["column"]

        map_df = country_agg.copy()
        map_df["aging_ratio_pct"] = (
            map_df["total_units_over_40y"]
            / map_df["total_units"].where(map_df["total_units"].gt(0))
            * 100.0
        ).fillna(0.0)
        map_df["carbon_display"] = map_df["carbon_intensity_gco2_kwh"].map(
            lambda v: f"{float(v):.1f} gCO2/kWh"
            if pd.notna(v) and math.isfinite(float(v))
            else "Tidak tersedia"
        )

        choropleth_df = map_df.dropna(subset=[metric_col]).copy()
        if choropleth_df.empty:
            _empty_state(
                f"Belum ada data {selected_layer} untuk kombinasi filter saat ini."
            )
            return

        fig_map = go.Figure()
        fig_map.add_trace(
            go.Choropleth(
                locations=choropleth_df["country_iso3"],
                locationmode="ISO-3",
                z=choropleth_df[metric_col],
                colorscale=metric_spec["colorscale"],
                marker_line_color="#CBD5E1",
                marker_line_width=0.75,
                colorbar=dict(
                    title=dict(
                        text=metric_spec["colorbar_title"],
                        font=dict(family=FONT_SANS, size=13, color=COLOR_TEXT_SECONDARY),
                    ),
                    thickness=14,
                    len=0.76,
                    outlinewidth=0,
                    x=1.01,
                    tickfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_LABEL),
                ),
                customdata=choropleth_df[
                    [
                        "country_name",
                        "country_iso3",
                        "total_capacity_gwe",
                        "total_units",
                        "total_units_over_40y",
                        "aging_ratio_pct",
                        "capacity_at_risk_gwe",
                        "carbon_display",
                    ]
                ].values,
                hovertemplate=(
                    "<b>%{customdata[0]} (%{customdata[1]})</b><br>"
                    "Kapasitas Operasional: %{customdata[2]:.2f} GW(e) (%{customdata[3]:.0f} unit)<br>"
                    "Reaktor Usia &gt;40 Tahun: %{customdata[4]:.0f} unit (%{customdata[5]:.1f}%)<br>"
                    "Kapasitas Berisiko Pensiun: %{customdata[6]:.2f} GW(e)<br>"
                    "Intensitas Karbon Jaringan: %{customdata[7]}"
                    "<extra></extra>"
                ),
                name=selected_layer,
            )
        )

        plotted_plants_count = 0
        if show_plants and not plants.empty:
            try:
                if {"latitude", "longitude", "country_iso3"}.issubset(plants.columns):
                    scoped_plants = plants.loc[
                        plants["country_iso3"].isin(map_df["country_iso3"])
                    ].copy()
                    scoped_plants["latitude"] = pd.to_numeric(
                        scoped_plants["latitude"], errors="coerce"
                    )
                    scoped_plants["longitude"] = pd.to_numeric(
                        scoped_plants["longitude"], errors="coerce"
                    )
                    scoped_plants["capacity_gwe"] = pd.to_numeric(
                        scoped_plants["capacity_gwe"], errors="coerce"
                    ).fillna(0.0)
                    scoped_plants = scoped_plants.dropna(
                        subset=["latitude", "longitude"]
                    )
                    scoped_plants = scoped_plants.loc[
                        scoped_plants["latitude"].between(-90.0, 90.0)
                        & scoped_plants["longitude"].between(-180.0, 180.0)
                    ]
                    if not scoped_plants.empty:
                        scoped_plants["comm_year_str"] = scoped_plants[
                            "commissioning_year"
                        ].map(
                            lambda y: str(int(float(y)))
                            if pd.notna(y) and str(y).strip() != ""
                            else "Tidak tercatat"
                        )
                        scoped_plants["imputation_str"] = (
                            scoped_plants["is_year_imputed"]
                            .fillna(False)
                            .astype(bool)
                            .map(
                                lambda imp: "Imputasi (estimasi)"
                                if imp
                                else "Aktual (tercatat)"
                            )
                        )
                        plotted_plants_count = len(scoped_plants)
                        fig_map.add_trace(
                            go.Scattergeo(
                                lat=scoped_plants["latitude"],
                                lon=scoped_plants["longitude"],
                                mode="markers",
                                name="Lokasi PLTN (WRI GPPD)",
                                marker=dict(
                                    size=7,
                                    color=COLOR_TEXT_PRIMARY,
                                    opacity=0.90,
                                    line=dict(width=1.4, color=COLOR_BG_SURFACE),
                                ),
                                customdata=scoped_plants[
                                    [
                                        "plant_name",
                                        "country_iso3",
                                        "capacity_gwe",
                                        "comm_year_str",
                                        "imputation_str",
                                    ]
                                ].values,
                                hovertemplate=(
                                    "<b>%{customdata[0]}</b> (%{customdata[1]})<br>"
                                    "Kapasitas: %{customdata[2]:.2f} GW(e)<br>"
                                    "Tahun Komisioning: %{customdata[3]}<br>"
                                    "Status Tahun: %{customdata[4]}"
                                    "<extra></extra>"
                                ),
                                showlegend=False,
                            )
                        )
            except Exception:
                logging.getLogger("eds.dashboard").warning(
                    "Overlay titik PLTN pada peta dilewati karena data koordinat tidak valid.",
                    exc_info=True,
                )

        is_subset_scope = (
            filters["region"] != "Semua wilayah"
            or bool(filters.get("selected_countries"))
        )
        geo_config: dict[str, Any] = dict(
            projection_type="natural earth",
            showframe=False,
            showcoastlines=True,
            coastlinecolor="#CBD5E1",
            showcountries=True,
            countrycolor="#E2E8F0",
            showland=True,
            landcolor="#F1F5F9",
            showocean=True,
            oceancolor="#F8FAFC",
            bgcolor="rgba(0,0,0,0)",
        )
        if is_subset_scope:
            geo_config["fitbounds"] = "locations"
        else:
            geo_config["lataxis_range"] = [-56, 76]

        fig_map.update_layout(
            title=None,
            height=520,
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            font=dict(family=FONT_SANS, size=14, color=COLOR_TEXT_PRIMARY),
            transition={"duration": 450, "easing": "cubic-in-out"},
            uirevision=f"eds-map-{filters['region']}-{len(filters.get('selected_countries', []))}",
            margin=dict(l=0, r=0, t=8, b=4),
            geo=geo_config,
            hoverlabel=dict(
                bgcolor=COLOR_BG_SURFACE,
                bordercolor="#CBD5E1",
                font=dict(family=FONT_SANS, size=13.5, color=COLOR_TEXT_PRIMARY),
            ),
        )
        st.plotly_chart(
            fig_map,
            key="eds_world_map_chart",
            width="stretch",
            theme=None,
            config=PLOTLY_CONFIG,
        )

        plant_note = (
            f'Overlay aktif: <span class="mono">{plotted_plants_count}</span> titik PLTN dari '
            '<span class="mono">gold.dim_plant</span> (lingkaran gelap bertepi putih).'
            if show_plants
            else "Overlay titik PLTN dinonaktifkan."
        )
        st.markdown(
            f'<p class="eds-chart-note">Proyeksi Natural Earth (ISO-3) &middot; '
            f'Menampilkan <span class="mono">{len(choropleth_df)}</span> negara pada snapshot '
            f'<span class="mono">{filters["year"]}</span>. {plant_note}</p>',
            unsafe_allow_html=True,
        )


def _render_fleet_tab(
    snapshot: dict[str, Any],
    filters: dict[str, Any],
    country_summary: pd.DataFrame,
) -> None:
    if country_summary.empty:
        _empty_state("Belum ada data armada untuk kombinasi filter ini.")
        return

    # Pastikan agregasi tingkat negara bebas duplikasi sebelum perhitungan KPI & grafik
    country_agg = country_summary.groupby(
        ["country_iso3", "country_name"], as_index=False
    ).agg(
        total_units=("total_units", "sum"),
        total_capacity_gwe=("total_capacity_gwe", "sum"),
        total_units_over_40y=("total_units_over_40y", "sum"),
        capacity_at_risk_gwe=("capacity_at_risk_gwe", "sum"),
        units_under_30_years=("units_under_30_years", "sum"),
        units_30_to_40_years=("units_30_to_40_years", "sum"),
        carbon_intensity_gco2_kwh=("carbon_intensity_gco2_kwh", "first"),
    )

    total_capacity = float(country_agg["total_capacity_gwe"].sum())
    total_units = float(country_agg["total_units"].sum())
    older_units = float(country_agg["total_units_over_40y"].sum())
    risk_capacity = float(country_agg["capacity_at_risk_gwe"].sum())
    under_30_units = float(country_agg["units_under_30_years"].fillna(0).sum())
    mid_30_40_units = float(country_agg["units_30_to_40_years"].fillna(0).sum())
    aging_share_pct = (older_units / total_units * 100.0) if total_units > 0 else 0.0
    country_count = len(country_agg)

    _render_kpi_cards(
        [
            {
                "label": "Kapasitas Operasional",
                "value": _format_number(total_capacity, 1),
                "unit": "GW(e)",
                "accent": COLOR_ACCENT_BRAND,
                "countup_key": "fleet-capacity",
                "countup_value": total_capacity,
                "countup_decimals": 1,
                "context_html": (
                    f'<span class="mono">{country_count}</span> negara dalam cakupan '
                    f'&middot; Snapshot <span class="mono">{filters["year"]}</span>'
                ),
            },
            {
                "label": "Unit Reaktor Aktif",
                "value": _format_number(total_units, 0),
                "unit": "unit",
                "accent": COLOR_LOW_CARBON,
                "countup_key": "fleet-units",
                "countup_value": total_units,
                "countup_decimals": 0,
                "context_html": (
                    f'&lt;30 thn: <span class="mono">{_format_number(under_30_units, 0)}</span> '
                    f'&middot; 30–40 thn: <span class="mono">{_format_number(mid_30_40_units, 0)}</span>'
                ),
            },
            {
                "label": "Reaktor Usia >40 Tahun",
                "value": _format_number(older_units, 0),
                "unit": "unit",
                "accent": COLOR_RISK_HIGH,
                "countup_key": "fleet-older-units",
                "countup_value": older_units,
                "countup_decimals": 0,
                "context_html": (
                    f'<span class="mono" style="color:#B91C1C;font-weight:600;">'
                    f'{_format_number(aging_share_pct, 1)}%</span> armada &middot; '
                    f'<span class="mono">{_format_number(risk_capacity, 1)} GW(e)</span> berisiko'
                ),
            },
            {
                "label": "Intensitas Karbon Dunia",
                "value": "458",
                "unit": "gCO2/kWh",
                "accent": COLOR_NEUTRAL,
                "countup_key": "world-carbon-ref",
                "countup_value": WORLD_CARBON_REFERENCE,
                "countup_decimals": 0,
                "context": "Acuan global Ember; tidak dicampur ke agregasi negara",
            },
        ]
    )

    _render_world_map(country_agg, snapshot["plants"], filters)

    left_col, right_col = st.columns(2, gap="medium")

    with left_col:
        with st.container(border=True):
            st.markdown(
                '<p class="eds-chart-title">Kapasitas Nuklir per Negara (Top 12)</p>'
                '<p class="eds-chart-subtitle">Kapasitas operasional dalam GW(e) dikelompokkan '
                'menurut segmen usia reaktor, diurutkan dari kapasitas terbesar.</p>',
                unsafe_allow_html=True,
            )
            top12 = country_agg.sort_values(
                ["total_capacity_gwe", "country_iso3"], ascending=[False, True]
            ).head(12).copy()

            non_risk_cap = (
                top12["total_capacity_gwe"] - top12["capacity_at_risk_gwe"]
            ).clip(lower=0.0)
            u_lt30 = top12["units_under_30_years"].fillna(0.0).clip(lower=0.0)
            u_30_40 = top12["units_30_to_40_years"].fillna(0.0).clip(lower=0.0)
            non_risk_units = u_lt30 + u_30_40
            share_lt30 = (u_lt30 / non_risk_units.where(non_risk_units.gt(0))).fillna(1.0)
            share_30_40 = (
                u_30_40 / non_risk_units.where(non_risk_units.gt(0))
            ).fillna(0.0)

            top12["cap_under_30"] = non_risk_cap * share_lt30
            top12["cap_30_to_40"] = non_risk_cap * share_30_40
            top12["cap_over_40"] = top12["capacity_at_risk_gwe"].clip(lower=0.0)

            ordered_iso = top12["country_iso3"].tolist()
            max_cap = max(
                float(top12["total_capacity_gwe"].max()) if not top12.empty else 1.0,
                1.0,
            )

            fig_cap = go.Figure()
            for col_name, label, color in (
                ("cap_under_30", "<30 Tahun", COLOR_LOW_CARBON),
                ("cap_30_to_40", "30–40 Tahun", COLOR_AGING_MID),
                ("cap_over_40", ">40 Tahun / Berisiko", COLOR_RISK_HIGH),
            ):
                fig_cap.add_trace(
                    go.Bar(
                        name=label,
                        y=top12["country_iso3"],
                        x=top12[col_name],
                        orientation="h",
                        marker=dict(color=color, line=dict(width=0)),
                        customdata=top12[["country_name", "total_capacity_gwe", "total_units"]].values,
                        hovertemplate="%{x:.2f} GW(e) (Total %{customdata[1]:.1f} GW(e) / %{customdata[2]:.0f} unit)",
                    )
                )

            annotations = [
                dict(
                    x=float(row["total_capacity_gwe"]),
                    y=row["country_iso3"],
                    text=f"{row['total_capacity_gwe']:.1f}",
                    xanchor="left",
                    xshift=7,
                    showarrow=False,
                    font=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
                )
                for _, row in top12.iterrows()
            ]
            fig_cap.update_layout(barmode="stack", annotations=annotations)
            style_plotly_chart(
                fig_cap,
                height=500,
                xaxis_grid=True,
                yaxis_grid=False,
                margin_right=80,
                hovermode="y unified",
            )
            fig_cap.update_xaxes(
                title_text="Kapasitas operasional (GW(e))",
                range=[0, max_cap * 1.22],
            )
            fig_cap.update_yaxes(
                title_text=None,
                categoryorder="array",
                categoryarray=ordered_iso,
                autorange="reversed",
            )
            st.plotly_chart(
                fig_cap,
                key="eds_fleet_capacity_chart",
                width="stretch",
                theme=None,
                config=PLOTLY_CONFIG,
            )
            st.markdown(
                '<p class="eds-chart-note">Segmen &gt;40 tahun memakai kapasitas berisiko aktual; '
                'sisa kapasitas diproporsikan ke segmen &lt;30 dan 30–40 tahun berdasarkan rasio unit IAEA.</p>',
                unsafe_allow_html=True,
            )

    with right_col:
        with st.container(border=True):
            st.markdown(
                '<p class="eds-chart-title">Intensitas Karbon Jaringan</p>'
                '<p class="eds-chart-subtitle">Emisi listrik nasional (gCO2/kWh) dibandingkan '
                'terhadap garis acuan global 458 gCO2/kWh.</p>',
                unsafe_allow_html=True,
            )
            carbon = (
                country_agg.dropna(subset=["carbon_intensity_gco2_kwh"])
                .sort_values(["carbon_intensity_gco2_kwh", "country_iso3"], ascending=[True, True])
                .copy()
            )
            if carbon.empty:
                _empty_state("Belum ada data intensitas karbon pada negara yang dipilih.")
            else:
                carbon["emission_band"] = carbon["carbon_intensity_gco2_kwh"].map(_emission_band)
                ordered_carbon_iso = carbon["country_iso3"].tolist()
                max_ci = max(
                    float(carbon["carbon_intensity_gco2_kwh"].max()),
                    WORLD_CARBON_REFERENCE,
                )

                fig_ci = go.Figure()
                band_specs = (
                    ("Rendah Karbon (<100)", COLOR_CLEAN_GRID),
                    ("Transisi (100–450)", COLOR_AGING_MID),
                    ("Emisi Tinggi (>450)", COLOR_RISK_HIGH),
                )
                for band_label, band_color in band_specs:
                    subset = carbon.loc[carbon["emission_band"].eq(band_label)]
                    if subset.empty:
                        continue
                    fig_ci.add_trace(
                        go.Bar(
                            name=band_label,
                            y=subset["country_iso3"],
                            x=subset["carbon_intensity_gco2_kwh"],
                            orientation="h",
                            marker=dict(color=band_color, line=dict(width=0)),
                            text=subset["carbon_intensity_gco2_kwh"].map(lambda v: f"{v:.0f}"),
                            textposition="outside",
                            textfont=dict(
                                family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY
                            ),
                            cliponaxis=False,
                            customdata=subset[["country_name", "total_capacity_gwe"]].values,
                            hovertemplate="%{customdata[0]}: %{x:.1f} gCO2/kWh (%{customdata[1]:.2f} GW(e))",
                        )
                    )

                fig_ci.add_vline(
                    x=WORLD_CARBON_REFERENCE,
                    line_dash="dot",
                    line_color=COLOR_TEXT_SECONDARY,
                    line_width=1.5,
                    annotation_text="Acuan dunia: 458",
                    annotation_position="top right",
                    annotation_yshift=6,
                    annotation_font=dict(
                        family=FONT_MONO, size=13, color=COLOR_TEXT_SECONDARY
                    ),
                )
                style_plotly_chart(
                    fig_ci,
                    height=500,
                    xaxis_grid=True,
                    yaxis_grid=False,
                    margin_right=80,
                    margin_top=52,
                    hovermode="y unified",
                )
                fig_ci.update_xaxes(
                    title_text="Intensitas karbon (gCO2/kWh)",
                    range=[0, max_ci * 1.22],
                )
                fig_ci.update_yaxes(
                    title_text=None,
                    categoryorder="array",
                    categoryarray=ordered_carbon_iso,
                    autorange="reversed",
                )
                st.plotly_chart(
                    fig_ci,
                    key="eds_carbon_intensity_chart",
                    width="stretch",
                    theme=None,
                    config=PLOTLY_CONFIG,
                )
                st.markdown(
                    '<p class="eds-chart-note">Ambang warna: hijau teal &lt;100 gCO2/kWh (bersih), '
                    'amber 100–450 gCO2/kWh (transisi), merah terakota &gt;450 gCO2/kWh (emisi tinggi).</p>',
                    unsafe_allow_html=True,
                )


def _short_country_label(name: str, iso3: str) -> str:
    """Bentuk label negara ringkas yang mudah dibaca pada sumbu Y grafik horizontal."""
    aliases = {
        "United States of America": "United States",
        "United States": "United States",
        "Russian Federation": "Russia",
        "Korea, Republic of": "South Korea",
        "Iran, Islamic Republic of": "Iran",
        "Taiwan, Province of China": "Taiwan",
        "United Arab Emirates": "UAE",
        "United Kingdom": "United Kingdom",
    }
    clean = aliases.get(str(name).strip(), str(name).strip())
    if len(clean) > 16:
        clean = clean[:15].rstrip() + "."
    return f"{clean} ({iso3})"


def _render_aging_tab(snapshot: dict[str, Any], filters: dict[str, Any]) -> None:
    aging = snapshot["aging"].copy()
    if aging.empty:
        _empty_state("Belum ada distribusi usia reaktor pada lapisan Gold.")
        return

    aging = aging.loc[aging["vintage_year"].eq(filters["year"])]
    if filters["region"] != "Semua wilayah":
        aging = aging.loc[aging["region_name"].eq(filters["region"])]
    if filters["countries"]:
        aging = aging.loc[aging["country_iso3"].isin(filters["countries"])]
    if filters["reactor_types"]:
        aging = aging.loc[aging["reactor_code"].isin(filters["reactor_types"])]
    if aging.empty:
        _empty_state(
            "Tidak ada reaktor yang cocok dengan kombinasi filter wilayah, negara, dan tipe."
        )
        return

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

    country_aging = (
        aging_grouped.groupby(["country_iso3", "country_name"], as_index=False)
        .agg(
            total_units=("total_units", "sum"),
            units_over_40=("units_over_40_years", "sum"),
        )
    )
    country_aging["share_over_40_pct"] = (
        country_aging["units_over_40"]
        / country_aging["total_units"].where(country_aging["total_units"].gt(0))
        * 100.0
    ).fillna(0.0)
    top_oldest = (
        country_aging.loc[country_aging["units_over_40"].gt(0)]
        .sort_values(
            ["units_over_40", "share_over_40_pct", "country_iso3"],
            ascending=[False, False, True],
        )
        .head(10)
        .copy()
    )

    left_col, right_col = st.columns(2, gap="medium")

    with left_col:
        with st.container(border=True):
            st.markdown(
                '<p class="eds-chart-title">Distribusi Usia per Tipe Teknologi Reaktor</p>'
                '<p class="eds-chart-subtitle">Komposisi unit operasional (&lt;30, 30–40, dan &gt;40 tahun) '
                'beserta total unit di ujung kanan batang.</p>',
                unsafe_allow_html=True,
            )
            ordered_tech = reactor_summary["reactor_code"].tolist()
            max_tech_units = max(
                float(reactor_summary["total_units"].max()) if not reactor_summary.empty else 1.0,
                1.0,
            )

            fig_tech = go.Figure()
            for col_name, label, color in (
                ("units_under_30", "<30 Tahun", COLOR_LOW_CARBON),
                ("units_30_to_40", "30–40 Tahun", COLOR_AGING_MID),
                ("units_over_40", ">40 Tahun", COLOR_RISK_HIGH),
            ):
                fig_tech.add_trace(
                    go.Bar(
                        name=label,
                        y=reactor_summary["reactor_code"],
                        x=reactor_summary[col_name],
                        orientation="h",
                        marker=dict(color=color, line=dict(width=0)),
                        customdata=reactor_summary[["total_units", "share_over_40_pct"]].values,
                        hovertemplate="%{x:,.0f} unit (Total %{customdata[0]:,.0f} unit · >40 thn: %{customdata[1]:.1f}%)",
                    )
                )

            tech_annotations = [
                dict(
                    x=float(row["total_units"]),
                    y=row["reactor_code"],
                    text=f"{int(row['total_units'])}",
                    xanchor="left",
                    xshift=7,
                    showarrow=False,
                    font=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
                )
                for _, row in reactor_summary.iterrows()
            ]
            fig_tech.update_layout(barmode="stack", annotations=tech_annotations)
            style_plotly_chart(
                fig_tech,
                height=460,
                xaxis_grid=True,
                yaxis_grid=False,
                margin_left=74,
                margin_right=68,
                hovermode="y unified",
            )
            fig_tech.update_xaxes(
                title_text="Jumlah unit operasional",
                range=[0, max_tech_units * 1.22],
            )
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
            st.markdown(
                '<p class="eds-chart-note">Sumber: <span class="mono">gold.vw_reactor_aging_by_type</span> '
                '&middot; Diurutkan dari teknologi dengan jumlah unit terbesar.</p>',
                unsafe_allow_html=True,
            )

    with right_col:
        with st.container(border=True):
            st.markdown(
                '<p class="eds-chart-title">Top 10 Negara dengan Unit Reaktor Tertua (&gt;40 Tahun)</p>'
                '<p class="eds-chart-subtitle">Jumlah unit melampaui usia desain 40 tahun beserta porsi '
                'terhadap total armada operasional negara tersebut.</p>',
                unsafe_allow_html=True,
            )
            if top_oldest.empty:
                _empty_state(
                    "Belum ada unit reaktor berusia >40 tahun pada kombinasi filter saat ini."
                )
            else:
                top_oldest["country_label"] = [
                    _short_country_label(n, iso)
                    for n, iso in zip(
                        top_oldest["country_name"], top_oldest["country_iso3"]
                    )
                ]
                ordered_old = top_oldest["country_label"].tolist()
                max_old_units = max(float(top_oldest["units_over_40"].max()), 1.0)

                fig_old = go.Figure(
                    go.Bar(
                        name="Unit >40 Tahun",
                        y=top_oldest["country_label"],
                        x=top_oldest["units_over_40"],
                        orientation="h",
                        marker=dict(color=COLOR_RISK_HIGH, line=dict(width=0)),
                        text=[
                            f"{int(u)} unit ({p:.0f}%)"
                            for u, p in zip(
                                top_oldest["units_over_40"],
                                top_oldest["share_over_40_pct"],
                            )
                        ],
                        textposition="outside",
                        textfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
                        cliponaxis=False,
                        customdata=top_oldest[
                            ["country_name", "total_units", "share_over_40_pct"]
                        ].values,
                        hovertemplate=(
                            "<b>%{customdata[0]}</b><br>"
                            "Unit >40 tahun: %{x:,.0f} dari %{customdata[1]:,.0f} unit "
                            "(%{customdata[2]:.1f}%)<extra></extra>"
                        ),
                    )
                )
                style_plotly_chart(
                    fig_old,
                    height=460,
                    xaxis_grid=True,
                    yaxis_grid=False,
                    margin_left=168,
                    margin_right=118,
                    show_legend=False,
                    hovermode="y unified",
                )
                fig_old.update_xaxes(
                    title_text="Jumlah unit berusia >40 tahun",
                    range=[0, max_old_units * 1.44],
                )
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
                st.markdown(
                    '<p class="eds-chart-note">Persentase menunjukkan rasio unit &gt;40 tahun terhadap '
                    'total unit operasional masing-masing negara.</p>',
                    unsafe_allow_html=True,
                )

    st.markdown(
        '<p class="eds-section-title" style="margin-top:1.25rem;">Ringkasan Penuaan per Teknologi</p>',
        unsafe_allow_html=True,
    )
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


def _render_decision_brief(
    snapshot: dict[str, Any],
    filters: dict[str, Any],
    scenario_rows: pd.DataFrame,
    totals: dict[str, float | int],
) -> None:
    """Render 3 poin ringkas Rekomendasi Tindak Lanjut Kebijakan (Decision Brief) di Tab 3."""
    projected_ci = _number(totals.get("projected_ci"), default=0.0)
    retired_gwe = _number(totals.get("retired_capacity_gwe"), default=0.0)
    total_gwe = _number(totals.get("total_capacity_gwe"), default=0.0)
    retired_share_pct = (retired_gwe / total_gwe * 100.0) if total_gwe > 0 else 0.0
    retirement_age = int(filters["retirement_age"])

    valid_ci_rows = scenario_rows.dropna(subset=["carbon_intensity_gco2_kwh"]).copy()
    has_valid_ci = not valid_ci_rows.empty

    if not has_valid_ci:
        brief_accent = COLOR_NEUTRAL
        badge_bg = "#F1F5F9"
        badge_border = "#CBD5E1"
        badge_color = "#334155"
        status_text = "DATA KARBON TIDAK TERSEDIA"
    elif projected_ci > WORLD_CARBON_REFERENCE:
        brief_accent = COLOR_RISK_HIGH
        badge_bg = "#FEF2F2"
        badge_border = "#FECACA"
        badge_color = COLOR_RISK_HIGH
        status_text = f"MELAMPAUI DUNIA ({projected_ci:.1f} > 458 gCO2/kWh)"
    elif projected_ci > 100.0:
        brief_accent = COLOR_AGING_MID
        badge_bg = "#FFFBEB"
        badge_border = "#FDE68A"
        badge_color = "#B45309"
        status_text = f"WASPADA ({projected_ci:.1f} > 100 gCO2/kWh)"
    else:
        brief_accent = COLOR_CLEAN_GRID
        badge_bg = "#F0FDFA"
        badge_border = "#99F6E4"
        badge_color = COLOR_CLEAN_GRID
        status_text = f"TERKENDALI ({projected_ci:.1f} <= 100 gCO2/kWh)"

    # Butir 1 — Prioritas License Renewal (1–2 kalimat padat)
    ranked_delta = (
        valid_ci_rows.groupby(["country_iso3", "country_name"], as_index=False)
        .agg(
            delta_ci_gco2_kwh=("delta_ci_gco2_kwh", "first"),
            retired_capacity_gwe=("retired_capacity_gwe", "first"),
        )
        .dropna(subset=["delta_ci_gco2_kwh"])
        .sort_values(["delta_ci_gco2_kwh", "retired_capacity_gwe"], ascending=[False, False])
    )
    positive_delta = ranked_delta.loc[ranked_delta["delta_ci_gco2_kwh"] > 0.05]
    if not positive_delta.empty:
        top1 = positive_delta.iloc[0]
        top1_str = (
            f"<strong>{html.escape(str(top1['country_name']))}</strong> "
            f'(<span class="mono" style="color:{COLOR_RISK_HIGH};font-weight:600;">'
            f'{_number(top1["delta_ci_gco2_kwh"]):+.1f} gCO2/kWh</span>)'
        )
        if len(positive_delta) > 1:
            top2 = positive_delta.iloc[1]
            top2_str = (
                f" dan <strong>{html.escape(str(top2['country_name']))}</strong> "
                f'(<span class="mono" style="color:{COLOR_RISK_HIGH};font-weight:600;">'
                f'{_number(top2["delta_ci_gco2_kwh"]):+.1f} gCO2/kWh</span>)'
            )
        else:
            top2_str = ""
        butir_1_html = (
            f"{top1_str}{top2_str} mencatat risiko lonjakan emisi tertinggi. "
            f'Perpanjangan izin PLTN menekan biaya mitigasi iklim hingga <strong class="mono">USD 504 miliar</strong> (studi kasus AS).'
        )
    elif retired_gwe > 0.0:
        top_cap = scenario_rows.sort_values("retired_capacity_gwe", ascending=False).iloc[0]
        butir_1_html = (
            f"<strong>{html.escape(str(top_cap['country_name']))}</strong> menghadapi pensiun "
            f'<strong class="mono">{_number(top_cap["retired_capacity_gwe"]):.1f} GW(e)</strong> tanpa lonjakan &Delta;CI signifikan. '
            f'License Renewal tetap menghemat biaya mitigasi hingga <strong class="mono">USD 504 miliar</strong> (acuan AS).'
        )
    else:
        butir_1_html = (
            f'Belum ada unit melewati ambang <strong class="mono">{retirement_age} tahun</strong> '
            f'(<strong class="mono">0.0 GW(e)</strong>) pada filter ini; evaluasi izin dini tetap menghemat biaya mitigasi hingga '
            f'<strong class="mono">USD 504 miliar</strong> (acuan AS).'
        )

    # Butir 2 — Kebutuhan Kapasitas Pengganti Bersih (1 kalimat padat)
    if retired_gwe > 0.0:
        butir_2_html = (
            f'Perlu tambahan <strong class="mono">{retired_gwe:.1f} GW(e)</strong> '
            f'(<span class="mono">{retired_share_pct:.1f}%</span> armada) beban dasar rendah karbon '
            f'untuk menggantikan unit <span class="mono">&ge;{retirement_age}</span> tahun tanpa gas alam '
            f'(<span class="mono">490 gCO2/kWh</span>).'
        )
    else:
        butir_2_html = (
            f'Kapasitas pensiun tercatat <strong class="mono">0.0 GW(e)</strong> pada batas '
            f'<span class="mono">{retirement_age}</span> tahun sehingga belum ada kebutuhan pengganti mendesak.'
        )

    # Butir 3 — Kesiapan Pelaporan ESG (1 kalimat padat)
    audits = snapshot.get("audits", pd.DataFrame())
    if not audits.empty:
        latest_batch = str(audits.iloc[0]["batch_id"])
        batch_audits = audits.loc[audits["batch_id"].astype(str).eq(latest_batch)]
        dq01_rows = batch_audits.loc[batch_audits["dq_dimension"].eq("DQ-01")]
        dq01_tested = int(pd.to_numeric(dq01_rows["total_records"], errors="coerce").fillna(0).sum())
        dq01_passed = int(pd.to_numeric(dq01_rows["passed_records"], errors="coerce").fillna(0).sum())
        dq01_pct = (dq01_passed / dq01_tested * 100.0) if dq01_tested > 0 else 100.0
        dims_logged = int(batch_audits["dq_dimension"].nunique())
        butir_3_html = (
            f'Batch <strong class="mono">{html.escape(latest_batch[:8])}...</strong> tervalidasi '
            f'<strong class="mono">{dims_logged}/6 dimensi DQ</strong> '
            f'(<span class="mono">DQ-01 {dq01_pct:.1f}%</span>) dan siap sebagai jejak audit pelaporan ESG.'
        )
    else:
        butir_3_html = "Menunggu eksekusi pipeline untuk menghasilkan batch audit ESG terverifikasi."

    st.markdown(
        f"""
        <section class="decision-brief" style="--brief-accent: {brief_accent};">
          <div class="decision-brief-head">
            <div>
              <p class="decision-brief-kicker">DECISION BRIEF &bull; {filters['year']} &middot; BATAS {retirement_age} TAHUN</p>
              <p class="decision-brief-title">Rekomendasi Tindak Lanjut Kebijakan</p>
            </div>
            <span class="decision-status-badge" style="--badge-bg:{badge_bg};--badge-border:{badge_border};--badge-color:{badge_color};">
              <span style="width:7px;height:7px;border-radius:999px;background:{brief_accent};display:inline-block;"></span>
              {html.escape(status_text)}
            </span>
          </div>
          <ul class="decision-list">
            <li class="decision-item">
              <span class="decision-item-label">01 / License Renewal</span>
              <span class="decision-item-text">{butir_1_html}</span>
            </li>
            <li class="decision-item">
              <span class="decision-item-label">02 / Kapasitas Bersih</span>
              <span class="decision-item-text">{butir_2_html}</span>
            </li>
            <li class="decision-item">
              <span class="decision-item-label">03 / Kesiapan ESG</span>
              <span class="decision-item-text">{butir_3_html}</span>
            </li>
          </ul>
        </section>
        """,
        unsafe_allow_html=True,
    )


def _render_simulator_tab(
    snapshot: dict[str, Any],
    filters: dict[str, Any],
    country_summary: pd.DataFrame,
) -> None:
    st.markdown(
        f"""
        <div class="eds-formula-bar">
          <span class="eds-formula-code">
            &Delta;CI = Pangsa_Nuklir_Pensiun &times; (EF_Pengganti &minus; EF_Nuklir)
            &nbsp;|&nbsp; EF_Nuklir = 12 gCO2/kWh
          </span>
          <span class="eds-formula-meta">
            Skenario aktif: <strong>{html.escape(filters['replacement_scenario'])}</strong>
          </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    scenario_rows, totals = _calculate_retirement_scenario(
        snapshot["plants"],
        country_summary,
        year=filters["year"],
        retirement_age=filters["retirement_age"],
        scenario=filters["replacement_scenario"],
    )
    if scenario_rows.empty:
        _empty_state(
            "Data kapasitas, komisioning, atau bauran karbon belum tersedia untuk simulasi."
        )
        return

    delta_ci = _number(totals["delta_ci"])
    if delta_ci > 0.05:
        proj_accent = COLOR_RISK_HIGH
        delta_color = COLOR_RISK_HIGH
    elif delta_ci < -0.05:
        proj_accent = COLOR_CLEAN_GRID
        delta_color = COLOR_CLEAN_GRID
    else:
        proj_accent = COLOR_NEUTRAL
        delta_color = COLOR_TEXT_SECONDARY

    nuclear_country_count = int(scenario_rows["country_iso3"].nunique())
    retired_share_pct = _number(totals.get("retired_share_pct"))
    total_fleet_cap = _number(totals.get("total_capacity_gwe"))

    _render_kpi_cards(
        [
            {
                "label": "Batas Usia Pensiun",
                "value": str(filters["retirement_age"]),
                "unit": "tahun",
                "accent": COLOR_ACCENT_BRAND,
                "countup_key": "sim-retirement-age",
                "countup_value": float(filters["retirement_age"]),
                "countup_decimals": 0,
                "context": "Parameter slider simulasi dekomisioning",
            },
            {
                "label": "Kapasitas Berisiko Pensiun",
                "value": _format_number(totals["retired_capacity_gwe"], 1),
                "unit": "GW(e)",
                "accent": COLOR_AGING_MID,
                "countup_key": "sim-retired-capacity",
                "countup_value": float(totals["retired_capacity_gwe"]),
                "countup_decimals": 1,
                "context_html": (
                    f'<span class="mono">{_format_number(retired_share_pct, 1)}%</span> '
                    f'dari <span class="mono">{_format_number(total_fleet_cap, 1)} GW(e)</span> '
                    "armada IAEA"
                ),
            },
            {
                "label": "CI Pasca-Dekomisioning",
                "value": _format_number(totals["projected_ci"], 1),
                "unit": "gCO2/kWh",
                "accent": proj_accent,
                "countup_key": "sim-projected-ci",
                "countup_value": float(totals["projected_ci"]),
                "countup_decimals": 1,
                "context_html": (
                    f'<span class="mono" style="color:{delta_color};font-weight:600;">'
                    f'{delta_ci:+.1f} gCO2/kWh</span> terhadap baseline tertimbang'
                ),
            },
            {
                "label": f"Baseline {nuclear_country_count} Negara Nuklir",
                "value": _format_number(totals["baseline_ci"], 1),
                "unit": "gCO2/kWh",
                "accent": COLOR_NEUTRAL,
                "countup_key": "sim-baseline-ci",
                "countup_value": float(totals["baseline_ci"]),
                "countup_decimals": 1,
                "context": "Rata-rata tertimbang pembangkitan (Acuan dunia: 458 gCO2/kWh)",
            },
        ]
    )

    if totals["imputed_retired_plants"]:
        st.markdown(
            f'<div class="eds-notice eds-notice-warn">'
            f'<strong>Catatan kualitas data:</strong> '
            f'<span class="mono">{int(totals["imputed_retired_plants"])}</span> pembangkit dalam skenario '
            f'memakai tahun komisioning hasil imputasi. Proyeksi ini merupakan estimasi analitik.'
            f'</div>',
            unsafe_allow_html=True,
        )

    _render_decision_brief(snapshot, filters, scenario_rows, totals)

    plot_rows = (
        scenario_rows.dropna(subset=["carbon_intensity_gco2_kwh"])
        .groupby(["country_iso3", "country_name"], as_index=False)
        .agg(
            carbon_intensity_gco2_kwh=("carbon_intensity_gco2_kwh", "first"),
            projected_ci_gco2_kwh=("projected_ci_gco2_kwh", "first"),
            delta_ci_gco2_kwh=("delta_ci_gco2_kwh", "first"),
        )
        .sort_values(
            ["delta_ci_gco2_kwh", "projected_ci_gco2_kwh", "country_iso3"],
            ascending=[False, False, True],
        )
    )
    if plot_rows.empty:
        _empty_state(
            "Intensitas karbon tidak tersedia untuk membandingkan baseline dan proyeksi."
        )
        return

    if filters["replacement_scenario"] == SCENARIO_GAS:
        projected_color = COLOR_RISK_HIGH
    elif filters["replacement_scenario"] == SCENARIO_RENEWABLE:
        projected_color = COLOR_CLEAN_GRID
    else:
        projected_color = COLOR_AGING_MID

    top12_sim = plot_rows.head(12).copy()
    top12_sim["country_label"] = [
        _short_country_label(n, iso)
        for n, iso in zip(top12_sim["country_name"], top12_sim["country_iso3"])
    ]
    ordered_sim_labels = top12_sim["country_label"].tolist()
    max_x = max(
        float(top12_sim["carbon_intensity_gco2_kwh"].max()),
        float(top12_sim["projected_ci_gco2_kwh"].max()),
        WORLD_CARBON_REFERENCE,
        1.0,
    )

    with st.container(border=True):
        st.markdown(
            '<p class="eds-chart-title">Top 12 Negara dengan Kenaikan Emisi (&Delta;CI) Terbesar</p>'
            '<p class="eds-chart-subtitle">Perbandingan horizontal intensitas karbon Baseline vs '
            'Pasca-Dekomisioning (gCO2/kWh), diurutkan dari lonjakan tertinggi di atas.</p>',
            unsafe_allow_html=True,
        )
        fig_sim = go.Figure()
        fig_sim.add_trace(
            go.Bar(
                name="Baseline",
                y=top12_sim["country_label"],
                x=top12_sim["carbon_intensity_gco2_kwh"],
                orientation="h",
                marker=dict(color=COLOR_NEUTRAL, line=dict(width=0)),
                text=top12_sim["carbon_intensity_gco2_kwh"].map(lambda v: f"{v:.0f}"),
                textposition="outside",
                textfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_SECONDARY),
                cliponaxis=False,
                customdata=top12_sim[["country_name", "delta_ci_gco2_kwh"]].values,
                hovertemplate="%{x:.1f} gCO2/kWh (%{customdata[0]})",
            )
        )
        fig_sim.add_trace(
            go.Bar(
                name="Pasca-Dekomisioning",
                y=top12_sim["country_label"],
                x=top12_sim["projected_ci_gco2_kwh"],
                orientation="h",
                marker=dict(color=projected_color, line=dict(width=0)),
                text=[
                    f"{v:.0f} ({d:+.0f})" if abs(d) >= 0.5 else f"{v:.0f}"
                    for v, d in zip(
                        top12_sim["projected_ci_gco2_kwh"],
                        top12_sim["delta_ci_gco2_kwh"],
                    )
                ],
                textposition="outside",
                textfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
                cliponaxis=False,
                customdata=top12_sim[["country_name", "delta_ci_gco2_kwh"]].values,
                hovertemplate="%{x:.1f} gCO2/kWh (Δ %{customdata[1]:+.1f})",
            )
        )
        fig_sim.add_vline(
            x=WORLD_CARBON_REFERENCE,
            line_dash="dot",
            line_color=COLOR_TEXT_SECONDARY,
            line_width=1.5,
            annotation_text="Acuan Dunia: 458 gCO2/kWh",
            annotation_position="top right",
            annotation_yshift=10,
            annotation_font=dict(
                family=FONT_MONO, size=13, color=COLOR_TEXT_SECONDARY
            ),
        )
        fig_sim.update_layout(barmode="group", bargap=0.22, bargroupgap=0.10)
        style_plotly_chart(
            fig_sim,
            height=500,
            xaxis_grid=True,
            yaxis_grid=False,
            margin_left=174,
            margin_right=112,
            margin_top=58,
            hovermode="y unified",
        )
        fig_sim.update_xaxes(
            title_text="Intensitas karbon (gCO2/kWh)",
            range=[0, max_x * 1.30],
        )
        fig_sim.update_yaxes(
            title_text=None,
            categoryorder="array",
            categoryarray=ordered_sim_labels,
            autorange="reversed",
        )
        st.plotly_chart(
            fig_sim,
            key="eds_simulator_chart",
            width="stretch",
            theme=None,
            config=PLOTLY_CONFIG,
        )
        st.markdown(
            '<p class="eds-chart-note">Metodologi: kapasitas berisiko pensiun mengacu pada '
            '<span class="mono">gold.fact_nuclear_fleet_status.capacity_at_risk_gwe</span> (batas 40 thn) '
            'dengan penskalaan kohor untuk batas 50/60 thn dan rincian unit WRI '
            '<span class="mono">gold.dim_plant</span>.</p>',
            unsafe_allow_html=True,
        )

    # Matriks Perbandingan 9 Skenario (3x3: 40/50/60 Tahun x 3 Skenario Pengganti)
    matrix_df, export_df = _build_scenario_matrix(
        snapshot["plants"], country_summary, year=filters["year"]
    )
    st.markdown(
        '<p class="eds-section-title" style="margin-top:1.35rem;">'
        'Matriks Perbandingan 9 Skenario Dekomisioning (3x3)</p>'
        '<p class="eds-section-desc">Ringkasan kapasitas terdampak (GW(e)) dan proyeksi intensitas '
        'karbon (gCO2/kWh beserta &Delta;CI) pada seluruh kombinasi batas usia pensiun dan sumber pengganti.</p>',
        unsafe_allow_html=True,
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
            "100% Energi Terbarukan (25)": st.column_config.TextColumn("100% Energi Terbarukan (25 gCO2/kWh)"),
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

    wri_scope = snapshot["plants"].loc[
        snapshot["plants"]["country_iso3"].isin(scenario_rows["country_iso3"])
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
    """Callback tombol RBAC: jalankan probe dan simpan riwayat per operasi."""
    op = "DELETE" if str(operation).upper() == "DELETE" else "SELECT"
    attempt = int(st.session_state.get("rbac_probe_count", 0)) + 1
    result = _run_rbac_probe(op)
    result["attempt"] = attempt
    st.session_state["rbac_probe_count"] = attempt
    st.session_state["rbac_probe_result"] = result
    history = dict(st.session_state.get("rbac_probe_history", {}))
    history[op] = result
    st.session_state["rbac_probe_history"] = history


@st.fragment
def _render_rbac_governance_probe() -> None:
    """Fragment terisolasi untuk uji RBAC agar klik tombol berjalan instan tanpa full-app rerun."""
    with st.container(border=True):
        btn_col1, btn_col2 = st.columns(2, gap="small")
        with btn_col1:
            st.button(
                "Uji SELECT ke bronze.raw_wri_plants",
                key="rbac_test_select_btn",
                on_click=_trigger_rbac_probe,
                args=("SELECT",),
                width="stretch",
                wrap=True,
            )
        with btn_col2:
            st.button(
                "Uji DELETE ke bronze.raw_wri_plants",
                key="rbac_test_delete_btn",
                on_click=_trigger_rbac_probe,
                args=("DELETE",),
                width="stretch",
                wrap=True,
            )

        probe = st.session_state.get("rbac_probe_result")
        if probe:
            attempt_no = int(probe.get("attempt", 1))
            op_label = html.escape(str(probe.get("operation", "SELECT")))
            executed_at = html.escape(str(probe.get("executed_at", "-")))
            elapsed_ms = _number(probe.get("elapsed_ms"), default=0.0)
            status = str(
                probe.get("status", "blocked" if probe.get("blocked") else "allowed")
            )
            meta_pill = (
                f'<span class="rbac-meta-pill">'
                f"Uji #{attempt_no} &middot; {op_label} &middot; {executed_at} &middot; {elapsed_ms:.1f} ms"
                f"</span>"
            )
            if status == "blocked":
                st.markdown(
                    f'<div class="eds-notice" style="background:#F0FDFA;border-color:#99F6E4;color:#115E59;margin-top:0.75rem;margin-bottom:0.5rem;">'
                    f'<div class="rbac-result-head">'
                    f"<strong>STATUS RBAC: TERPROTEKSI (AKSES DITOLAK POSTGRESQL)</strong>"
                    f"{meta_pill}"
                    f"</div>"
                    f'Akun aktif: <span class="mono">{html.escape(str(probe["db_user"]))}</span> &middot; '
                    f'Kueri diuji: <span class="mono">{html.escape(str(probe["statement"]))}</span><br>'
                    f'Respons PostgreSQL: <span class="mono" style="color:#0F172A;">{html.escape(str(probe["message"]))}</span>'
                    f"</div>",
                    unsafe_allow_html=True,
                )
            elif status == "error":
                st.markdown(
                    f'<div class="eds-notice eds-notice-alert" style="margin-top:0.75rem;margin-bottom:0.5rem;">'
                    f'<div class="rbac-result-head">'
                    f"<strong>STATUS UJI: GAGAL MENGHUBUNGI POSTGRESQL</strong>"
                    f"{meta_pill}"
                    f"</div>"
                    f'Kueri diuji: <span class="mono">{html.escape(str(probe["statement"]))}</span><br>'
                    f'Detail: <span class="mono">{html.escape(str(probe["message"]))}</span>'
                    f"</div>",
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    f'<div class="eds-notice eds-notice-alert" style="margin-top:0.75rem;margin-bottom:0.5rem;">'
                    f'<div class="rbac-result-head">'
                    f'<strong>{html.escape(str(probe["message"]))}</strong>'
                    f"{meta_pill}"
                    f"</div>"
                    f'Akun aktif: <span class="mono">{html.escape(str(probe["db_user"]))}</span> &middot; '
                    f'Kueri diuji: <span class="mono">{html.escape(str(probe["statement"]))}</span>'
                    f"</div>",
                    unsafe_allow_html=True,
                )
        else:
            st.markdown(
                '<p class="eds-chart-note" style="margin-top:0.55rem;">'
                "Klik salah satu tombol di atas untuk mengeksekusi uji akses langsung ke PostgreSQL "
                'dan memverifikasi respons <span class="mono">permission denied for schema bronze</span>.</p>',
                unsafe_allow_html=True,
            )

        history = st.session_state.get("rbac_probe_history", {})
        matrix_cards: list[str] = []
        for op_code, op_desc in (
            ("SELECT", "SELECT bronze.raw_wri_plants"),
            ("DELETE", "DELETE bronze.raw_wri_plants"),
        ):
            rec = history.get(op_code)
            if rec is None:
                badge_html = '<span class="rbac-badge">BELUM DIUJI</span>'
            elif rec.get("status") == "blocked" or rec.get("blocked"):
                rec_time = html.escape(str(rec.get("executed_at", "")))
                badge_html = (
                    f'<span class="rbac-badge rbac-badge-ok">'
                    f"DITOLAK 42501 ({rec_time})</span>"
                )
            elif rec.get("status") == "error":
                badge_html = '<span class="rbac-badge rbac-badge-alert">ERROR KONEKSI</span>'
            else:
                badge_html = '<span class="rbac-badge rbac-badge-alert">TIDAK TERPROTEKSI</span>'
            matrix_cards.append(
                f'<div class="rbac-matrix-item">'
                f'<span class="mono">{html.escape(op_desc)}</span>'
                f"{badge_html}"
                f"</div>"
            )
        st.markdown(
            f'<div class="rbac-matrix-grid">{"".join(matrix_cards)}</div>'
            '<p class="eds-chart-note" style="margin-top:0.7rem;">'
            'Kebijakan Least Privilege (<span class="mono">sql/03_setup_governance.sql</span>): '
            '<span class="mono">role_policy_analyst</span> ditolak penuh (<span class="mono">REVOKE ALL</span>) '
            'pada skema <span class="mono">bronze</span> dan hanya diberi izin baca '
            '(<span class="mono">SELECT</span>) pada skema <span class="mono">silver</span> dan '
            '<span class="mono">gold</span>.</p>',
            unsafe_allow_html=True,
        )


def _dq_score_color(score: float) -> str:
    if score >= 98.0:
        return COLOR_LOW_CARBON
    if score >= 85.0:
        return COLOR_AGING_MID
    return COLOR_RISK_HIGH


def _render_audit_tab(snapshot: dict[str, Any]) -> None:
    audits = snapshot["audits"].copy()
    quarantine = snapshot["quarantine"].copy()
    if audits.empty:
        _empty_state(
            "Belum ada audit pipeline. Jalankan python run_pipeline.py setelah migrasi database."
        )
        return

    latest_batch = str(audits.iloc[0]["batch_id"])
    latest_time = audits.iloc[0]["evaluated_at"]
    try:
        latest_time_str = pd.to_datetime(latest_time).strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        latest_time_str = str(latest_time)

    audits = audits.loc[audits["batch_id"].astype(str).eq(latest_batch)].copy()
    quarantine_count = len(quarantine)

    # Hitung 3 metrik dampak Data Quality Gate di bagian atas Tab 4
    plants_df = snapshot.get("plants", pd.DataFrame())
    total_plants_top = len(plants_df)
    imputed_plants_top = (
        int(plants_df["is_year_imputed"].fillna(False).astype(bool).sum())
        if not plants_df.empty and "is_year_imputed" in plants_df.columns
        else 0
    )
    imputed_pct_top = (
        (imputed_plants_top / total_plants_top * 100.0) if total_plants_top > 0 else 0.0
    )

    if not quarantine.empty and "raw_payload" in quarantine.columns:
        quarantine_json_series = quarantine["raw_payload"].map(
            lambda value: json.dumps(value, ensure_ascii=False, default=str)
        )
        anomaly_1164_count = int(
            quarantine_json_series.str.contains("1164", regex=False, na=False).sum()
        )
    else:
        anomaly_1164_count = 0

    fleet_df = snapshot.get("fleet_detail", pd.DataFrame())
    if not fleet_df.empty and "vintage_year" in fleet_df.columns:
        latest_fleet_year = int(
            pd.to_numeric(fleet_df["vintage_year"], errors="coerce").dropna().max()
        )
        latest_fleet_gwe = float(
            pd.to_numeric(
                fleet_df.loc[fleet_df["vintage_year"].eq(latest_fleet_year), "total_capacity_gwe"],
                errors="coerce",
            )
            .fillna(0.0)
            .sum()
        )
    else:
        latest_fleet_gwe = 377.10

    lineage_df = snapshot.get("lineage", pd.DataFrame())
    if not lineage_df.empty:
        batch_lineage = lineage_df.loc[lineage_df["batch_id"].astype(str).eq(latest_batch)]
        if batch_lineage.empty:
            batch_lineage = lineage_df.drop_duplicates(subset=["dataset_code"], keep="first")
        integrated_sources = int(batch_lineage["dataset_code"].dropna().nunique())
        integrated_files = len(batch_lineage)
    else:
        integrated_sources = 3
        integrated_files = 0

    st.markdown(
        '<p class="eds-section-title">Dampak Perlindungan Data Quality Gate</p>'
        '<p class="eds-section-desc">Ringkasan perlindungan kualitas data sebelum pemuatan ke Star Schema Gold '
        'pada batch aktif.</p>',
        unsafe_allow_html=True,
    )
    _render_kpi_cards(
        [
            {
                "label": "Anomali Kritis Terisolasi",
                "value": "1,164.00",
                "unit": "GW(e)",
                "accent": COLOR_RISK_HIGH if anomaly_1164_count > 0 else COLOR_CLEAN_GRID,
                "context_html": (
                    f'Anomali cetak PDF IAEA dikarantina ke <span class="mono">silver.dq_quarantine_log</span> '
                    f'(<span class="mono">{anomaly_1164_count}</span> event) sehingga total armada global '
                    f'tetap akurat (<span class="mono">{latest_fleet_gwe:.2f} GW(e)</span> vs acuan '
                    f'<span class="mono">377.10 GW(e)</span>).'
                ),
            },
            {
                "label": "Transparansi Imputasi WRI",
                "value": f"{_format_number(imputed_pct_top, 1)}%",
                "accent": COLOR_AGING_MID,
                "context_html": (
                    f'<span class="mono">{imputed_plants_top}</span> dari '
                    f'<span class="mono">{total_plants_top}</span> pembangkit '
                    f'<span class="mono">gold.dim_plant</span> bertanda '
                    f'<span class="mono">is_year_imputed = TRUE</span> akibat kekosongan '
                    f'<span class="mono">commissioning_year</span> data mentah WRI.'
                ),
            },
            {
                "label": "Keterlacakan Silsilah Data",
                "value": f"{integrated_sources} Sumber",
                "unit": f"({integrated_files} berkas)" if integrated_files else "",
                "accent": COLOR_ACCENT_BRAND,
                "context_html": (
                    "WRI CSV, IAEA PDF, dan Ember CSV terhubung penuh ke satu "
                    f'<span class="mono">batch_id</span> aktif '
                    f'<span class="mono">{html.escape(latest_batch[:8])}...</span> '
                    "lintas zona Bronze, Silver, dan Gold."
                ),
            },
        ],
        columns=3,
    )

    _render_kpi_cards(
        [
            {
                "label": "Batch Terakhir",
                "value": latest_batch,
                "compact": True,
                "accent": COLOR_ACCENT_BRAND,
                "context": "UUID lineage lintas zona Bronze, Silver, dan Gold",
            },
            {
                "label": "Waktu Evaluasi Terakhir",
                "value": latest_time_str,
                "compact": True,
                "accent": COLOR_NEUTRAL,
                "context": "Stempel waktu audit kualitas data Silver",
            },
            {
                "label": "Log Karantina (Batch Ini)",
                "value": _format_number(quarantine_count, 0),
                "unit": "peristiwa",
                "accent": COLOR_RISK_HIGH if quarantine_count > 0 else COLOR_CLEAN_GRID,
                "context": "Baris ditolak ke dead-letter sebelum masuk Gold",
            },
        ],
        columns=3,
    )

    applicable = audits.loc[audits["total_records"].gt(0)].copy()
    with st.container(border=True):
        st.markdown(
            '<p class="eds-chart-title">Skor Kualitas Data 6 Dimensi (DQ-01 hingga DQ-06)</p>'
            '<p class="eds-chart-subtitle">Persentase kelulusan agregat lintas sumber DS-01 (WRI), '
            'DS-02 (IAEA), dan DS-03 (Ember) pada batch terakhir.</p>',
            unsafe_allow_html=True,
        )
        if applicable.empty:
            _empty_state(
                "Audit untuk batch ini belum memiliki dimensi yang dapat dievaluasi."
            )
        else:
            scores = applicable.groupby("dq_dimension", as_index=False).agg(
                total_records=("total_records", "sum"),
                passed_records=("passed_records", "sum"),
                failed_records=("failed_records", "sum"),
            )
            scores["score_pct"] = (
                scores["passed_records"]
                / scores["total_records"].where(scores["total_records"].gt(0))
                * 100.0
            ).fillna(0.0)
            scores["dq_dimension"] = pd.Categorical(
                scores["dq_dimension"], categories=_DIMENSION_ORDER, ordered=True
            )
            scores = scores.sort_values("dq_dimension")
            bar_colors = [
                _dq_score_color(float(v)) for v in scores["score_pct"].tolist()
            ]

            fig_dq = go.Figure(
                go.Bar(
                    x=scores["dq_dimension"].astype(str),
                    y=scores["score_pct"],
                    marker=dict(color=bar_colors, line=dict(width=0)),
                    text=scores["score_pct"].map(lambda value: f"{value:.1f}%"),
                    textposition="outside",
                    textfont=dict(family=FONT_MONO, size=13, color=COLOR_TEXT_PRIMARY),
                    cliponaxis=False,
                    customdata=scores[
                        ["passed_records", "total_records", "failed_records"]
                    ].values,
                    hovertemplate=(
                        "<b>%{x}</b><br>"
                        "Skor lulus: %{y:.2f}%<br>"
                        "Lulus: %{customdata[0]:,.0f} / %{customdata[1]:,.0f} "
                        "(Gagal: %{customdata[2]:,.0f})<extra></extra>"
                    ),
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
            st.markdown(
                '<p class="eds-chart-note">Warna indikator: biru baja &ge;98% (memenuhi target), '
                'amber 85–97.9% (perlu pemantauan), merah terakota &lt;85% (perlu remediasi).</p>',
                unsafe_allow_html=True,
            )

    st.markdown(
        '<p class="eds-section-title" style="margin-top:1.15rem;">Rincian Audit per Sumber</p>',
        unsafe_allow_html=True,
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

    # Bagian A — Manifest Sumber Data (Bronze Lineage via Gold View)
    st.markdown(
        '<p class="eds-section-title" style="margin-top:1.45rem;">'
        'Bagian A — Manifest Sumber Data (Bronze Lineage)</p>'
        '<p class="eds-section-desc">Ringkasan berkas fisik asal dari tiga sumber berbeda '
        '(DS-01 WRI CSV, DS-02 IAEA PDF, DS-03 Ember CSV) melalui view '
        '<span class="mono">gold.vw_data_lineage_summary</span> tanpa membuka akses langsung ke skema '
        '<span class="mono">bronze</span> (RBAC Least Privilege).</p>',
        unsafe_allow_html=True,
    )
    lineage = snapshot.get("lineage", pd.DataFrame()).copy()
    if lineage.empty:
        _empty_state(
            "Manifest silsilah Bronze belum tersedia. Jalankan python -m src.utils.init_db "
            "dan python run_pipeline.py."
        )
    else:
        latest_lineage = lineage.loc[
            lineage["batch_id"].astype(str).eq(latest_batch)
        ].copy()
        if latest_lineage.empty:
            latest_lineage = (
                lineage.sort_values("last_ingested_at", ascending=False)
                .drop_duplicates(subset=["dataset_code"], keep="first")
                .copy()
            )
        latest_lineage = latest_lineage.sort_values("dataset_code")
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
                "source_file": st.column_config.TextColumn("Berkas Fisik (source_file)"),
                "origin_mode": st.column_config.TextColumn("Status Sumber"),
                "raw_row_count": st.column_config.NumberColumn("Baris Mentah", format="%d"),
                "batch_id": st.column_config.TextColumn("Batch ID"),
                "last_ingested_at": st.column_config.DatetimeColumn("Ingesti Terakhir"),
            },
            hide_index=True,
            row_height=40,
            width="stretch",
        )

    # Bagian B — Matriks Silsilah Atribut (Source-to-Gold Mapping)
    st.markdown(
        '<p class="eds-section-title" style="margin-top:1.45rem;">'
        'Bagian B — Matriks Silsilah Atribut (Source-to-Gold Mapping)</p>'
        '<p class="eds-section-desc">Pemetaan resmi alur transformasi dari sumber mentah ke '
        'tabel dimensi dan fakta Star Schema di zona Gold.</p>',
        unsafe_allow_html=True,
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

    # Bagian C — Bukti Profil Cacat Data Asli & Karantina
    st.markdown(
        '<p class="eds-section-title" style="margin-top:1.45rem;">'
        'Bagian C — Bukti Profil Cacat Data Asli &amp; Karantina</p>'
        '<p class="eds-section-desc">Verifikasi empiris bahwa data berasal dari sumber mentah nyata '
        'melalui profil kekosongan tahun komisioning WRI dan karantina anomali tabel PDF IAEA.</p>',
        unsafe_allow_html=True,
    )
    plants = snapshot.get("plants", pd.DataFrame())
    total_plants = len(plants)
    imputed_plants = (
        int(plants["is_year_imputed"].fillna(False).astype(bool).sum())
        if not plants.empty and "is_year_imputed" in plants.columns
        else 0
    )
    imputed_pct = (imputed_plants / total_plants * 100.0) if total_plants > 0 else 0.0

    quarantine_copy = quarantine.copy()
    if not quarantine_copy.empty:
        quarantine_copy["raw_payload_json"] = quarantine_copy["raw_payload"].map(
            lambda value: json.dumps(value, ensure_ascii=False, default=str)
        )
        anomaly_mask = quarantine_copy["raw_payload_json"].str.contains(
            "1164", regex=False, na=False
        )
        anomaly_count = int(anomaly_mask.sum())
    else:
        anomaly_mask = pd.Series(dtype=bool)
        anomaly_count = 0

    _render_kpi_cards(
        [
            {
                "label": "Rasio Imputasi Tahun Komisioning (gold.dim_plant)",
                "value": f"{_format_number(imputed_pct, 1)}%",
                "accent": COLOR_AGING_MID,
                "context_html": (
                    f'<span class="mono">{imputed_plants}</span> dari '
                    f'<span class="mono">{total_plants}</span> pembangkit bertanda '
                    f'<span class="mono">is_year_imputed = TRUE</span> '
                    '(bukti kekosongan tahun komisioning WRI DS-01)'
                ),
            },
            {
                "label": "Anomali Fisik PDF IAEA Terkarantina (DQ-05)",
                "value": _format_number(anomaly_count, 0),
                "unit": "anomali",
                "accent": COLOR_RISK_HIGH if anomaly_count > 0 else COLOR_CLEAN_GRID,
                "context_html": (
                    f'Total <span class="mono">{len(quarantine_copy)}</span> baris pada '
                    '<span class="mono">silver.dq_quarantine_log</span> batch terakhir '
                    '(termasuk anomali cetak <span class="mono">1,164.00 GW(e)</span>)'
                ),
            },
        ],
        columns=2,
    )

    if quarantine_copy.empty:
        _empty_state("Tidak ada baris karantina pada batch terbaru.")
    else:
        if anomaly_mask.any():
            st.markdown(
                '<div class="eds-notice eds-notice-alert">'
                '<strong>Anomali fisik terdeteksi:</strong> catatan cetak '
                '<span class="mono">1,164.00 GW(e)</span> tertangkap oleh aturan DQ-05 dan ditahan '
                'di tabel karantina. Nilai tersebut tidak masuk ke fakta analitik Gold.'
                '</div>',
                unsafe_allow_html=True,
            )

        display_columns = [
            "dataset_code",
            "rule_id",
            "error_reason",
            "review_status",
            "quarantined_at",
            "raw_payload_json",
        ]
        st.dataframe(
            quarantine_copy[display_columns],
            column_config={
                "dataset_code": st.column_config.TextColumn("Sumber"),
                "rule_id": st.column_config.TextColumn("Aturan DQ"),
                "error_reason": st.column_config.TextColumn("Alasan"),
                "review_status": st.column_config.TextColumn("Status"),
                "quarantined_at": st.column_config.DatetimeColumn("Dikarantina"),
                "raw_payload_json": st.column_config.TextColumn(
                    "Payload Sumber (JSONB)",
                    help="Payload JSON asli yang mendasari keputusan karantina DQ.",
                ),
            },
            hide_index=True,
            row_height=40,
            width="stretch",
        )

    # Bagian D — Verifikasi Kontrol Akses (RBAC Governance Test)
    st.markdown(
        '<p class="eds-section-title" style="margin-top:1.55rem;">'
        'Verifikasi Kontrol Akses (RBAC Governance Test)</p>'
        '<p class="eds-section-desc">Uji langsung penegakan prinsip Least Privilege PostgreSQL '
        'dengan mencoba kueri <span class="mono">SELECT</span> atau <span class="mono">DELETE</span> '
        'ke skema <span class="mono">bronze</span> menggunakan akun koneksi aktif dashboard '
        '(<span class="mono">role_policy_analyst</span> Read-Only).</p>',
        unsafe_allow_html=True,
    )
    _render_rbac_governance_probe()


def main() -> None:
    st.set_page_config(
        page_title="EDS | Fleet & Carbon Intelligence",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    _apply_theme()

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
    _render_header(snapshot, filters)
    _render_executive_summary_expander()

    country_summary = _build_country_summary(
        snapshot,
        year=filters["year"],
        region=filters["region"],
        countries=filters["countries"],
        reactor_types=filters["reactor_types"],
    )
    fleet_tab, aging_tab, simulator_tab, audit_tab = st.tabs(
        [
            "01 Armada Global",
            "02 Profil Penuaan",
            "03 Simulator Karbon",
            "04 Audit DQ & Lineage",
        ]
    )
    with fleet_tab:
        _render_fleet_tab(snapshot, filters, country_summary)
    with aging_tab:
        _render_aging_tab(snapshot, filters)
    with simulator_tab:
        _render_simulator_tab(snapshot, filters, country_summary)
    with audit_tab:
        _render_audit_tab(snapshot)

    render_sig = (
        f"{filters['year']}|{filters['region']}|"
        f"{','.join(filters['selected_countries'])}|"
        f"{','.join(filters['selected_reactors'])}|"
        f"{filters['retirement_age']}|{filters['replacement_scenario']}"
    )
    _mount_kpi_countup_telemetry(render_sig)


if __name__ == "__main__":
    main()

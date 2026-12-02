"""Pemuatan idempoten dari staging Silver ke star schema Gold."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.utils.db import get_engine, transaction
from src.utils.iso_mapper import map_country


def _valid_batch_id(batch_id: UUID | str) -> str:
    try:
        return str(UUID(str(batch_id)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("batch_id harus berupa UUID yang valid") from exc


def _scalar(connection: Any, statement: str, batch: str) -> int:
    return int(connection.execute(text(statement), {"batch_id": batch}).scalar_one())


def load_gold(
    batch_id: UUID | str,
    *,
    engine: Engine | None = None,
) -> dict[str, int | str]:
    """UPSERT dimensi dan fakta dalam satu transaksi ACID PostgreSQL.

    Semua sumber dibatasi pada batch yang sama. Jika satu statement gagal,
    context manager transaksi melakukan rollback untuk seluruh pemuatan.
    """
    batch = _valid_batch_id(batch_id)
    owns_engine = engine is None
    active_engine = engine if engine is not None else get_engine(role="data_engineer")
    try:
        with transaction(active_engine) as connection:
            source_counts = {
                "plants": _scalar(
                    connection,
                    "SELECT COUNT(*) FROM silver.stg_nuclear_plants WHERE source_batch_id = :batch_id",
                    batch,
                ),
                "fleet": _scalar(
                    connection,
                    "SELECT COUNT(*) FROM silver.stg_nuclear_fleet WHERE source_batch_id = :batch_id",
                    batch,
                ),
                "carbon": _scalar(
                    connection,
                    "SELECT COUNT(*) FROM silver.stg_carbon_mix WHERE source_batch_id = :batch_id",
                    batch,
                ),
            }
            if not any(source_counts.values()):
                # A batch containing only rejected source rows is still a valid
                # DQ outcome: its quarantine and audit logs have committed in
                # Silver, while Gold remains unchanged.
                return {
                    "batch_id": batch,
                    "plants_upserted": 0,
                    "fleet_facts_upserted": 0,
                    "carbon_facts_upserted": 0,
                }

            # 1. Country dimension. Carbon staging has no region column, so
            # resolve its canonical country metadata through the shared mapper.
            country_sources = connection.execute(
                text(
                    """SELECT country_iso3, country_name
                       FROM silver.stg_nuclear_plants WHERE source_batch_id = :batch_id
                       UNION
                       SELECT country_iso3, country_name
                       FROM silver.stg_nuclear_fleet WHERE source_batch_id = :batch_id
                       UNION
                       SELECT country_iso3, country_name
                       FROM silver.stg_carbon_mix WHERE source_batch_id = :batch_id"""
                ),
                {"batch_id": batch},
            ).mappings()
            countries: dict[str, dict[str, str]] = {}
            for row in country_sources:
                iso3 = row["country_iso3"]
                mapping = map_country(iso3) or map_country(row["country_name"])
                countries[iso3] = {
                    "country_iso3": iso3,
                    "country_name": mapping.country_name if mapping else row["country_name"],
                    "region_name": (
                        mapping.region_name if mapping and mapping.region_name else "Tidak diketahui"
                    ),
                }
            if countries:
                connection.execute(
                    text(
                        """INSERT INTO gold.dim_country
                               (country_iso3, country_name, region_name)
                           VALUES (:country_iso3, :country_name, :region_name)
                           ON CONFLICT (country_iso3) DO UPDATE SET
                               country_name = EXCLUDED.country_name,
                               region_name = EXCLUDED.region_name,
                               updated_at = CURRENT_TIMESTAMP"""
                    ),
                    list(countries.values()),
                )

            # 2. Reactor type dimension (known reference types plus staged codes)
            connection.execute(
                text(
                    """WITH reactor_types (reactor_code, reactor_description, priority) AS (
                           VALUES
                             ('PWR', 'Pressurized Water Reactor', 1),
                             ('BWR', 'Boiling Water Reactor', 1),
                             ('PHWR', 'Pressurized Heavy Water Reactor', 1),
                             ('GCR', 'Gas Cooled Reactor', 1),
                             ('HTGR', 'High Temperature Gas Cooled Reactor', 1),
                             ('LWGR', 'Light Water Graphite Reactor', 1),
                             ('FBR', 'Fast Breeder Reactor', 1)
                           UNION ALL
                           SELECT DISTINCT UPPER(reactor_code),
                                  'Reactor type ' || UPPER(reactor_code),
                                  2
                           FROM silver.stg_nuclear_fleet
                           WHERE source_batch_id = :batch_id
                       )
                       INSERT INTO gold.dim_reactor_type (reactor_code, reactor_description)
                       SELECT DISTINCT ON (reactor_code)
                              reactor_code, reactor_description
                       FROM reactor_types
                       ORDER BY reactor_code, priority
                       ON CONFLICT (reactor_code) DO UPDATE SET
                           reactor_description = EXCLUDED.reactor_description"""
                ),
                {"batch_id": batch},
            )

            # 3. Time dimension
            connection.execute(
                text(
                    """WITH years AS (
                           SELECT data_vintage_year AS vintage_year
                           FROM silver.stg_nuclear_plants
                           WHERE source_batch_id = :batch_id
                           UNION
                           SELECT vintage_year FROM silver.stg_nuclear_fleet
                           WHERE source_batch_id = :batch_id
                           UNION
                           SELECT vintage_year FROM silver.stg_carbon_mix
                           WHERE source_batch_id = :batch_id
                       )
                       INSERT INTO gold.dim_time (vintage_year, decade_label)
                       SELECT vintage_year,
                              ((vintage_year / 10) * 10)::TEXT || 's'
                       FROM years
                       WHERE vintage_year BETWEEN 2023 AND 2025
                       ON CONFLICT (vintage_year) DO UPDATE SET
                           decade_label = EXCLUDED.decade_label"""
                ),
                {"batch_id": batch},
            )

            # 4. Plant dimension
            connection.execute(
                text(
                    """INSERT INTO gold.dim_plant
                           (gppd_idnr, country_key, plant_name, capacity_gwe,
                            commissioning_year, is_year_imputed, latitude, longitude,
                            source_file)
                       SELECT p.gppd_idnr, c.country_key, p.plant_name, p.capacity_gwe,
                              p.commissioning_year, p.is_year_imputed, p.latitude,
                              p.longitude, p.source_file
                       FROM silver.stg_nuclear_plants AS p
                       JOIN gold.dim_country AS c ON c.country_iso3 = p.country_iso3
                       WHERE p.source_batch_id = :batch_id
                       ON CONFLICT (gppd_idnr) DO UPDATE SET
                           country_key = EXCLUDED.country_key,
                           plant_name = EXCLUDED.plant_name,
                           capacity_gwe = EXCLUDED.capacity_gwe,
                           commissioning_year = EXCLUDED.commissioning_year,
                           is_year_imputed = EXCLUDED.is_year_imputed,
                           latitude = EXCLUDED.latitude,
                           longitude = EXCLUDED.longitude,
                           source_file = EXCLUDED.source_file"""
                ),
                {"batch_id": batch},
            )

            # 5. Nuclear fleet facts
            connection.execute(
                text(
                    """INSERT INTO gold.fact_nuclear_fleet_status
                           (country_key, reactor_type_key, time_key, operational_units,
                            under_construction_units, suspended_units,
                            operational_capacity_gwe, units_over_30_years,
                            units_over_40_years, capacity_at_risk_gwe, source_batch_id)
                       SELECT c.country_key, r.reactor_type_key, t.time_key,
                              s.operational_units, s.under_construction_units,
                              s.suspended_units, s.operational_capacity_gwe,
                              s.units_over_30_years, s.units_over_40_years,
                              s.capacity_at_risk_gwe, s.source_batch_id
                       FROM silver.stg_nuclear_fleet AS s
                       JOIN gold.dim_country AS c ON c.country_iso3 = s.country_iso3
                       JOIN gold.dim_reactor_type AS r ON r.reactor_code = s.reactor_code
                       JOIN gold.dim_time AS t ON t.vintage_year = s.vintage_year
                       WHERE s.source_batch_id = :batch_id
                       ON CONFLICT ON CONSTRAINT uq_fleet_grain DO UPDATE SET
                           operational_units = EXCLUDED.operational_units,
                           under_construction_units = EXCLUDED.under_construction_units,
                           suspended_units = EXCLUDED.suspended_units,
                           operational_capacity_gwe = EXCLUDED.operational_capacity_gwe,
                           units_over_30_years = EXCLUDED.units_over_30_years,
                           units_over_40_years = EXCLUDED.units_over_40_years,
                           capacity_at_risk_gwe = EXCLUDED.capacity_at_risk_gwe,
                           source_batch_id = EXCLUDED.source_batch_id"""
                ),
                {"batch_id": batch},
            )

            # 6. Country carbon mix facts
            connection.execute(
                text(
                    """INSERT INTO gold.fact_country_carbon_mix
                           (country_key, time_key, nuclear_share_pct, fossil_share_pct,
                            renewable_share_pct, total_generation_twh,
                            carbon_intensity_gco2_kwh, source_batch_id)
                       SELECT c.country_key, t.time_key, s.nuclear_share_pct,
                              s.fossil_share_pct, s.renewable_share_pct,
                              s.total_generation_twh, s.carbon_intensity_gco2_kwh,
                              s.source_batch_id
                       FROM silver.stg_carbon_mix AS s
                       JOIN gold.dim_country AS c ON c.country_iso3 = s.country_iso3
                       JOIN gold.dim_time AS t ON t.vintage_year = s.vintage_year
                       WHERE s.source_batch_id = :batch_id
                       ON CONFLICT ON CONSTRAINT uq_carbon_grain DO UPDATE SET
                           nuclear_share_pct = EXCLUDED.nuclear_share_pct,
                           fossil_share_pct = EXCLUDED.fossil_share_pct,
                           renewable_share_pct = EXCLUDED.renewable_share_pct,
                           total_generation_twh = EXCLUDED.total_generation_twh,
                           carbon_intensity_gco2_kwh = EXCLUDED.carbon_intensity_gco2_kwh,
                           source_batch_id = EXCLUDED.source_batch_id"""
                ),
                {"batch_id": batch},
            )

            return {
                "batch_id": batch,
                "plants_upserted": source_counts["plants"],
                "fleet_facts_upserted": source_counts["fleet"],
                "carbon_facts_upserted": source_counts["carbon"],
            }
    finally:
        if owns_engine:
            active_engine.dispose()


def verify_views(*, engine: Engine | None = None) -> dict[str, int]:
    """Pastikan dua view Gold dapat dibaca dan kembalikan jumlah barisnya."""
    owns_engine = engine is None
    active_engine = engine if engine is not None else get_engine(role="data_engineer")
    try:
        with active_engine.connect() as connection:
            fleet_analytics = int(
                connection.execute(
                    text("SELECT COUNT(*) FROM gold.vw_fleet_carbon_analytics")
                ).scalar_one()
            )
            aging_by_type = int(
                connection.execute(
                    text("SELECT COUNT(*) FROM gold.vw_reactor_aging_by_type")
                ).scalar_one()
            )
        return {
            "gold.vw_fleet_carbon_analytics": fleet_analytics,
            "gold.vw_reactor_aging_by_type": aging_by_type,
        }
    finally:
        if owns_engine:
            active_engine.dispose()

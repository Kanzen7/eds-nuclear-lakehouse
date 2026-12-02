"""Integration tests TC-01–TC-05 untuk PostgreSQL EDS Lakehouse.

Tests ini menjalankan ETL sungguhan dan mengubah Silver/Gold. Arahkan
``EDS_TEST_DB_NAME`` ke database khusus bernama ``*_test`` sebelum menjalankan
pytest; fixture menyiapkan skema dan sumber demo yang terisolasi.
"""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

# Pastikan paket lokal dapat diimpor saat pytest menggunakan importlib mode
# atau dijalankan dari launcher Windows yang tidak menambahkan root proyek.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.etl.extract_bronze import extract_bronze
from src.etl.load_gold import load_gold
from src.etl.transform_silver import transform_silver
from src.utils.db import get_engine
from src.utils.init_db import initialize_database
from src.utils.sample_seed import ensure_sample_data

def _query_scalar(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params or {}).scalar_one()


@pytest.fixture(scope="module")
def integration_context(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Bangun batch demo di database test terpisah, lalu siapkan Silver."""
    load_dotenv(PROJECT_ROOT / ".env")
    test_database = os.getenv(
        "EDS_TEST_DB_NAME", "eds_nuclear_lakehouse_test"
    ).strip()
    if "test" not in test_database.casefold():
        pytest.fail("Perlindungan data: EDS_TEST_DB_NAME harus mengandung kata 'test'.")
    required_environment = (
        "DB_HOST",
        "DB_PORT",
        "DB_ADMIN_USER",
        "DB_ADMIN_PASSWORD",
        "DB_USER",
        "DB_PASSWORD",
        "POLICY_ANALYST_DB_USER",
        "POLICY_ANALYST_DB_PASSWORD",
    )
    missing_environment = [
        name for name in required_environment if not os.getenv(name, "").strip()
    ]
    if missing_environment:
        pytest.skip(
            "Integration test membutuhkan konfigurasi PostgreSQL di .env; variabel "
            f"belum diisi: {', '.join(missing_environment)}."
        )

    original_database = os.environ.get("DB_NAME")
    os.environ["DB_NAME"] = test_database
    engineer_engine: Engine | None = None
    analyst_engine: Engine | None = None
    try:
        # Database harus sudah dibuat di PostgreSQL. Migrations are idempotent
        # and grant the read-only roles used by TC-04 and the dashboard.
        bootstrap_engine = get_engine(role="bootstrap")
        try:
            initialize_database(bootstrap_engine)
        finally:
            bootstrap_engine.dispose()

        engineer_engine = get_engine(role="data_engineer")
        batch_id = str(uuid4())
        raw_dir = tmp_path_factory.mktemp("eds_sample_sources")
        ensure_sample_data(raw_dir)
        extract_counts = extract_bronze(batch_id, data_dir=raw_dir, engine=engineer_engine)

        # Add deterministic dirty rows to prove DQ behavior even when the
        # selected external source files do not contain the expected examples.
        null_sentinel = f"PYTEST_NULL_{batch_id[:8]}"
        ingested_at = datetime.now(timezone.utc)
        with engineer_engine.begin() as connection:
            connection.execute(
                text(
                    """INSERT INTO bronze.raw_wri_plants
                           (gppd_idnr, country, name, capacity_mw, primary_fuel,
                            commissioning_year, latitude, longitude, batch_id,
                            source_file, data_vintage_year, ingested_at)
                       VALUES (:gppd_idnr, 'France', 'Pytest null-capacity row', NULL,
                               'Nuclear', NULL, 46.2, 2.2, :batch_id,
                               'pytest_null_row.csv', 2025, :ingested_at)"""
                ),
                {
                    "gppd_idnr": null_sentinel,
                    "batch_id": batch_id,
                    "ingested_at": ingested_at,
                },
            )
            connection.execute(
                text(
                    """INSERT INTO bronze.raw_iaea_reactors
                           (country_raw, reactor_code, operational_units,
                            under_construction_units, suspended_units,
                            operational_capacity_gwe, units_over_30_years,
                            units_over_40_years, capacity_over_40_years_gwe,
                            batch_id, source_file, data_vintage_year, ingested_at)
                       VALUES ('World', 'TOTAL', 0, 0, 0, 0, 0, 0, 1164.00,
                               :batch_id, 'pytest_physical_anomaly.pdf', 2025, :ingested_at)"""
                ),
                {"batch_id": batch_id, "ingested_at": ingested_at},
            )

        transform_counts = transform_silver(batch_id, engine=engineer_engine)
        load_gold(batch_id, engine=engineer_engine)
        analyst_engine = get_engine(role="policy_analyst")
        yield {
            "engine": engineer_engine,
            "analyst_engine": analyst_engine,
            "batch_id": batch_id,
            "null_sentinel": null_sentinel,
            "extract_counts": extract_counts,
            "transform_counts": transform_counts,
        }
    finally:
        if analyst_engine is not None:
            analyst_engine.dispose()
        if engineer_engine is not None:
            engineer_engine.dispose()
        if original_database is None:
            os.environ.pop("DB_NAME", None)
        else:
            os.environ["DB_NAME"] = original_database


def test_tc01_bronze_ingests_csv_and_pdf_with_lineage(
    integration_context: dict[str, Any],
) -> None:
    """CSV dan PDF masuk ke tabel Bronze dengan source_file/ingested_at 100%."""
    engine = integration_context["engine"]
    batch_id = integration_context["batch_id"]
    table_names = (
        "raw_wri_plants",
        "raw_iaea_reactors",
        "raw_ember_emissions",
    )
    for table in table_names:
        with engine.connect() as connection:
            total, complete_lineage = connection.execute(
                text(
                    f"""SELECT COUNT(*),
                               COUNT(*) FILTER (
                                   WHERE source_file IS NOT NULL AND ingested_at IS NOT NULL
                               )
                        FROM bronze.{table}
                        WHERE batch_id = :batch_id"""
                ),
                {"batch_id": batch_id},
            ).one()
        assert total > 0, f"Tidak ada rekaman pada bronze.{table} untuk batch uji."
        assert complete_lineage == total, f"Lineage tidak lengkap di bronze.{table}."


def test_tc02_quarantines_anomaly_and_null_and_logs_six_dimensions(
    integration_context: dict[str, Any],
) -> None:
    """Anomali 1.164 GW(e), nilai NULL wajib, dan audit enam dimensi tertangkap."""
    engine = integration_context["engine"]
    batch_id = integration_context["batch_id"]
    null_sentinel = integration_context["null_sentinel"]

    anomaly_count = _query_scalar(
        engine,
        """SELECT COUNT(*)
           FROM silver.dq_quarantine_log
           WHERE batch_id = :batch_id
             AND rule_id = 'DQ-05'
             AND (raw_payload ->> 'capacity_over_40_years_gwe')::NUMERIC = 1164.00
             AND review_status = 'PENDING'""",
        {"batch_id": batch_id},
    )
    assert anomaly_count >= 1

    null_count = _query_scalar(
        engine,
        """SELECT COUNT(*)
           FROM silver.dq_quarantine_log
           WHERE batch_id = :batch_id
             AND raw_payload ->> 'gppd_idnr' = :sentinel
             AND raw_payload ? 'capacity_mw'
             AND raw_payload -> 'capacity_mw' = 'null'::JSONB
             AND rule_id = 'DQ-01'""",
        {"batch_id": batch_id, "sentinel": null_sentinel},
    )
    assert null_count >= 1

    audit_dimensions = _query_scalar(
        engine,
        """SELECT COUNT(DISTINCT dq_dimension)
           FROM silver.audit_dq_log WHERE batch_id = :batch_id""",
        {"batch_id": batch_id},
    )
    assert audit_dimensions == 6
    assert integration_context["transform_counts"]["dq_audit_rows"] >= 6


def test_tc03_gold_load_is_idempotent_and_preserves_referential_integrity(
    integration_context: dict[str, Any],
) -> None:
    """Dua kali UPSERT menghasilkan jumlah fakta tetap dan seluruh FK valid."""
    engine = integration_context["engine"]
    batch_id = integration_context["batch_id"]

    load_gold(batch_id, engine=engine)
    first_fleet_count = _query_scalar(
        engine, "SELECT COUNT(*) FROM gold.fact_nuclear_fleet_status"
    )
    first_carbon_count = _query_scalar(
        engine, "SELECT COUNT(*) FROM gold.fact_country_carbon_mix"
    )

    load_gold(batch_id, engine=engine)
    second_fleet_count = _query_scalar(
        engine, "SELECT COUNT(*) FROM gold.fact_nuclear_fleet_status"
    )
    second_carbon_count = _query_scalar(
        engine, "SELECT COUNT(*) FROM gold.fact_country_carbon_mix"
    )
    assert (second_fleet_count, second_carbon_count) == (
        first_fleet_count,
        first_carbon_count,
    )

    duplicate_fleet_grains = _query_scalar(
        engine,
        """SELECT COUNT(*) FROM (
               SELECT country_key, reactor_type_key, time_key
               FROM gold.fact_nuclear_fleet_status
               GROUP BY country_key, reactor_type_key, time_key
               HAVING COUNT(*) > 1
           ) AS duplicate_grains""",
    )
    duplicate_carbon_grains = _query_scalar(
        engine,
        """SELECT COUNT(*) FROM (
               SELECT country_key, time_key
               FROM gold.fact_country_carbon_mix
               GROUP BY country_key, time_key
               HAVING COUNT(*) > 1
           ) AS duplicate_grains""",
    )
    assert duplicate_fleet_grains == 0
    assert duplicate_carbon_grains == 0

    missing_fleet_dimensions = _query_scalar(
        engine,
        """SELECT COUNT(*)
           FROM gold.fact_nuclear_fleet_status AS f
           LEFT JOIN gold.dim_country AS c ON c.country_key = f.country_key
           LEFT JOIN gold.dim_reactor_type AS r ON r.reactor_type_key = f.reactor_type_key
           LEFT JOIN gold.dim_time AS t ON t.time_key = f.time_key
           WHERE c.country_key IS NULL OR r.reactor_type_key IS NULL OR t.time_key IS NULL""",
    )
    missing_carbon_dimensions = _query_scalar(
        engine,
        """SELECT COUNT(*)
           FROM gold.fact_country_carbon_mix AS f
           LEFT JOIN gold.dim_country AS c ON c.country_key = f.country_key
           LEFT JOIN gold.dim_time AS t ON t.time_key = f.time_key
           WHERE c.country_key IS NULL OR t.time_key IS NULL""",
    )
    assert missing_fleet_dimensions == 0
    assert missing_carbon_dimensions == 0


@pytest.mark.parametrize(
    "statement",
    (
        "UPDATE bronze.raw_wri_plants SET name = name WHERE FALSE",
        "DELETE FROM bronze.raw_wri_plants WHERE FALSE",
    ),
    ids=("update", "delete"),
)
def test_tc04_policy_analyst_cannot_mutate_bronze(
    integration_context: dict[str, Any],
    statement: str,
) -> None:
    """Akun role_policy_analyst menerima permission denied untuk mutasi Bronze."""
    connection = integration_context["analyst_engine"].connect()
    transaction = connection.begin()
    try:
        with pytest.raises(DBAPIError) as exc_info:
            connection.execute(text(statement))
        pgcode = getattr(exc_info.value.orig, "pgcode", None)
        message = str(exc_info.value).casefold()
        assert pgcode == "42501" or any(
            token in message
            for token in ("permission denied", "ijin ditolak", "izin ditolak", "insufficientprivilege")
        ), f"Diharapkan error RBAC InsufficientPrivilege (42501), diterima: {exc_info.value}"
    finally:
        if transaction.is_active:
            transaction.rollback()
        connection.close()


def test_tc05_analytics_view_responds_under_two_seconds(
    integration_context: dict[str, Any],
) -> None:
    """View dashboard selesai dibaca dalam batas kinerja spesifikasi."""
    engine = integration_context["engine"]
    started = time.perf_counter()
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT * FROM gold.vw_fleet_carbon_analytics")
        ).fetchall()
    elapsed = time.perf_counter() - started
    assert rows, "View analitik kosong setelah pemuatan batch demo."
    assert elapsed < 2.00, f"Kueri view membutuhkan {elapsed:.3f} detik."

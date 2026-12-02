"""Transformasi Bronze ke Silver, gerbang DQ, dan karantina dead-letter."""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.utils.db import get_engine, transaction
from src.utils.iso_mapper import CountryMapping, map_country

_TABLES = {
    "DS-01": ("raw_wri_plants", "raw_wri_plant_id"),
    "DS-02": ("raw_iaea_reactors", "raw_iaea_reactor_id"),
    "DS-03": ("raw_ember_emissions", "raw_ember_emission_id"),
}
_DIMENSIONS = ("DQ-01", "DQ-02", "DQ-03", "DQ-04", "DQ-05", "DQ-06")
_GLOBAL_REFERENCE_GWE = Decimal("377.10")
_ACCURACY_TOLERANCE = Decimal("0.005")


def _valid_batch_id(batch_id: UUID | str) -> str:
    try:
        return str(UUID(str(batch_id)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("batch_id harus berupa UUID yang valid") from exc


def _as_decimal(value: Any) -> Decimal | None:
    if value is None or value is pd.NA:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    try:
        result = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def _as_int(value: Any) -> int | None:
    number = _as_decimal(value)
    if number is None or number != number.to_integral_value():
        return None
    return int(number)


def _is_present(value: Any) -> bool:
    if value is None or value is pd.NA:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    try:
        return not bool(pd.isna(value))
    except (TypeError, ValueError):
        return True


def _text_value(value: Any) -> str:
    return str(value).strip() if _is_present(value) else ""


def _json_safe(value: Any) -> Any:
    """Konversi tipe pandas/SQL ke nilai JSON yang aman, termasuk NaN -> null."""
    if value is None or value is pd.NA:
        return None
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value) if value.is_finite() else None
    if hasattr(value, "item"):
        try:
            value = value.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _read_batch(connection: Any, table: str, primary_key: str, batch_id: str) -> list[dict[str, Any]]:
    query = text(
        f"SELECT * FROM bronze.{table} WHERE batch_id = :batch_id "
        f"ORDER BY ingested_at ASC, {primary_key} ASC"
    )
    return pd.read_sql_query(query, connection, params={"batch_id": batch_id}).to_dict(
        orient="records"
    )


def _country(value: Any) -> CountryMapping | None:
    return map_country(value if isinstance(value, str) else None)


def _record_year(record: dict[str, Any], dataset: str) -> int | None:
    field = "vintage_year" if dataset == "DS-03" else "data_vintage_year"
    return _as_int(record.get(field))


def _median_int(values: list[int]) -> int | None:
    if not values:
        return None
    return int(round(statistics.median(values)))


def _validate_record(
    dataset: str,
    record: dict[str, Any],
    mapping: CountryMapping | None,
) -> dict[str, str]:
    """Kembalikan pelanggaran per aturan; anomali data tidak melempar exception."""
    errors: dict[str, str] = {}
    year = _record_year(record, dataset)

    if dataset == "DS-01":
        required = ("gppd_idnr", "country", "name", "capacity_mw", "primary_fuel")
        if year is None or any(not _is_present(record.get(column)) for column in required):
            errors["DQ-01"] = (
                "Kunci/atribut wajib WRI kosong (ID, negara, vintage, nama, bahan bakar, "
                "atau kapasitas)."
            )
        if (
            len(_text_value(record.get("gppd_idnr"))) > 30
            or len(_text_value(record.get("name"))) > 150
        ):
            errors["DQ-05"] = "ID atau nama pembangkit melampaui batas kolom Silver."
        capacity = _as_decimal(record.get("capacity_mw"))
        if capacity is None or capacity < 0:
            errors["DQ-05"] = "Kapasitas WRI harus numerik dan tidak negatif."
        commissioning = _as_int(record.get("commissioning_year"))
        if _is_present(record.get("commissioning_year")) and (
            commissioning is None or commissioning < 1900 or commissioning > (year or 2050)
        ):
            errors["DQ-05"] = "Tahun komisioning tidak valid atau melampaui vintage sumber."
        latitude = _as_decimal(record.get("latitude"))
        longitude = _as_decimal(record.get("longitude"))
        if (_is_present(record.get("latitude")) and (latitude is None or not -90 <= latitude <= 90)) or (
            _is_present(record.get("longitude")) and (longitude is None or not -180 <= longitude <= 180)
        ):
            errors["DQ-05"] = "Koordinat pembangkit berada di luar rentang geografis."
        if mapping is None or not mapping.region_name:
            errors["DQ-03"] = "Negara WRI tidak dapat dipetakan ke ISO-3 dan region."
        if not _is_present(record.get("gppd_idnr")):
            errors["DQ-04"] = "gppd_idnr kosong sehingga keunikan tidak dapat dijamin."

    elif dataset == "DS-02":
        required = (
            "country_raw",
            "reactor_code",
            "operational_units",
            "operational_capacity_gwe",
        )
        if year is None or any(not _is_present(record.get(column)) for column in required):
            errors["DQ-01"] = (
                "Atribut wajib IAEA (negara, tipe, vintage, unit operasi, atau kapasitas) kosong."
            )
        if mapping is None or not mapping.region_name:
            errors["DQ-03"] = "Entitas IAEA bukan negara yang dikenal; agregat global tidak masuk Silver."
        operational = _as_decimal(record.get("operational_capacity_gwe"))
        if operational is None or operational < 0:
            errors["DQ-05"] = "Kapasitas operasi IAEA harus numerik dan tidak negatif."
        op_units = _as_int(record.get("operational_units"))
        over30 = _as_int(record.get("units_over_30_years")) or 0
        over40 = _as_int(record.get("units_over_40_years")) or 0
        risk = _as_decimal(record.get("capacity_over_40_years_gwe"))
        optional_counts = (
            op_units,
            _as_int(record.get("under_construction_units")),
            _as_int(record.get("suspended_units")),
            over30,
            over40,
        )
        if any(value is not None and value < 0 for value in optional_counts):
            errors["DQ-05"] = "Jumlah unit IAEA tidak boleh negatif."
        if (op_units is not None and over30 > op_units) or (
            op_units is not None and over40 > op_units
        ) or over40 > over30:
            errors["DQ-05"] = "Kelompok umur reaktor tidak konsisten dengan jumlah unit operasi."
        if len(_text_value(record.get("reactor_code"))) > 20:
            errors["DQ-05"] = "Kode tipe reaktor melampaui batas kolom Silver."
        if risk is not None and (risk < 0 or operational is None or risk > operational):
            errors["DQ-05"] = (
                "Kapasitas kelompok >40 tahun melebihi kapasitas operasi; anomali fisika "
                "seperti 1,164.00 GW(e) dikarantina."
            )
        if risk is None and _is_present(record.get("capacity_over_40_years_gwe")):
            errors["DQ-05"] = "Kapasitas kelompok >40 tahun bukan angka GW(e) yang valid."

    else:  # DS-03
        required = ("country_raw", "carbon_intensity_gco2_kwh")
        if year is None or any(not _is_present(record.get(column)) for column in required):
            errors["DQ-01"] = "Negara, vintage, atau intensitas karbon Ember wajib diisi."
        source_iso = _text_value(record.get("iso_code")).upper()
        if mapping is None or not mapping.region_name:
            errors["DQ-03"] = "Label Ember bukan negara yang dikenal; agregat tidak masuk Silver."
        elif source_iso and source_iso != mapping.iso_alpha3:
            errors["DQ-03"] = (
                f"Kode ISO sumber {source_iso} tidak cocok dengan {mapping.iso_alpha3} "
                "hasil standardisasi nama negara."
            )
        for column in ("nuclear_share_pct", "fossil_share_pct", "renewable_share_pct"):
            value = _as_decimal(record.get(column))
            if _is_present(record.get(column)) and (value is None or not 0 <= value <= 100):
                errors["DQ-05"] = f"{column} harus berada pada rentang 0–100 persen."
        for column in ("total_generation_twh", "carbon_intensity_gco2_kwh"):
            value = _as_decimal(record.get(column))
            if _is_present(record.get(column)) and (value is None or value < 0):
                errors["DQ-05"] = f"{column} harus numerik dan tidak negatif."

    if year is None or not 2023 <= year <= 2025 or not _is_present(record.get("ingested_at")):
        errors["DQ-06"] = "Vintage harus 2023–2025 dan waktu ingest harus tersedia."
    return errors


def _business_key(dataset: str, record: dict[str, Any], mapping: CountryMapping | None) -> tuple[Any, ...] | None:
    if dataset == "DS-01":
        identifier = _text_value(record.get("gppd_idnr"))
        return (identifier,) if identifier else None
    if mapping is None:
        return None
    if dataset == "DS-02":
        code = _text_value(record.get("reactor_code")).upper()
        year = _record_year(record, dataset)
        return (mapping.iso_alpha3, code, year) if code and year is not None else None
    year = _record_year(record, dataset)
    return (mapping.iso_alpha3, year) if year is not None else None


def _insert_frame(connection: Any, table: str, records: list[dict[str, Any]]) -> int:
    if not records:
        return 0
    frame = pd.DataFrame.from_records(records)
    frame.to_sql(
        table,
        con=connection,
        schema="silver",
        if_exists="append",
        index=False,
        chunksize=500,
        method="multi",
    )
    return len(frame)


def transform_silver(
    batch_id: UUID | str,
    *,
    engine: Engine | None = None,
) -> dict[str, int | str | float]:
    """Validasi batch Bronze, karantina pelanggaran, dan tulis staging Silver.

    Bronze hanya dibaca. Staging merepresentasikan batch bersih terbaru dan
    diganti secara transaksional; audit serta karantina batch sebelumnya tetap
    disimpan untuk lineage dan peninjauan.
    """
    batch = _valid_batch_id(batch_id)
    owns_engine = engine is None
    active_engine = engine if engine is not None else get_engine(role="data_engineer")
    try:
        with transaction(active_engine) as connection:
            raw_by_dataset = {
                dataset: _read_batch(connection, table, primary_key, batch)
                for dataset, (table, primary_key) in _TABLES.items()
            }

            # Filtering WRI fuel is an intended business transformation; raw
            # records for other fuels remain untouched in Bronze.
            raw_by_dataset["DS-01"] = [
                row
                for row in raw_by_dataset["DS-01"]
                if _text_value(row.get("primary_fuel")).casefold() == "nuclear"
            ]

            # Filtering DS-03 (OWID/Ember) to the 2023–2025 analytical study
            # window preserves multi-decade historical archives (1900–2022)
            # untouched in Bronze without flooding the DQ quarantine log, while
            # retaining NULL or >2025 vintage rows so DQ-06 catches invalid dates.
            raw_by_dataset["DS-03"] = [
                row
                for row in raw_by_dataset["DS-03"]
                if (yr := _as_int(row.get("vintage_year"))) is None or yr >= 2023
            ]

            records: dict[str, list[dict[str, Any]]] = {}
            mappings: dict[int, CountryMapping | None] = {}
            errors_by_record: dict[int, dict[str, str]] = {}
            for dataset, rows in raw_by_dataset.items():
                records[dataset] = rows
                for row in rows:
                    marker = id(row)
                    raw_country = row.get("country") if dataset == "DS-01" else row.get("country_raw")
                    mapping = _country(raw_country)
                    mappings[marker] = mapping
                    errors_by_record[marker] = _validate_record(dataset, row, mapping)

            # DQ-04: newest source timestamp wins; tied ingests are resolved by
            # the monotonically increasing Bronze identity for deterministic replay.
            for dataset, rows in records.items():
                groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
                for row in rows:
                    marker = id(row)
                    key = _business_key(dataset, row, mappings[marker])
                    if key is not None:
                        groups[key].append(row)
                    elif "DQ-01" not in errors_by_record[marker]:
                        errors_by_record[marker]["DQ-04"] = (
                            "Business key untuk deduplikasi tidak lengkap atau tidak dapat dibentuk."
                        )
                for key, duplicates in groups.items():
                    if len(duplicates) <= 1:
                        continue
                    ordered = sorted(
                        duplicates,
                        key=lambda row: (
                            str(row.get("ingested_at") or ""),
                            _as_int(row.get(_TABLES[dataset][1])) or 0,
                        ),
                    )
                    for loser in ordered[:-1]:
                        errors_by_record[id(loser)]["DQ-04"] = (
                            f"Duplikat business key {key!r}; dipilih baris dengan ingested_at "
                            "terbaru (identity terbesar untuk timestamp yang sama)."
                        )

            # Silver tables are a current-batch staging surface. Replacing them
            # prevents cross-batch uniqueness collisions; Gold retains UPSERT history.
            connection.execute(text("DELETE FROM silver.stg_nuclear_plants"))
            connection.execute(text("DELETE FROM silver.stg_nuclear_fleet"))
            connection.execute(text("DELETE FROM silver.stg_carbon_mix"))
            connection.execute(
                text("DELETE FROM silver.audit_dq_log WHERE batch_id = :batch_id"),
                {"batch_id": batch},
            )
            connection.execute(
                text("DELETE FROM silver.dq_quarantine_log WHERE batch_id = :batch_id"),
                {"batch_id": batch},
            )

            dimensions: dict[str, dict[str, list[bool]]] = {
                dataset: {dimension: [] for dimension in _DIMENSIONS}
                for dataset in _TABLES
            }
            quarantine: list[dict[str, Any]] = []
            clean_by_dataset: dict[str, list[dict[str, Any]]] = {dataset: [] for dataset in _TABLES}
            for dataset, rows in records.items():
                for row in rows:
                    marker = id(row)
                    failures = errors_by_record[marker]
                    for dimension in ("DQ-01", "DQ-03", "DQ-04", "DQ-05", "DQ-06"):
                        dimensions[dataset][dimension].append(dimension not in failures)
                    for rule_id, reason in failures.items():
                        quarantine.append(
                            {
                                "dataset_code": dataset,
                                "rule_id": rule_id,
                                "error_reason": reason,
                                "raw_payload": row,
                            }
                        )
                    if not failures:
                        clean_by_dataset[dataset].append(row)

            # DQ-02 compares the newest available IAEA country-detail vintage
            # with the published 377.10 GW(e) benchmark. Aggregate rows are
            # already excluded by the country standardization gate.
            valid_iaea = clean_by_dataset["DS-02"]
            iaea_years = [_record_year(row, "DS-02") for row in valid_iaea]
            iaea_years = [year for year in iaea_years if year is not None]
            reference_year = max(iaea_years) if iaea_years else None
            measured_capacity = sum(
                (_as_decimal(row.get("operational_capacity_gwe")) or Decimal(0))
                for row in valid_iaea
                if _record_year(row, "DS-02") == reference_year
            )
            deviation = (
                abs(measured_capacity - _GLOBAL_REFERENCE_GWE) / _GLOBAL_REFERENCE_GWE
                if reference_year is not None
                else Decimal(1)
            )
            dq02_pass = reference_year is not None and deviation <= _ACCURACY_TOLERANCE
            dimensions["DS-02"]["DQ-02"].append(bool(dq02_pass))

            # Build country/year imputation profiles only from validated WRI
            # records. IAEA age buckets supply a country-specific fallback.
            known_years: dict[str, list[int]] = defaultdict(list)
            for row in clean_by_dataset["DS-01"]:
                year = _as_int(row.get("commissioning_year"))
                mapping = mappings[id(row)]
                if year is not None and mapping is not None:
                    known_years[mapping.iso_alpha3].append(year)
            country_commissioning = {
                iso3: _median_int(years) for iso3, years in known_years.items()
            }
            global_commissioning = _median_int(
                [year for years in known_years.values() for year in years]
            )

            age_estimates: dict[str, list[int]] = defaultdict(list)
            for row in valid_iaea:
                mapping = mappings[id(row)]
                year = _record_year(row, "DS-02")
                operational = _as_int(row.get("operational_units")) or 0
                over30 = _as_int(row.get("units_over_30_years")) or 0
                over40 = _as_int(row.get("units_over_40_years")) or 0
                under30 = max(0, operational - over30)
                thirty_to_forty = max(0, over30 - over40)
                weighted_units = under30 + thirty_to_forty + over40
                if mapping and year and weighted_units:
                    mean_age = (under30 * 15 + thirty_to_forty * 35 + over40 * 45) / weighted_units
                    age_estimates[mapping.iso_alpha3].append(int(round(year - mean_age)))
            country_age_year: dict[str, int] = {}
            for iso3, estimates in age_estimates.items():
                country_age_year[iso3] = _median_int(estimates) or 0

            plant_rows: list[dict[str, Any]] = []
            for row in clean_by_dataset["DS-01"]:
                mapping = mappings[id(row)]
                assert mapping is not None
                vintage = _record_year(row, "DS-01")
                if vintage is None:
                    continue
                source_year = _as_int(row.get("commissioning_year"))
                imputed = source_year is None
                commissioning_year = source_year
                if imputed:
                    commissioning_year = (
                        country_commissioning.get(mapping.iso_alpha3)
                        or country_age_year.get(mapping.iso_alpha3)
                        or global_commissioning
                        or vintage - 35
                    )
                if commissioning_year is not None and commissioning_year > vintage:
                    commissioning_year = vintage - 35
                    imputed = True
                commissioning_year = commissioning_year or vintage - 35
                capacity_mw = _as_decimal(row.get("capacity_mw")) or Decimal(0)
                plant_rows.append(
                    {
                        "gppd_idnr": _text_value(row["gppd_idnr"]),
                        "country_iso3": mapping.iso_alpha3,
                        "country_name": mapping.country_name,
                        "region_name": mapping.region_name,
                        "plant_name": _text_value(row.get("name")) or _text_value(row["gppd_idnr"]),
                        "capacity_gwe": capacity_mw / Decimal(1000),
                        "commissioning_year": commissioning_year,
                        "commissioning_year_source": source_year,
                        "is_year_imputed": imputed,
                        "estimated_age_years": max(0, vintage - commissioning_year),
                        "latitude": _as_decimal(row.get("latitude")),
                        "longitude": _as_decimal(row.get("longitude")),
                        "data_vintage_year": vintage,
                        "source_batch_id": batch,
                        "source_file": row["source_file"],
                        "ingested_at": row["ingested_at"],
                    }
                )

            fleet_rows: list[dict[str, Any]] = []
            for row in clean_by_dataset["DS-02"]:
                mapping = mappings[id(row)]
                assert mapping is not None
                vintage = _record_year(row, "DS-02")
                if vintage is None:
                    continue
                fleet_rows.append(
                    {
                        "country_iso3": mapping.iso_alpha3,
                        "country_name": mapping.country_name,
                        "reactor_code": _text_value(row["reactor_code"]).upper(),
                        "vintage_year": vintage,
                        "operational_units": _as_int(row.get("operational_units")) or 0,
                        "under_construction_units": _as_int(row.get("under_construction_units")) or 0,
                        "suspended_units": _as_int(row.get("suspended_units")) or 0,
                        "operational_capacity_gwe": _as_decimal(row.get("operational_capacity_gwe")) or Decimal(0),
                        "units_over_30_years": _as_int(row.get("units_over_30_years")) or 0,
                        "units_over_40_years": _as_int(row.get("units_over_40_years")) or 0,
                        "capacity_at_risk_gwe": _as_decimal(row.get("capacity_over_40_years_gwe")) or Decimal(0),
                        "source_batch_id": batch,
                        "source_file": row["source_file"],
                        "ingested_at": row["ingested_at"],
                    }
                )

            carbon_rows: list[dict[str, Any]] = []
            for row in clean_by_dataset["DS-03"]:
                mapping = mappings[id(row)]
                assert mapping is not None
                vintage = _record_year(row, "DS-03")
                if vintage is None:
                    continue
                carbon_rows.append(
                    {
                        "country_iso3": mapping.iso_alpha3,
                        "country_name": mapping.country_name,
                        "vintage_year": vintage,
                        "nuclear_share_pct": _as_decimal(row.get("nuclear_share_pct")),
                        "fossil_share_pct": _as_decimal(row.get("fossil_share_pct")),
                        "renewable_share_pct": _as_decimal(row.get("renewable_share_pct")),
                        "total_generation_twh": _as_decimal(row.get("total_generation_twh")),
                        "carbon_intensity_gco2_kwh": _as_decimal(row.get("carbon_intensity_gco2_kwh")),
                        "source_batch_id": batch,
                        "source_file": row["source_file"],
                        "ingested_at": row["ingested_at"],
                    }
                )

            inserted_quarantine = 0
            if quarantine:
                insert_quarantine = text(
                    """INSERT INTO silver.dq_quarantine_log
                       (batch_id, dataset_code, rule_id, error_reason, raw_payload, review_status)
                       VALUES (:batch_id, :dataset_code, :rule_id, :error_reason,
                               CAST(:raw_payload AS JSONB), 'PENDING')"""
                )
                payloads = [
                    {
                        "batch_id": batch,
                        "dataset_code": item["dataset_code"],
                        "rule_id": item["rule_id"],
                        "error_reason": item["error_reason"],
                        "raw_payload": json.dumps(_json_safe(item["raw_payload"]), ensure_ascii=False, allow_nan=False),
                    }
                    for item in quarantine
                ]
                connection.execute(insert_quarantine, payloads)
                inserted_quarantine = len(payloads)

            audit_rows: list[dict[str, Any]] = []
            for dataset in _TABLES:
                for dimension in _DIMENSIONS:
                    checks = dimensions[dataset][dimension]
                    if dimension == "DQ-02" and dataset != "DS-02":
                        checks = []  # Not applicable to non-IAEA sources.
                    total = len(checks)
                    passed = sum(checks)
                    failed = total - passed
                    score = round((passed / total) * 100, 2) if total else 100.0
                    audit_rows.append(
                        {
                            "batch_id": batch,
                            "dataset_code": dataset,
                            "dq_dimension": dimension,
                            "total_records": total,
                            "passed_records": passed,
                            "failed_records": failed,
                            "score_pct": score,
                        }
                    )
            connection.execute(
                text(
                    """INSERT INTO silver.audit_dq_log
                       (batch_id, dataset_code, dq_dimension, total_records,
                        passed_records, failed_records, score_pct)
                       VALUES (:batch_id, :dataset_code, :dq_dimension, :total_records,
                               :passed_records, :failed_records, :score_pct)"""
                ),
                audit_rows,
            )

            plant_count = _insert_frame(connection, "stg_nuclear_plants", plant_rows)
            fleet_count = _insert_frame(connection, "stg_nuclear_fleet", fleet_rows)
            carbon_count = _insert_frame(connection, "stg_carbon_mix", carbon_rows)

            return {
                "batch_id": batch,
                "stg_nuclear_plants": plant_count,
                "stg_nuclear_fleet": fleet_count,
                "stg_carbon_mix": carbon_count,
                "imputed_commissioning_years": sum(bool(row["is_year_imputed"]) for row in plant_rows),
                "wri_commissioning_year_null_count": sum(
                    not _is_present(row.get("commissioning_year"))
                    for row in raw_by_dataset["DS-01"]
                ),
                "wri_commissioning_year_null_pct": round(
                    (
                        sum(not _is_present(row.get("commissioning_year")) for row in raw_by_dataset["DS-01"])
                        / len(raw_by_dataset["DS-01"])
                        * 100
                    ),
                    2,
                )
                if raw_by_dataset["DS-01"]
                else 0.0,
                "quarantined_rows": len({id(item["raw_payload"]) for item in quarantine}),
                "quarantine_events": inserted_quarantine,
                "dq_audit_rows": len(audit_rows),
                "dq02_reference_year": reference_year or 0,
                "dq02_capacity_gwe": float(measured_capacity),
                "dq02_deviation_pct": round(float(deviation * 100), 4),
                "dq02_passed": int(bool(dq02_pass)),
            }
    finally:
        if owns_engine:
            active_engine.dispose()

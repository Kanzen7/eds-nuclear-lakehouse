"""Orkestrator extract -> transform -> load -> verify untuk EDS Lakehouse."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.etl.extract_bronze import extract_bronze
from src.etl.load_gold import load_gold, verify_views
from src.etl.transform_silver import transform_silver
from src.utils.db import get_engine

PROJECT_ROOT = Path(__file__).resolve().parent
LOCAL_TZ = ZoneInfo("Asia/Bangkok")


class _JsonFormatter(logging.Formatter):
    """Format log satu-baris JSON agar mudah dicari dan dikirim ke log stack."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(LOCAL_TZ).isoformat(timespec="seconds"),
            "level": record.levelname,
            "event": getattr(record, "event", record.getMessage()),
            "message": record.getMessage(),
        }
        for key in (
            "batch_id",
            "stage",
            "status",
            "duration_seconds",
            "row_counts",
            "quarantined_rows",
            "quarantine_events",
            "view_counts",
            "started_at",
            "error_type",
        ):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def _configure_logger() -> logging.Logger:
    now = datetime.now(LOCAL_TZ)
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("eds.pipeline")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    formatter = _JsonFormatter()
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    file_handler = logging.FileHandler(
        log_dir / f"pipeline_{now:%Y%m%d}.log",
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(console)
    logger.addHandler(file_handler)
    return logger


def run_pipeline() -> dict[str, Any]:
    """Jalankan seluruh pipeline dengan satu UUID lineage untuk satu eksekusi."""
    logger = _configure_logger()
    batch_id = str(uuid4())
    start_time = datetime.now(LOCAL_TZ)
    started_perf = time.perf_counter()
    engine = None
    row_counts: dict[str, Any] = {}
    quarantined_rows = 0
    quarantine_events = 0
    try:
        logger.info(
            "Pipeline dimulai",
            extra={
                "event": "pipeline_started",
                "batch_id": batch_id,
                "status": "RUNNING",
                "started_at": start_time.isoformat(timespec="seconds"),
            },
        )
        engine = get_engine(role="data_engineer")

        extracted = extract_bronze(batch_id, engine=engine)
        row_counts["bronze"] = {
            key: value
            for key, value in extracted.items()
            if key.startswith("raw_")
        }
        logger.info(
            "Ekstraksi Bronze selesai",
            extra={
                "event": "stage_completed",
                "stage": "extract_bronze",
                "batch_id": batch_id,
                "row_counts": row_counts["bronze"],
            },
        )

        transformed = transform_silver(batch_id, engine=engine)
        row_counts["silver"] = {
            key: value
            for key, value in transformed.items()
            if key.startswith("stg_")
            or key in {
                "dq_audit_rows",
                "imputed_commissioning_years",
                "wri_commissioning_year_null_count",
                "wri_commissioning_year_null_pct",
                "dq02_deviation_pct",
                "dq02_passed",
            }
        }
        quarantined_rows = int(transformed.get("quarantined_rows", 0))
        quarantine_events = int(transformed.get("quarantine_events", 0))
        logger.info(
            "Transformasi Silver selesai",
            extra={
                "event": "stage_completed",
                "stage": "transform_silver",
                "batch_id": batch_id,
                "row_counts": row_counts["silver"],
                "quarantined_rows": quarantined_rows,
                "quarantine_events": quarantine_events,
            },
        )

        loaded = load_gold(batch_id, engine=engine)
        row_counts["gold"] = {
            key: value for key, value in loaded.items() if key.endswith("upserted")
        }
        logger.info(
            "Pemuatan Gold selesai",
            extra={
                "event": "stage_completed",
                "stage": "load_gold",
                "batch_id": batch_id,
                "row_counts": row_counts["gold"],
            },
        )

        views = verify_views(engine=engine)
        logger.info(
            "Verifikasi view selesai",
            extra={
                "event": "stage_completed",
                "stage": "verify_views",
                "batch_id": batch_id,
                "view_counts": views,
            },
        )

        duration = round(time.perf_counter() - started_perf, 3)
        result = {
            "batch_id": batch_id,
            "started_at": start_time.isoformat(timespec="seconds"),
            "duration_seconds": duration,
            "row_counts": row_counts,
            "quarantined_rows": quarantined_rows,
            "quarantine_events": quarantine_events,
            "view_counts": views,
            "status": "SUCCESS",
        }
        logger.info(
            "Pipeline selesai",
            extra={"event": "pipeline_completed", **result},
        )
        return result
    except Exception as exc:
        duration = round(time.perf_counter() - started_perf, 3)
        logger.exception(
            "Pipeline gagal",
            extra={
                "event": "pipeline_completed",
                "batch_id": batch_id,
                "started_at": start_time.isoformat(timespec="seconds"),
                "duration_seconds": duration,
                "row_counts": row_counts,
                "quarantined_rows": quarantined_rows,
                "quarantine_events": quarantine_events,
                "status": "FAILED",
                "error_type": type(exc).__name__,
            },
        )
        raise
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    run_pipeline()

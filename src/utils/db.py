"""Konfigurasi koneksi SQLAlchemy dan transaksi PostgreSQL."""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator, Literal

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine, URL

DatabaseRole = Literal["bootstrap", "data_engineer", "policy_analyst", "executive"]

_ROLE_CREDENTIALS: dict[DatabaseRole, tuple[str, str]] = {
    "bootstrap": ("DB_ADMIN_USER", "DB_ADMIN_PASSWORD"),
    "data_engineer": ("DB_USER", "DB_PASSWORD"),
    "policy_analyst": ("POLICY_ANALYST_DB_USER", "POLICY_ANALYST_DB_PASSWORD"),
    "executive": ("EXEC_DB_USER", "EXEC_DB_PASSWORD"),
}


def get_engine(
    *,
    role: DatabaseRole = "data_engineer",
    **engine_options: object,
) -> Engine:
    """Buat engine PostgreSQL dari variabel lingkungan atau berkas ``.env``.

    ``bootstrap`` memakai ``DB_ADMIN_USER``/``DB_ADMIN_PASSWORD`` untuk
    inisialisasi role dan grant. Kredensial aplikasi dipilih menurut RBAC:
    ``data_engineer`` menggunakan
    ``DB_USER``/``DB_PASSWORD``, ``policy_analyst`` menggunakan
    ``POLICY_ANALYST_DB_USER``/``POLICY_ANALYST_DB_PASSWORD``, dan
    ``executive`` menggunakan ``EXEC_DB_USER``/``EXEC_DB_PASSWORD``. Engine
    dapat digunakan ulang dan harus ditutup dengan ``dispose()`` setelah selesai.
    """
    if role not in _ROLE_CREDENTIALS:
        supported_roles = ", ".join(_ROLE_CREDENTIALS)
        raise ValueError(f"role harus salah satu dari: {supported_roles}")

    load_dotenv()

    username_key, password_key = _ROLE_CREDENTIALS[role]
    required_keys = (
        "DB_HOST",
        "DB_PORT",
        "DB_NAME",
        username_key,
        password_key,
    )
    missing_keys = [key for key in required_keys if not os.getenv(key, "").strip()]
    if missing_keys:
        keys = ", ".join(missing_keys)
        raise ValueError(f"Variabel konfigurasi database belum diisi: {keys}")

    try:
        port = int(os.environ["DB_PORT"])
    except ValueError as exc:
        raise ValueError("DB_PORT harus berupa bilangan bulat") from exc
    if not 1 <= port <= 65535:
        raise ValueError("DB_PORT harus berada pada rentang 1 sampai 65535")

    url = URL.create(
        drivername="postgresql+psycopg2",
        username=os.environ[username_key],
        password=os.environ[password_key],
        host=os.environ["DB_HOST"],
        port=port,
        database=os.environ["DB_NAME"],
    )

    options: dict[str, object] = {"pool_pre_ping": True}
    options.update(engine_options)
    return create_engine(url, **options)


@contextmanager
def transaction(
    engine: Engine | None = None,
    *,
    role: DatabaseRole = "data_engineer",
) -> Iterator[Connection]:
    """Jalankan blok dalam satu transaksi ACID PostgreSQL.

    SQLAlchemy melakukan commit jika blok selesai normal dan rollback jika
    exception keluar dari blok. Jika engine tidak diberikan, engine sementara
    dibuat untuk transaksi ini dan di-dispose setelah koneksi ditutup.
    """
    owns_engine = engine is None
    active_engine = engine if engine is not None else get_engine(role=role)
    try:
        with active_engine.begin() as connection:
            yield connection
    finally:
        if owns_engine:
            active_engine.dispose()

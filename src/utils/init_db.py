"""Inisialisasi skema, view analitik, dan role PostgreSQL EDS."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv
from psycopg2 import sql as pg_sql
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine, URL

from src.utils.db import get_engine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SQL_FILES = (
    PROJECT_ROOT / "sql" / "01_init_schemas.sql",
    PROJECT_ROOT / "sql" / "02_create_views.sql",
    PROJECT_ROOT / "sql" / "03_setup_governance.sql",
)

# Pemetaan kredensial login di .env ke group role RBAC PostgreSQL.
_LOGIN_ROLE_MAPPINGS: tuple[tuple[str, str, str], ...] = (
    ("DB_USER", "DB_PASSWORD", "role_data_engineer"),
    ("POLICY_ANALYST_DB_USER", "POLICY_ANALYST_DB_PASSWORD", "role_policy_analyst"),
    ("EXEC_DB_USER", "EXEC_DB_PASSWORD", "role_executive"),
)


def _ensure_database_exists() -> None:
    """Buat database target jika belum ada menggunakan akun bootstrap."""
    load_dotenv()
    db_name = os.getenv("DB_NAME", "").strip()
    admin_user = os.getenv("DB_ADMIN_USER", "").strip()
    admin_password = os.getenv("DB_ADMIN_PASSWORD", "").strip()
    host = os.getenv("DB_HOST", "").strip()
    port_raw = os.getenv("DB_PORT", "").strip()
    if not all((db_name, admin_user, admin_password, host, port_raw)):
        return

    admin_url = URL.create(
        drivername="postgresql+psycopg2",
        username=admin_user,
        password=admin_password,
        host=host,
        port=int(port_raw),
        database="postgres",
    )
    maintenance_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with maintenance_engine.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :db_name"),
                {"db_name": db_name},
            ).scalar()
            if not exists:
                raw_conn = connection.connection.driver_connection
                create_stmt = pg_sql.SQL("CREATE DATABASE {db}").format(
                    db=pg_sql.Identifier(db_name)
                )
                connection.exec_driver_sql(create_stmt.as_string(raw_conn))
                print(f"Database dibuat: {db_name}")
    finally:
        maintenance_engine.dispose()


def _provision_login_roles(connection: Connection) -> None:
    """Buat/sinkronkan akun LOGIN dari .env dan berikan keanggotaan group role."""
    load_dotenv()
    raw_conn = connection.connection.driver_connection
    current_user = connection.execute(text("SELECT current_user")).scalar_one()

    for user_env, password_env, group_role in _LOGIN_ROLE_MAPPINGS:
        username = os.getenv(user_env, "").strip()
        password = os.getenv(password_env, "").strip()
        if not username or not password:
            continue

        role_exists = connection.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :rolname"),
            {"rolname": username},
        ).scalar()

        if not role_exists:
            stmt = pg_sql.SQL("CREATE ROLE {user} LOGIN PASSWORD {pw}").format(
                user=pg_sql.Identifier(username),
                pw=pg_sql.Literal(password),
            )
            connection.exec_driver_sql(stmt.as_string(raw_conn))
        elif username != current_user:
            stmt = pg_sql.SQL("ALTER ROLE {user} WITH LOGIN PASSWORD {pw}").format(
                user=pg_sql.Identifier(username),
                pw=pg_sql.Literal(password),
            )
            connection.exec_driver_sql(stmt.as_string(raw_conn))

        grant_stmt = pg_sql.SQL("GRANT {group_role} TO {user}").format(
            group_role=pg_sql.Identifier(group_role),
            user=pg_sql.Identifier(username),
        )
        connection.exec_driver_sql(grant_stmt.as_string(raw_conn))


def initialize_database(engine: Engine | None = None, *, reset: bool = False) -> None:
    """Jalankan tiga skrip SQL berurutan dan provision akun LOGIN RBAC.

    Jika ``reset=True``, skema ``gold``, ``silver``, dan ``bronze`` dihapus
    (``DROP SCHEMA ... CASCADE``) terlebih dahulu dalam transaksi yang sama
    sehingga data Bronze immutable dapat dibangun ulang secara bersih dari awal.
    """
    owns_engine = engine is None
    if owns_engine:
        _ensure_database_exists()
    active_engine = engine if engine is not None else get_engine(role="bootstrap")

    try:
        missing_files = [path for path in SQL_FILES if not path.is_file()]
        if missing_files:
            missing = ", ".join(str(path) for path in missing_files)
            raise FileNotFoundError(f"Berkas SQL inisialisasi tidak ditemukan: {missing}")

        completed_files: list[Path] = []
        with active_engine.begin() as connection:
            if reset:
                connection.exec_driver_sql(
                    "DROP SCHEMA IF EXISTS gold, silver, bronze CASCADE;",
                    execution_options={"no_parameters": True},
                )
                print("Reset bersih: skema gold, silver, bronze dihapus.")
            for sql_file in SQL_FILES:
                sql_script = sql_file.read_text(encoding="utf-8-sig")
                if not sql_script.strip():
                    raise ValueError(f"Berkas SQL kosong: {sql_file}")
                # PostgreSQL RAISE messages in the DDL contain literal ``%``
                # placeholders. Prevent psycopg2 from treating SQL text as a
                # client-side parameterized query when the parameter set is empty.
                connection.exec_driver_sql(
                    sql_script,
                    execution_options={"no_parameters": True},
                )
                completed_files.append(sql_file)
            _provision_login_roles(connection)
        for sql_file in completed_files:
            print(f"Selesai: {sql_file.relative_to(PROJECT_ROOT)}")
    finally:
        if owns_engine:
            active_engine.dispose()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Inisialisasi skema, view analitik, dan role PostgreSQL EDS."
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Drop dan recreate skema gold, silver, bronze secara bersih sebelum migrasi.",
    )
    args = parser.parse_args(argv)
    initialize_database(reset=args.reset)
    print("Inisialisasi PostgreSQL EDS selesai.")


if __name__ == "__main__":
    main()

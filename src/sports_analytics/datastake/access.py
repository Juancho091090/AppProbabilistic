"""Rol de solo lectura para DataStake en la base de AppProbabilistic (Neon).

El rol ``datastake_ro`` solo puede leer el esquema ``datastake`` (vistas). No tiene acceso a
las tablas internas ni puede escribir: además de no tener permisos de escritura, sus
sesiones arrancan en modo de solo lectura y con un tiempo máximo por consulta.

La contraseña nunca está en el código: se lee de la variable de entorno
``DATASTAKE_RO_PASSWORD`` (secreto de GitHub) y no se imprime.
"""

from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.engine import Connection

ROLE = "datastake_ro"
SCHEMA = "datastake"
MIN_PASSWORD = 16


def validate_password(password: str | None) -> str:
    if not password or len(password) < MIN_PASSWORD:
        raise ValueError(f"La contraseña del rol debe tener al menos {MIN_PASSWORD} caracteres.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValueError("La contraseña del rol debe combinar letras y números.")
    return password


def _quote_literal(value: str) -> str:
    """Literal SQL seguro (CREATE/ALTER ROLE no admiten parámetros enlazados)."""
    return "'" + value.replace("'", "''") + "'"


def statements(database: str, password: str) -> list[str]:
    pwd = _quote_literal(validate_password(password))
    db = '"' + database.replace('"', '""') + '"'
    return [
        f"""DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} LOGIN;
            END IF;
        END $$""",
        # Sin NOSUPERUSER/NOCREATEDB/NOCREATEROLE: un rol nuevo ya nace sin esos atributos, y
        # en Neon el dueño de la base no es superusuario, así que no puede escribirlos.
        f"ALTER ROLE {ROLE} WITH LOGIN NOINHERIT PASSWORD {pwd}",
        f"ALTER ROLE {ROLE} SET default_transaction_read_only = on",
        f"ALTER ROLE {ROLE} SET statement_timeout = '15s'",
        f"GRANT CONNECT ON DATABASE {db} TO {ROLE}",
        f"REVOKE ALL ON SCHEMA public FROM {ROLE}",
        f"GRANT USAGE ON SCHEMA {SCHEMA} TO {ROLE}",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA {SCHEMA} TO {ROLE}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {SCHEMA} GRANT SELECT ON TABLES TO {ROLE}",
    ]


def grant_access(conn: Connection, password: str) -> list[str]:
    """Crea o actualiza el rol y sus permisos. Devuelve las vistas que podrá leer."""
    database = conn.execute(text("SELECT current_database()")).scalar_one()
    for sql in statements(database, password):
        conn.exec_driver_sql(sql)
    rows = conn.execute(
        text(
            "SELECT table_name FROM information_schema.role_table_grants "
            "WHERE grantee = :r AND table_schema = :s AND privilege_type = 'SELECT' "
            "ORDER BY table_name"
        ),
        {"r": ROLE, "s": SCHEMA},
    )
    return [r[0] for r in rows]

"""El rol de DataStake solo lee el esquema datastake: ni tablas internas ni escrituras."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from sports_analytics.datastake.access import ROLE, grant_access, validate_password
from sports_analytics.db.session import normalize_url

from .conftest import URL

PASSWORD = "prueba-solo-ci-1234567890"  # contraseña desechable de la base de pruebas


@pytest.fixture(scope="module")
def ro_engine(engine):
    with engine.begin() as conn:
        views = grant_access(conn, PASSWORD)
    assert views == [
        "informe_diario",
        "informe_futbol",
        "informe_tenis",
        "partidos",
        "partidos_equipo",
        "partidos_tenis",
    ]
    url = make_url(normalize_url(URL)).set(username=ROLE, password=PASSWORD)
    eng = create_engine(url)
    yield eng
    eng.dispose()


def test_reads_views_only(ro_engine):
    with ro_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM datastake.partidos")).scalar() >= 0
        assert c.execute(text("SHOW default_transaction_read_only")).scalar() == "on"
        with pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text("SELECT count(*) FROM public.football_matches"))


def test_cannot_write(ro_engine):
    with (
        ro_engine.connect() as c,
        pytest.raises(DBAPIError, match="read-only|permission denied"),
    ):
        c.execute(text("CREATE TABLE datastake.x (id int)"))


def test_grant_is_idempotent_and_rejects_weak_passwords(engine):
    with engine.begin() as conn:
        assert grant_access(conn, PASSWORD)  # segunda vez: sin error
    for bad in (None, "corta1", "solo-letras-sin-numeros"):
        with pytest.raises(ValueError):
            validate_password(bad)


def test_statements_avoid_superuser_only_attributes():
    # En Neon el dueño de la base no es superusuario: escribir SUPERUSER/NOSUPERUSER (y
    # CREATEDB/CREATEROLE) en ALTER ROLE falla con "permission denied to alter role".
    from sports_analytics.datastake.access import statements

    sql = " ".join(statements("db", PASSWORD)).upper()
    for attr in ("SUPERUSER", "CREATEDB", "CREATEROLE", "REPLICATION", "BYPASSRLS"):
        assert attr not in sql

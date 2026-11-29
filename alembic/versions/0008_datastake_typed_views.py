"""Vistas con columnas tipadas del archivo diario para DataStake

DataStake (Java) lee el archivo diario ya separado en columnas: una fila por partido de
fútbol y otra por partido de tenis, sin tener que interpretar JSON.

Revision ID: 0008_datastake_typed_views
Revises: 0007_datastake_feed
Create Date: 2026-11-28 20:30:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_datastake_typed_views"
down_revision: str | Sequence[str] | None = "0007_datastake_feed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _line(prefix: str, key: str) -> str:
    j = f"(f.value -> '{key}')"
    return f"""
           ({j} ->> 'modelo_si')::numeric AS {prefix}_modelo_si,
           ({j} ->> 'mercado_si')::numeric AS {prefix}_mercado_si,
           {j} ->> 'casa' AS {prefix}_casa,
           {j} ->> 'lado_modelo' AS {prefix}_lado,
           ({j} ->> 'prob_lado_modelo')::numeric AS {prefix}_prob_lado,
           COALESCE(({j} ->> 'alta')::boolean, false) AS {prefix}_alta"""


VIEWS = (
    # Se agregan columnas al final de informe_diario (CREATE OR REPLACE solo permite eso).
    """
    CREATE OR REPLACE VIEW datastake.informe_diario AS
    SELECT report_date AS fecha_informe,
           generated_at AS generado_en,
           version,
           payload::text AS contenido,
           payload::jsonb ->> 'modelo' AS modelo,
           payload::jsonb ->> 'resumen' AS resumen,
           (payload::jsonb -> 'umbrales' ->> 'alta_lineas')::numeric AS umbral_alta_lineas,
           (payload::jsonb -> 'umbrales' ->> 'favorito')::numeric AS umbral_favorito,
           jsonb_array_length(COALESCE(payload::jsonb -> 'futbol', '[]'::jsonb)) AS n_futbol,
           jsonb_array_length(COALESCE(payload::jsonb -> 'tenis', '[]'::jsonb)) AS n_tenis
    FROM datastake_feed
    """,
    f"""
    CREATE VIEW datastake.informe_futbol AS
    SELECT d.report_date AS fecha_informe,
           f.value ->> 'event_id' AS event_id,
           f.value ->> 'competicion' AS competicion,
           f.value ->> 'competicion_clave' AS competicion_clave,
           (f.value ->> 'inicio_utc')::timestamptz AS inicio_utc,
           f.value ->> 'local' AS local,
           f.value ->> 'visitante' AS visitante,
           (f.value ->> 'local_id')::integer AS local_id,
           (f.value ->> 'visitante_id')::integer AS visitante_id,
           f.value ->> 'confianza' AS confianza,
           (f.value -> 'x12' -> 'modelo' ->> 'home')::numeric AS p_local,
           (f.value -> 'x12' -> 'modelo' ->> 'draw')::numeric AS p_empate,
           (f.value -> 'x12' -> 'modelo' ->> 'away')::numeric AS p_visitante,
           (f.value -> 'x12' -> 'mercado' ->> 'home')::numeric AS m_local,
           (f.value -> 'x12' -> 'mercado' ->> 'draw')::numeric AS m_empate,
           (f.value -> 'x12' -> 'mercado' ->> 'away')::numeric AS m_visitante,
           f.value -> 'x12' ->> 'favorito_modelo' AS favorito_modelo,
           f.value -> 'x12' ->> 'favorito_mercado' AS favorito_mercado,
           (f.value -> 'goles_esperados' ->> 'home')::numeric AS goles_esp_local,
           (f.value -> 'goles_esperados' ->> 'away')::numeric AS goles_esp_visitante,
           (f.value -> 'goles_esperados' ->> 'total')::numeric AS goles_esp_total,
           {_line("g25", "goles_2_5")},
           {_line("am", "ambos_marcan")},
           (f.value ->> 'corners_esperados')::numeric AS corners_esp,
           {_line("c85", "corners_8_5")},
           COALESCE((f.value -> 'marcas' ->> 'alta_1x2')::boolean, false) AS alta_1x2,
           COALESCE((f.value -> 'marcas' ->> 'favorito_60_modelo')::boolean, false)
               AS favorito_60_modelo,
           COALESCE((f.value -> 'marcas' ->> 'favorito_60_mercado')::boolean, false)
               AS favorito_60_mercado
    FROM datastake_feed d
    CROSS JOIN LATERAL jsonb_array_elements(COALESCE(d.payload::jsonb -> 'futbol', '[]'::jsonb))
        AS f(value)
    """,
    """
    CREATE VIEW datastake.informe_tenis AS
    SELECT d.report_date AS fecha_informe,
           t.value ->> 'event_id' AS event_id,
           t.value ->> 'circuito' AS circuito,
           t.value ->> 'torneo' AS torneo,
           t.value ->> 'superficie' AS superficie,
           (t.value ->> 'inicio_utc')::timestamptz AS inicio_utc,
           t.value ->> 'jugador_a' AS jugador_a,
           t.value ->> 'jugador_b' AS jugador_b,
           (t.value -> 'modelo' ->> 'a')::numeric AS p_a,
           (t.value -> 'modelo' ->> 'b')::numeric AS p_b,
           t.value ->> 'confianza' AS confianza
    FROM datastake_feed d
    CROSS JOIN LATERAL jsonb_array_elements(COALESCE(d.payload::jsonb -> 'tenis', '[]'::jsonb))
        AS t(value)
    """,
)


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for sql in VIEWS:
        op.execute(sql)
    # Las vistas nuevas también quedan legibles para el rol de DataStake si ya existe.
    op.execute(
        """DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datastake_ro') THEN
                GRANT SELECT ON ALL TABLES IN SCHEMA datastake TO datastake_ro;
            END IF;
        END $$"""
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP VIEW IF EXISTS datastake.informe_tenis")
    op.execute("DROP VIEW IF EXISTS datastake.informe_futbol")
    op.execute("DROP VIEW datastake.informe_diario")
    op.execute(
        """
        CREATE VIEW datastake.informe_diario AS
        SELECT report_date AS fecha_informe, generated_at AS generado_en, version,
               payload::text AS contenido
        FROM datastake_feed
        """
    )

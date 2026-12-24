"""Historial de tenis para DataStake e ids de jugador en el informe

* ``datastake.partidos_tenis``: una fila por jugador y por partido terminado, vista desde
  ese jugador (cada partido aparece dos veces), con el mismo estilo que
  ``datastake.partidos_equipo``. Solo trae lo que AppProbabilistic tiene: el proveedor de
  tenis no entrega estadísticas de saque, ronda, país ni duración.
* ``datastake.informe_tenis`` suma ``jugador_a_id`` y ``jugador_b_id`` (ids del proveedor,
  los mismos de ``partidos_tenis``) para abrir el historial y el H2H desde el informe.

Revision ID: 0009_datastake_tennis_history
Revises: 0008_datastake_typed_views
Create Date: 2026-12-24 09:30:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_datastake_tennis_history"
down_revision: str | Sequence[str] | None = "0008_datastake_typed_views"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Id del proveedor como número (los ids de Tennis API son numéricos).
_PID = "CASE WHEN {a}.external_id ~ '^[0-9]+$' THEN {a}.external_id::bigint END"

PARTIDOS_TENIS = f"""
    CREATE VIEW datastake.partidos_tenis AS
    WITH base AS (
        SELECT m.id, m.external_id, m.kickoff_utc, m.tour, m.tournament, m.category,
               m.surface, m.best_of, m.winner, m.sets_a, m.sets_b, m.games_a, m.games_b,
               m.retired, m.rank_a, m.rank_b,
               {_PID.format(a="pa")} AS id_a, pa.name AS nombre_a,
               {_PID.format(a="pb")} AS id_b, pb.name AS nombre_b
        FROM tennis_matches m
        JOIN players pa ON pa.id = m.player_a_id
        JOIN players pb ON pb.id = m.player_b_id
        WHERE m.status = 'finished' AND m.winner IN ('A', 'B')
    ), lados AS (
        SELECT b.*, b.id_a AS jugador_id, b.nombre_a AS jugador, b.id_b AS rival_id,
               b.nombre_b AS rival, b.rank_a AS rk_j, b.rank_b AS rk_r,
               (b.winner = 'A') AS gano, b.sets_a AS sf, b.sets_b AS sc,
               b.games_a AS jf, b.games_b AS jc
        FROM base b
        UNION ALL
        SELECT b.*, b.id_b, b.nombre_b, b.id_a, b.nombre_a, b.rank_b, b.rank_a,
               (b.winner = 'B'), b.sets_b, b.sets_a, b.games_b, b.games_a
        FROM base b
    )
    SELECT l.external_id AS event_id,
           l.kickoff_utc AS inicio_utc,
           EXTRACT(YEAR FROM l.kickoff_utc AT TIME ZONE 'UTC')::int AS temporada,
           l.tour AS circuito,
           l.tournament AS torneo,
           NULLIF(l.category, '') AS categoria,
           l.surface AS superficie,
           l.best_of AS mejor_de,
           l.jugador_id,
           l.jugador,
           l.rival_id,
           l.rival,
           l.rk_j AS ranking_jugador,
           l.rk_r AS ranking_rival,
           CASE WHEN l.gano THEN 'G' ELSE 'P' END AS resultado,
           l.sf AS sets_favor,
           l.sc AS sets_contra,
           l.jf AS juegos_favor,
           l.jc AS juegos_contra,
           l.jf + l.jc AS juegos_total,
           l.retired AS incompleto
    FROM lados l
"""

INFORME_TENIS = """
    CREATE OR REPLACE VIEW datastake.informe_tenis AS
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
           t.value ->> 'confianza' AS confianza,
           (t.value ->> 'jugador_a_id')::bigint AS jugador_a_id,
           (t.value ->> 'jugador_b_id')::bigint AS jugador_b_id
    FROM datastake_feed d
    CROSS JOIN LATERAL jsonb_array_elements(COALESCE(d.payload::jsonb -> 'tenis', '[]'::jsonb))
        AS t(value)
"""

INFORME_TENIS_0008 = """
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
"""

GRANT_RO = """DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datastake_ro') THEN
        GRANT SELECT ON ALL TABLES IN SCHEMA datastake TO datastake_ro;
    END IF;
END $$"""


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(PARTIDOS_TENIS)
    op.execute(INFORME_TENIS)
    op.execute(GRANT_RO)


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP VIEW IF EXISTS datastake.partidos_tenis")
    op.execute("DROP VIEW IF EXISTS datastake.informe_tenis")
    op.execute(INFORME_TENIS_0008)
    op.execute(GRANT_RO)

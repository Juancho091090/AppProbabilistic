"""Archivo diario para DataStake y vistas de solo lectura (esquema datastake)

La app DataStake (Spring Boot) lee estas vistas con el rol ``datastake_ro``, que solo tiene
SELECT sobre el esquema ``datastake``. Las vistas son el contrato: las tablas internas pueden
cambiar sin romper DataStake mientras las vistas mantengan sus columnas.

Revision ID: 0007_datastake_feed
Revises: 0006_market_lines
Create Date: 2026-11-28 19:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_datastake_feed"
down_revision: str | Sequence[str] | None = "0006_market_lines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEWS = (
    # Un archivo por fecha de informe (el más reciente de ese día).
    """
    CREATE VIEW datastake.informe_diario AS
    SELECT report_date AS fecha_informe,
           generated_at AS generado_en,
           version,
           payload::text AS contenido
    FROM datastake_feed
    """,
    # Todos los partidos de fútbol (próximos y jugados), con su estado y marcador.
    """
    CREATE VIEW datastake.partidos AS
    SELECT m.external_id AS event_id,
           c.key AS competicion_clave,
           c.name AS competicion,
           m.season AS temporada,
           m.kickoff_utc,
           m.home_team_id AS local_id,
           th.name AS local,
           m.away_team_id AS visitante_id,
           ta.name AS visitante,
           m.status AS estado,
           m.home_goals AS goles_local,
           m.away_goals AS goles_visitante
    FROM football_matches m
    JOIN competitions c ON c.id = m.competition_id
    JOIN teams th ON th.id = m.home_team_id
    JOIN teams ta ON ta.id = m.away_team_id
    """,
    # Partidos terminados desde el punto de vista de cada equipo (una fila por equipo),
    # con goles, córners, tiros y xG a favor y en contra. Base de "los últimos 10".
    """
    CREATE VIEW datastake.partidos_equipo AS
    WITH base AS (
        SELECT m.id, m.external_id, m.kickoff_utc, m.season, c.key AS ckey, c.name AS cname,
               m.home_team_id, m.away_team_id, m.home_goals, m.away_goals,
               s.home_corners, s.away_corners, s.home_shots_on_target, s.away_shots_on_target,
               s.home_xg, s.away_xg,
               (s.match_id IS NOT NULL AND s.available
                AND s.home_corners IS NOT NULL AND s.away_corners IS NOT NULL) AS con_corners
        FROM football_matches m
        JOIN competitions c ON c.id = m.competition_id
        LEFT JOIN football_statistics s ON s.match_id = m.id
        WHERE m.status = 'finished' AND m.home_goals IS NOT NULL AND m.away_goals IS NOT NULL
    ), lados AS (
        SELECT b.*, b.home_team_id AS equipo_id, b.away_team_id AS rival_id, 'L' AS condicion,
               b.home_goals AS gf, b.away_goals AS gc,
               b.home_corners AS cf, b.away_corners AS cc,
               b.home_shots_on_target AS taf, b.away_shots_on_target AS tac,
               b.home_xg AS xgf, b.away_xg AS xgc
        FROM base b
        UNION ALL
        SELECT b.*, b.away_team_id, b.home_team_id, 'V',
               b.away_goals, b.home_goals,
               b.away_corners, b.home_corners,
               b.away_shots_on_target, b.home_shots_on_target,
               b.away_xg, b.home_xg
        FROM base b
    )
    SELECT l.external_id AS event_id,
           l.kickoff_utc,
           l.season AS temporada,
           l.ckey AS competicion_clave,
           l.cname AS competicion,
           l.equipo_id,
           te.name AS equipo,
           l.rival_id,
           tr.name AS rival,
           l.condicion,
           l.gf AS goles_favor,
           l.gc AS goles_contra,
           CASE WHEN l.gf > l.gc THEN 'G' WHEN l.gf = l.gc THEN 'E' ELSE 'P' END AS resultado,
           l.gf + l.gc AS goles_total,
           (l.gf > 0 AND l.gc > 0) AS ambos_marcan,
           CASE WHEN l.con_corners THEN l.cf END AS corners_favor,
           CASE WHEN l.con_corners THEN l.cc END AS corners_contra,
           CASE WHEN l.con_corners THEN l.cf + l.cc END AS corners_total,
           l.taf AS tiros_arco_favor,
           l.tac AS tiros_arco_contra,
           l.xgf AS xg_favor,
           l.xgc AS xg_contra
    FROM lados l
    JOIN teams te ON te.id = l.equipo_id
    JOIN teams tr ON tr.id = l.rival_id
    """,
)


def upgrade() -> None:
    op.create_table(
        "datastake_feed",
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("report_date"),
    )
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("CREATE SCHEMA IF NOT EXISTS datastake")
    for sql in VIEWS:
        op.execute(sql)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP SCHEMA IF EXISTS datastake CASCADE")
    op.drop_table("datastake_feed")

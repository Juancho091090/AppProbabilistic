"""Archivo diario para DataStake (la app Spring Boot del usuario).

Un documento JSON por fecha de informe con lo mismo que el informe diario, en forma de datos:
probabilidades del modelo, probabilidad del mercado sin margen y las marcas que DataStake
usa para sus módulos. Todas las cifras salen de aquí (Python); DataStake solo las muestra.

Marcas (umbrales en ``models.yaml → datastake``):
* ``alta_1x2``: el pronóstico 1X2 tiene confianza Alta (la misma regla del informe).
* ``alta`` por mercado de línea (goles, córners, ambos marcan): el lado al que el modelo
  da ``alta_lineas`` o más.
* ``favorito_60``: el favorito del 1X2 tiene ``favorito`` o más según el modelo o según el
  mercado sin margen (casa de referencia, margen quitado de forma proporcional).

Cuando un partido tiene dos o más mercados de confianza alta, ``combinaciones`` trae la
probabilidad de que se cumplan juntos (``datastake/combinations.py``).

Se guarda en la tabla ``datastake_feed`` (una fila por fecha) y se lee desde la vista
``datastake.informe_diario``. Solo analítica: no contiene recomendaciones.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sports_analytics.datastake.combinations import match_combinations
from sports_analytics.db.models import DatastakeFeed, FootballMatchRow
from sports_analytics.market.odds import LineQuote, devig
from sports_analytics.models.outputs import MatchForecast
from sports_analytics.paper.registry import reference_line_quote, reference_quote
from sports_analytics.reporting.payload import DailyReportPayload

FEED_VERSION = 1
OUTCOMES = ("home", "draw", "away")
GOAL_LINE, CORNER_LINE = "2.5", "8.5"
DEFAULTS = {"alta_lineas": 0.65, "favorito": 0.60}


def _r(x: float | None, nd: int = 4) -> float | None:
    return None if x is None else round(float(x), nd)


def _line_block(
    p_yes: float | None,
    quotes: Sequence[LineQuote],
    market: str,
    line: str,
    preferred: Sequence[int],
    threshold: float,
) -> dict[str, Any] | None:
    """Un mercado de dos lados: probabilidad del modelo, del mercado y si es de confianza alta."""
    if p_yes is None:
        return None
    q = reference_line_quote(quotes, market, line, preferred)
    fair = devig(q.prices) if q else None
    side = "si" if p_yes >= 0.5 else "no"
    p_side = p_yes if side == "si" else 1 - p_yes
    return {
        "linea": line or None,
        "modelo_si": _r(p_yes),
        "mercado_si": _r(fair[0]) if fair else None,
        "casa": q.bookmaker_name if q else None,
        "lado_modelo": side,
        "prob_lado_modelo": _r(p_side),
        "alta": p_side >= threshold,
    }


def football_entry(
    f: MatchForecast,
    team_ids: Mapping[str, tuple[int, int]],
    fair_1x2: Mapping[str, tuple[float, float, float]],
    line_quotes: Mapping[str, Sequence[LineQuote]],
    preferred: Sequence[int],
    thresholds: Mapping[str, float],
) -> dict[str, Any]:
    p = f.markets["1x2"]
    model = [float(p[o]) for o in OUTCOMES]
    fav_model = max(range(3), key=lambda i: model[i])
    fair = fair_1x2.get(f.event_id)
    fav_market = max(range(3), key=lambda i: fair[i]) if fair else None
    fav_t = thresholds["favorito"]
    goals = f.markets.get("goals") or {}
    corners = f.markets.get("corners") or {}
    gl = (goals.get("goal_lines") or {}).get(GOAL_LINE)
    cl = (corners.get("lines") or {}).get(CORNER_LINE)
    lq = line_quotes.get(f.event_id, [])
    ids = team_ids.get(f.event_id)
    entry = {
        "event_id": f.event_id,
        "competicion": f.competition,
        "competicion_clave": f.competition_key,
        "inicio_utc": f.kickoff_utc.isoformat(),
        "local": f.home_or_a,
        "visitante": f.away_or_b,
        "local_id": ids[0] if ids else None,
        "visitante_id": ids[1] if ids else None,
        "confianza": f.confidence,
        "x12": {
            "modelo": dict(zip(OUTCOMES, map(_r, model), strict=True)),
            "mercado": dict(zip(OUTCOMES, map(_r, fair), strict=True)) if fair else None,
            "favorito_modelo": OUTCOMES[fav_model],
            "favorito_mercado": OUTCOMES[fav_market] if fav_market is not None else None,
        },
        "goles_esperados": {k: _r(v, 2) for k, v in (goals.get("expected_goals") or {}).items()},
        "goles_2_5": _line_block(
            float(gl["over"]) if gl else None,
            lq,
            "goals_total",
            GOAL_LINE,
            preferred,
            thresholds["alta_lineas"],
        ),
        "ambos_marcan": _line_block(
            float(goals["btts"]) if goals.get("btts") is not None else None,
            lq,
            "btts",
            "",
            preferred,
            thresholds["alta_lineas"],
        ),
        "corners_esperados": _r((corners.get("expected") or {}).get("total"), 2),
        "corners_8_5": _line_block(
            float(cl["over"]) if cl else None,
            lq,
            "corners_total",
            CORNER_LINE,
            preferred,
            thresholds["alta_lineas"],
        ),
        "marcas": {
            "alta_1x2": f.confidence == "high",
            "favorito_60_modelo": model[fav_model] >= fav_t,
            "favorito_60_mercado": bool(fair) and max(fair) >= fav_t,
        },
    }
    lam = f.context.get("lambda") or {}
    entry["combinaciones"] = match_combinations(
        entry, lam.get("home"), lam.get("away"), f.context.get("dixon_coles_rho")
    )
    return entry


def _player_id(value: Any) -> int | None:
    """Id del proveedor de tenis como entero (el mismo de ``datastake.partidos_tenis``)."""
    text_value = str(value) if value is not None else ""
    return int(text_value) if text_value.isdigit() else None


def tennis_entry(f: MatchForecast) -> dict[str, Any]:
    w = f.markets["winner"]
    ids = f.context.get("player_ids") or {}
    return {
        "event_id": f.event_id,
        "circuito": f.context.get("tour"),
        "torneo": f.competition,
        "superficie": f.context.get("surface"),
        "inicio_utc": f.kickoff_utc.isoformat(),
        "jugador_a": f.home_or_a,
        "jugador_b": f.away_or_b,
        "jugador_a_id": _player_id(ids.get("A")),
        "jugador_b_id": _player_id(ids.get("B")),
        "modelo": {"a": _r(w["A"]), "b": _r(w["B"])},
        "confianza": f.confidence,
    }


def team_ids_for(session: Session, event_ids: Iterable[str]) -> dict[str, tuple[int, int]]:
    rows = session.execute(
        select(
            FootballMatchRow.external_id,
            FootballMatchRow.home_team_id,
            FootballMatchRow.away_team_id,
        ).where(FootballMatchRow.external_id.in_(list(event_ids)))
    )
    return {ext: (h, a) for ext, h, a in rows}


def build_feed(
    payload: DailyReportPayload,
    *,
    team_ids: Mapping[str, tuple[int, int]],
    quotes_1x2: Mapping[str, Sequence[Any]],
    line_quotes: Mapping[str, Sequence[LineQuote]],
    preferred: Sequence[int],
    thresholds: Mapping[str, float] | None = None,
    summary: str | None = None,
    markdown: str | None = None,
    model_version: str = "",
) -> dict[str, Any]:
    th = {**DEFAULTS, **(thresholds or {})}
    fair_1x2: dict[str, tuple[float, float, float]] = {}
    for event_id, qs in quotes_1x2.items():
        q = reference_quote(qs, preferred)
        if q is not None:
            fair_1x2[event_id] = tuple(devig(q.prices))
    football = [
        football_entry(f, team_ids, fair_1x2, line_quotes, preferred, th)
        for s in payload.football
        for f in s.forecasts
    ]
    football.sort(key=lambda x: (x["inicio_utc"], x["competicion"]))
    tennis = [tennis_entry(f) for items in payload.tennis.values() for f in items]
    tennis.sort(key=lambda x: x["inicio_utc"])
    return {
        "version": FEED_VERSION,
        "fecha_informe": payload.report_date.isoformat(),
        "generado_en": payload.generated_at.isoformat(),
        "zona_horaria": payload.timezone,
        "modelo": model_version,
        "umbrales": {"alta_1x2": "confianza Alta del modelo", **th},
        "resumen": summary,
        "futbol": football,
        "tenis": tennis,
        "omitidos": list(payload.skipped),
        "avisos": list(payload.data_issues),
        "informe_markdown": markdown,
    }


def save_feed(
    session: Session, report_date: date, feed: dict[str, Any], generated_at: datetime, run_id
) -> None:
    row = session.get(DatastakeFeed, report_date)
    if row is None:
        row = DatastakeFeed(report_date=report_date)
        session.add(row)
    row.generated_at = generated_at
    row.run_id = run_id
    row.version = FEED_VERSION
    row.payload = feed

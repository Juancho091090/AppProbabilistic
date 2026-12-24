"""Archivo diario de DataStake: marcas de confianza alta y favorito con 60 % o más."""

from datetime import UTC, date, datetime

from sports_analytics.datastake.feed import build_feed, football_entry
from sports_analytics.market.odds import LineQuote, OddsQuote
from sports_analytics.models.outputs import MatchForecast
from sports_analytics.reporting.payload import CompetitionSection, DailyReportPayload

NOW = datetime(2026, 11, 28, 23, 50, tzinfo=UTC)


def _forecast(event_id="e1", p=(0.62, 0.22, 0.16), conf="high", over25=0.70, btts=0.45, c85=0.55):
    return MatchForecast(
        sport="football",
        competition="Premier League",
        competition_key="eng_premier_league",
        event_id=event_id,
        kickoff_utc=datetime(2026, 11, 29, 15, 0, tzinfo=UTC),
        home_or_a="Local FC",
        away_or_b="Visita FC",
        model_version="ensemble_v1",
        generated_at=NOW,
        as_of=NOW,
        markets={
            "1x2": dict(zip(("home", "draw", "away"), p, strict=True)),
            "goals": {
                "expected_goals": {"home": 1.71, "away": 0.94, "total": 2.65},
                "goal_lines": {"2.5": {"over": over25, "under": 1 - over25}},
                "btts": btts,
            },
            "corners": {"expected": {"total": 9.4}, "lines": {"8.5": {"over": c85}}},
        },
        per_model={},
        confidence=conf,
        confidence_score=0.8,
    )


def test_entry_flags_and_market_lines():
    f = _forecast()
    lq = [
        LineQuote(4, "Pinnacle", "goals_total", "2.5", 1.55, 2.55),
        LineQuote(8, "Bet365", "btts", "", 1.80, 1.95),
    ]
    th = {"alta_lineas": 0.65, "favorito": 0.60}
    x = football_entry(f, {"e1": (10, 20)}, {"e1": (0.58, 0.25, 0.17)}, {"e1": lq}, [4], th)
    assert (x["local_id"], x["visitante_id"]) == (10, 20)
    assert x["marcas"] == {
        "alta_1x2": True,
        "favorito_60_modelo": True,
        "favorito_60_mercado": False,  # mercado 58 %
    }
    g = x["goles_2_5"]
    assert g["lado_modelo"] == "si" and g["alta"] and g["casa"] == "Pinnacle"
    assert abs(g["mercado_si"] - (1 / 1.55) / (1 / 1.55 + 1 / 2.55)) < 1e-4
    # Ambos marcan: el modelo da 45 % al sí -> lado "no" con 55 %, no llega a 65 %
    b = x["ambos_marcan"]
    assert b["lado_modelo"] == "no" and b["prob_lado_modelo"] == 0.55 and not b["alta"]
    assert x["corners_8_5"]["mercado_si"] is None and not x["corners_8_5"]["alta"]


def test_build_feed_uses_reference_bookmaker_and_sorts():
    early = _forecast("e2", p=(0.30, 0.30, 0.40), conf="low")
    early = early.model_copy(update={"kickoff_utc": datetime(2026, 11, 29, 12, 0, tzinfo=UTC)})
    payload = DailyReportPayload(
        report_date=date(2026, 11, 29),
        generated_at=NOW,
        timezone="America/Bogota",
        football=[
            CompetitionSection(
                key="eng_premier_league", name="Premier League", forecasts=[_forecast(), early]
            )
        ],
    )
    quotes = {
        "e1": [OddsQuote(8, "Bet365", 1.50, 4.0, 6.0), OddsQuote(4, "Pinnacle", 1.55, 4.2, 6.5)]
    }
    doc = build_feed(
        payload, team_ids={}, quotes_1x2=quotes, line_quotes={}, preferred=[4], summary="Hola"
    )
    assert [x["event_id"] for x in doc["futbol"]] == ["e2", "e1"]
    e1 = doc["futbol"][1]
    assert e1["x12"]["favorito_mercado"] == "home" and e1["marcas"]["favorito_60_mercado"]
    assert doc["futbol"][0]["x12"]["mercado"] is None and doc["resumen"] == "Hola"
    assert doc["version"] == 1 and doc["fecha_informe"] == "2026-11-29"


def test_combinations_travel_in_the_daily_file():
    f = _forecast().model_copy(
        update={"context": {"lambda": {"home": 1.71, "away": 0.94}, "dixon_coles_rho": -0.1}}
    )
    th = {"alta_lineas": 0.65, "favorito": 0.60}
    x = football_entry(f, {}, {"e1": (0.58, 0.25, 0.17)}, {}, [4], th)
    (c,) = x["combinaciones"]
    assert c["mercados"] == ["1x2", "goles"] and c["prob_mercado"] is None
    # Sin las λ del pronóstico no se inventa nada
    assert football_entry(_forecast(), {}, {}, {}, [4], th)["combinaciones"] == []


def test_tennis_entry_carries_provider_player_ids():
    from sports_analytics.datastake.feed import tennis_entry

    f = MatchForecast(
        sport="tennis",
        competition="ATP · Doha",
        competition_key="atp",
        event_id="atp-123",
        kickoff_utc=datetime(2026, 11, 29, 9, 0, tzinfo=UTC),
        home_or_a="Jugador A",
        away_or_b="Jugador B",
        model_version="ensemble_v1",
        generated_at=NOW,
        as_of=NOW,
        markets={"winner": {"A": 0.61, "B": 0.39}},
        per_model={},
        confidence="medium",
        confidence_score=0.5,
        context={"tour": "ATP", "surface": "hard", "player_ids": {"A": "5992", "B": "x-1"}},
    )
    e = tennis_entry(f)
    assert e["jugador_a_id"] == 5992
    assert e["jugador_b_id"] is None  # id no numérico: no se inventa
    assert (e["jugador_a"], e["modelo"]["a"]) == ("Jugador A", 0.61)

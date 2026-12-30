"""Descanso y carga de partidos: cálculo, ausencia de leakage y recuperación del efecto."""

from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from sports_analytics.data.schemas import FootballMatch, MatchStatus
from sports_analytics.evaluation.ab import (
    paired_difference,
    rest_segments,
    run_ab,
    to_markdown,
    with_overrides,
)
from sports_analytics.features.rest import RestCalendar
from sports_analytics.models.football.poisson import PoissonGoalsModel
from sports_analytics.models.football.predictor import FootballPredictor
from sports_analytics.models.football.rest import RestGoalsEffect
from tests.synthetic import START, football_league

CFG = {"window_days": 14, "max_rest_days": 10}
BOTH = {"football.rest.logistic": True, "football.rest.goals": True}


@pytest.fixture
def recency(app_config):
    return app_config.models.recency


def _m(i, home, away, day, hg=1, ag=0, status=MatchStatus.FINISHED):
    done = status == MatchStatus.FINISHED
    return FootballMatch(
        match_id=str(i),
        competition_key="test_league",
        home_team=home,
        away_team=away,
        kickoff_utc=START + timedelta(days=day),
        status=status,
        home_goals=hg if done else None,
        away_goals=ag if done else None,
    )


def test_rest_days_and_load():
    ms = [_m(1, "A", "B", 0), _m(2, "C", "A", 10), _m(3, "A", "D", 13), _m(4, "A", "B", 16)]
    cal = RestCalendar.build(ms, START + timedelta(days=16), CFG)
    now = START + timedelta(days=16)
    a = cal.team("A", now)
    assert a.days == pytest.approx(3) and a.matches == 2  # el del día 0 queda fuera de la ventana
    b = cal.team("B", now)
    assert b.days == pytest.approx(16) and b.matches == 0
    assert cal.team("nuevo", now).days is None
    assert cal.features("A", "B", now) == pytest.approx([3, 10, 2, 0])  # tope de 10 días
    # El propio partido y los posteriores no cuentan
    assert cal.team("A", START).days is None


def test_calendar_ignores_postponed_and_stale_matches():
    ms = [
        _m(1, "A", "B", 0),
        _m(2, "A", "B", 4, status=MatchStatus.POSTPONED),
        _m(3, "A", "B", 5, status=MatchStatus.SCHEDULED),  # nunca se actualizó
        _m(4, "A", "B", 9, status=MatchStatus.SCHEDULED),  # programado antes del evaluado
    ]
    cal = RestCalendar.build(ms, START + timedelta(days=8), CFG)
    assert cal.team("A", START + timedelta(days=12)).days == pytest.approx(3)
    assert cal.team("A", START + timedelta(days=9)).days == pytest.approx(9)


def test_disabled_by_default_and_enabled_changes_prediction(app_config):
    matches, _ = football_league(n_teams=12, rounds=3)
    as_of = matches[-1].kickoff_utc + timedelta(hours=1)
    up = _m("u", "Team00", "Team01", 0, status=MatchStatus.SCHEDULED).model_copy(
        update={"kickoff_utc": as_of + timedelta(hours=5)}
    )

    def predict(overrides, history=matches):
        m = with_overrides(app_config, overrides).models
        return (
            FootballPredictor(m.football, m.recency, m.confidence)
            .fit(history, as_of)
            .predict(up, "T")
        )

    off, on = (
        predict({"football.rest.goals": False, "football.rest.logistic": False}),
        predict(BOTH),
    )
    assert off.context["rest"]["home"]["matches"] > 0 and off.context["rest_coefficients"] is None
    assert on.markets["1x2"] != off.markets["1x2"]
    assert sum(on.markets["1x2"].values()) == pytest.approx(1)
    assert on.per_model["elo"] == off.per_model["elo"]
    # "Sin ajuste" coincide con apagar de verdad el ajuste de goles
    assert off.context["without_rest_1x2"] is None
    goals_only = predict({**BOTH, "football.rest.logistic": False})
    assert goals_only.context["without_rest_1x2"] == pytest.approx(off.markets["1x2"], abs=1e-12)
    # Sin leakage: ni resultados ni fechas posteriores al partido cambian la predicción
    future = [_m(f"f{i}", "Team00", "Team01", 0, 9, 0) for i in range(20)]
    future = [
        f.model_copy(update={"kickoff_utc": up.kickoff_utc + timedelta(hours=i)})
        for i, f in enumerate(future)
    ]
    again = predict(BOTH, matches + future)
    assert again.markets["1x2"] == pytest.approx(on.markets["1x2"], abs=1e-12)
    # Entre as_of y el partido se usa la fecha, pero nunca el resultado
    between = _m("b", "Team00", "Team05", 0, 9, 0).model_copy(
        update={"kickoff_utc": as_of + timedelta(hours=1)}
    )
    other = between.model_copy(update={"home_goals": 0, "away_goals": 9})
    p1, p2 = (predict(BOTH, [*matches, b]).markets["1x2"] for b in (between, other))
    assert p1 == pytest.approx(p2, abs=1e-12)


def test_goals_effect_recovers_known_fatigue(recency):
    """Simula que cada día de descanso extra da un 6 % más de goles; el ajuste lo recupera."""
    rng = np.random.default_rng(3)
    ms, last = [], {}
    teams = [f"T{i:02d}" for i in range(20)]
    day = 0.0
    for _ in range(400):
        order = rng.permutation(teams)
        for h, a in zip(order[::2], order[1::2], strict=True):
            if rng.random() < 0.4:  # calendario irregular: descansos variados
                continue
            rest = [min(day - last.get(t, -10), 10) for t in (h, a)]
            lam = 1.4 * np.exp(0.06 * (rest[0] - 5))
            mu = 1.1 * np.exp(0.06 * (rest[1] - 5))
            ms.append(_m(len(ms), h, a, day, int(rng.poisson(lam)), int(rng.poisson(mu))))
            last[h] = last[a] = day
        day += float(rng.choice([2, 3, 4]))
    as_of = ms[-1].kickoff_utc + timedelta(days=1)
    rec = {**recency, "half_life_days": {"football": 1e6}}
    pois = PoissonGoalsModel().fit(ms, as_of, rec)
    eff = RestGoalsEffect().fit(ms, as_of, pois, RestCalendar.build(ms, as_of, CFG), rec)
    c = eff.coefficients()
    assert c["own_rest_days"] == pytest.approx(0.06, abs=0.02)
    assert abs(c["rival_rest_days"]) < 0.02
    tired, fresh = eff.factors([3, 10, 4, 1]), eff.factors([10, 3, 1, 4])
    assert tired[0] < tired[1] and fresh[0] > fresh[1]


def test_few_matches_means_no_effect(recency):
    ms = [_m(i, "A", "B", i) for i in range(20)]
    as_of = START + timedelta(days=30)
    pois = PoissonGoalsModel().fit(ms, as_of, recency)
    eff = RestGoalsEffect().fit(ms, as_of, pois, RestCalendar.build(ms, as_of, CFG), recency)
    assert eff.factors([3, 10, 4, 1]) == (1.0, 1.0)


def test_paired_difference_and_segments():
    def row(p, y, month, home_days, away_days):
        return {
            "p": p,
            "y": y,
            "kickoff": START.replace(month=month, day=20),
            "rest": {
                "home": {"days": home_days, "matches": 4},
                "away": {"days": away_days, "matches": 1},
            },
        }

    base = [row([0.6, 0.2, 0.2], 0, 12, 3, 7), row([0.2, 0.2, 0.6], 0, 10, 3, 7)]
    good = [{**r, "p": [0.8, 0.1, 0.1]} for r in base]
    d = paired_difference(good, base)
    assert d["rps"]["diff"] < 0 and d["logloss"]["diff"] < 0
    assert paired_difference(base, base)["rps"] == {"diff": 0, "low": 0, "high": 0}
    seg = {s["segment"]: s for s in rest_segments({"actual": base, "v": good})}
    assert seg["Todos"]["n"] == 2 and seg["Todos"]["fav_real"] == 0.5
    # El favorito cansado es el local del primero; en el segundo el favorito es el visitante
    assert seg["Solo el favorito con < 4 días"]["n"] == 1
    assert seg["Solo el rival con < 4 días"]["n"] == 1
    assert seg["Fin de año (15-dic a 10-ene)"]["n"] == 1
    with pytest.raises(ValueError):
        paired_difference(good[:1], base)


def test_ab_reports_rest(app_config):
    matches, _ = football_league(n_teams=12, rounds=4)
    start = (START + timedelta(days=70)).date()
    end = matches[-1].kickoff_utc.date()
    variants = {"actual": {}, "descanso": BOTH}
    res = run_ab(matches, app_config, variants, start, end, ZoneInfo("America/Bogota"), 14, {})
    assert res["actual"]["n"] == res["descanso"]["n"] > 0
    assert set(res["descanso"]["vs_base"]) == {"rps", "logloss"}
    md = to_markdown(res, start, end)
    assert "Diferencia con actual" in md and "Favoritos por descanso y carga" in md
    assert "own_rest_days" in md

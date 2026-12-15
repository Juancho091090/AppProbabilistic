"""Probabilidad conjunta de los mercados de confianza alta de un mismo partido."""

import numpy as np
import pytest

from sports_analytics.datastake.combinations import (
    NOTE_NO_PRICE,
    NOTE_UNDER,
    _masks,
    fit_matrix,
    match_combinations,
)
from sports_analytics.models.football.dixon_coles import dixon_coles_matrix

LAM, MU, RHO = 1.16, 2.30, -0.10


def _line(model, market, high):
    side = "si" if model >= 0.5 else "no"
    return {"modelo_si": model, "mercado_si": market, "lado_modelo": side, "alta": high}


def _entry(**over):
    e = {
        "x12": {
            "modelo": {"home": 0.0884, "draw": 0.1604, "away": 0.7512},
            "mercado": {"home": 0.1343, "draw": 0.1577, "away": 0.7080},
            "favorito_modelo": "away",
        },
        "goles_2_5": _line(0.6708, 0.6611, True),
        "ambos_marcan": _line(0.5500, 0.5628, False),
        "corners_8_5": _line(0.7081, 0.7031, True),
        "marcas": {"alta_1x2": True},
    }
    return {**e, **over}


def _by_markets(combos):
    return {tuple(c["mercados"]): c for c in combos}


def test_fitted_matrix_keeps_report_totals():
    m = fit_matrix(dixon_coles_matrix(LAM, MU, RHO), (0.09, 0.16, 0.75), 0.67, 0.55)
    masks = _masks(m.shape[0])
    assert m.sum() == pytest.approx(1)
    assert m[masks["1x2", "away"]].sum() == pytest.approx(0.75, abs=1e-5)
    assert m[masks["goles", "si"]].sum() == pytest.approx(0.67, abs=1e-5)
    assert m[masks["btts", "si"]].sum() == pytest.approx(0.55, abs=1e-5)


def test_incompatible_totals_return_none():
    # Ambos marcan 95 % con un 1X2 casi sin empates y menos de 2.5 seguro: imposible
    matrix = dixon_coles_matrix(LAM, MU, RHO)
    assert fit_matrix(matrix, (0.5, 0.0001, 0.4999), 0.01, 0.95) is None


def test_pairs_and_trio_of_high_markets():
    combos = _by_markets(match_combinations(_entry(), LAM, MU, RHO))
    assert set(combos) == {
        ("1x2", "goles"),
        ("1x2", "corners"),
        ("goles", "corners"),
        ("1x2", "goles", "corners"),
    }
    pair = combos["1x2", "goles"]
    # Favorito claro y más de 2.5 van de la mano: más que el producto, menos que cada uno
    assert pair["producto"] < pair["prob"] < min(pair["por_separado"])
    assert pair["prob"] == pytest.approx((pair["prob_modelo"] + pair["prob_mercado"]) / 2, abs=1e-4)
    assert pair["cuota_justa"] == pytest.approx(1 / pair["prob"], abs=0.01)
    a, b = pair["por_separado"]
    assert pair["si_se_cumple_el_otro"] == pytest.approx(
        [pair["prob"] / b, pair["prob"] / a], abs=1e-3
    )
    # Córners: independientes dentro de cada fuente
    assert combos["1x2", "corners"]["prob_modelo"] == pytest.approx(0.7512 * 0.7081, abs=1e-4)
    trio = combos["1x2", "goles", "corners"]
    assert trio["prob"] < pair["prob"] and trio["si_se_cumple_el_otro"] is None


def test_btts_and_under_are_negatively_related():
    e = _entry(
        goles_2_5=_line(0.30, 0.35, True),
        ambos_marcan=_line(0.66, 0.60, True),
        marcas={"alta_1x2": False},
        corners_8_5=None,
    )
    e["x12"] = {**e["x12"], "modelo": {"home": 0.33, "draw": 0.34, "away": 0.33}, "mercado": None}
    for c in match_combinations(e, 1.2, 1.2, RHO):
        assert c["prob"] < c["producto"] and NOTE_UNDER in c["aviso"]


def test_missing_price_uses_only_the_model():
    e = _entry(corners_8_5=_line(0.7081, None, True))
    c = _by_markets(match_combinations(e, LAM, MU, RHO))
    assert c["1x2", "corners"]["prob_mercado"] is None
    assert c["1x2", "corners"]["prob"] == c["1x2", "corners"]["prob_modelo"]
    assert c["1x2", "corners"]["por_separado"] == [0.7512, 0.7081]
    assert c["1x2", "corners"]["aviso"] == NOTE_NO_PRICE
    assert c["1x2", "goles"]["prob_mercado"] is not None and c["1x2", "goles"]["aviso"] is None


def test_single_market_or_missing_goal_model_gives_nothing():
    assert match_combinations(_entry(), None, None, RHO) == []
    e = _entry(goles_2_5=_line(0.60, 0.6, False), corners_8_5=None)
    assert match_combinations(e, LAM, MU, RHO) == []


def test_probabilities_never_exceed_each_market():
    rng = np.random.default_rng(7)
    for _ in range(40):
        lam, mu = rng.uniform(0.6, 3.0, 2)
        m = dixon_coles_matrix(lam, mu, RHO)
        masks = _masks(m.shape[0])
        p3 = {o: float(m[masks["1x2", o]].sum()) for o in ("home", "draw", "away")}
        over, btts = float(m[masks["goles", "si"]].sum()), float(m[masks["btts", "si"]].sum())
        e = {
            "x12": {"modelo": p3, "mercado": p3, "favorito_modelo": max(p3, key=p3.get)},
            "goles_2_5": _line(over, over, True),
            "ambos_marcan": _line(btts, btts, True),
            "corners_8_5": _line(0.7, 0.68, True),
            "marcas": {"alta_1x2": True},
        }
        combos = match_combinations(e, lam, mu, RHO)
        # Menos de 2.5 y ambos marcan solo deja el 1-1: con un ganador es imposible y no se lista
        only_1_1 = over < 0.5 <= btts
        assert len(combos) == (9 if only_1_1 else 11)
        for c in combos:
            assert 0 < c["prob"] <= min(c["por_separado"]) + 1e-4

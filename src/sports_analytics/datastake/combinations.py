"""Probabilidad de que se cumplan a la vez varios mercados de un mismo partido.

Los mercados de un partido no son independientes: multiplicar sus probabilidades se equivoca
(por ejemplo, más de 2.5 goles y ambos marcan ocurren juntos mucho más de lo que da el
producto). Aquí:

* 1X2, goles 2.5 y ambos marcan salen de **una sola matriz de marcadores** (Dixon-Coles con
  las λ y la ρ del pronóstico), ajustada para que sus totales coincidan con las
  probabilidades que ya muestra el informe (ajuste proporcional iterativo).
* Córners 8.5 va en otro modelo y se toma como independiente del marcador: en el registro
  simulado las coincidencias con los demás mercados no se apartan de forma clara del producto.

Se calcula dos veces, con las probabilidades del modelo y con las del mercado sin margen, y la
estimación es el promedio simple de ambas (solo el modelo si falta algún precio). El promedio
corrige en parte el exceso de confianza del modelo en córners. Validación:
``scripts/validate_combinations.py``. Solo analítica: no contiene recomendaciones.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import combinations
from math import prod
from typing import Any

import numpy as np

from sports_analytics.models.football.dixon_coles import dixon_coles_matrix

MARKETS = ("1x2", "goles", "corners", "btts")
OUTCOMES = ("home", "draw", "away")
TOLERANCE = 1e-6
MAX_ITER = 500

NOTE_NO_PRICE = "Sin precio de mercado en algún mercado: solo el modelo."
NOTE_UNDER = "Incluye «menos de» o «no», un lado con pocos casos medidos: tomar con cautela."


def _masks(n: int) -> dict[tuple[str, str], np.ndarray]:
    i, j = np.mgrid[:n, :n]
    over, both = i + j > 2, (i > 0) & (j > 0)
    return {
        ("1x2", "home"): i > j,
        ("1x2", "draw"): i == j,
        ("1x2", "away"): i < j,
        ("goles", "si"): over,
        ("goles", "no"): ~over,
        ("btts", "si"): both,
        ("btts", "no"): ~both,
    }


def fit_matrix(
    matrix: np.ndarray,
    p_1x2: Sequence[float] | None,
    p_over: float | None,
    p_btts: float | None,
) -> np.ndarray | None:
    """Ajusta la matriz a los totales dados; ``None`` si son incompatibles entre sí."""
    masks = _masks(matrix.shape[0])
    targets: list[tuple[np.ndarray, float]] = []
    if p_1x2 is not None:
        total = sum(p_1x2)
        targets += [(masks["1x2", o], p / total) for o, p in zip(OUTCOMES, p_1x2, strict=True)]
    for market, p in (("goles", p_over), ("btts", p_btts)):
        if p is not None:
            targets += [(masks[market, "si"], p), (masks[market, "no"], 1 - p)]
    m = matrix / matrix.sum()
    for _ in range(MAX_ITER):
        if all(abs(m[mask].sum() - t) < TOLERANCE for mask, t in targets):
            return m
        for mask, t in targets:
            s = m[mask].sum()
            if s <= 0:
                return None
            m = np.where(mask, m * (t / s), m)
    return None


def _joint(
    matrix: np.ndarray | None, p_corners: float | None, legs: Sequence[tuple[str, str]]
) -> float | None:
    if matrix is None:
        return None
    masks = _masks(matrix.shape[0])
    inside = np.ones_like(matrix, dtype=bool)
    p = 1.0
    for market, side in legs:
        if market == "corners":
            if p_corners is None:
                return None
            p *= p_corners if side == "si" else 1 - p_corners
        else:
            inside &= masks[market, side]
    return float(matrix[inside].sum()) * p


def _mean(model: float, market: float | None) -> float:
    return model if market is None else (model + market) / 2


def match_combinations(
    entry: Mapping[str, Any], lam: float | None, mu: float | None, rho: float | None
) -> list[dict[str, Any]]:
    """Todas las parejas, tríos… de los mercados de confianza alta de un partido del archivo."""
    if lam is None or mu is None or rho is None:
        return []
    x12 = entry["x12"]
    lines = {"goles": entry["goles_2_5"], "corners": entry["corners_8_5"],
             "btts": entry["ambos_marcan"]}  # fmt: skip
    legs: list[tuple[str, str]] = []
    for market in MARKETS:
        if market == "1x2":
            if entry["marcas"]["alta_1x2"]:
                legs.append((market, x12["favorito_modelo"]))
        elif lines[market] and lines[market]["alta"]:
            legs.append((market, lines[market]["lado_modelo"]))
    if len(legs) < 2:
        return []

    def side(source: str) -> tuple[np.ndarray | None, float | None, dict[str, float | None]]:
        probs = {k: (v[f"{source}_si"] if v else None) for k, v in lines.items()}
        p3 = [x12[source][o] for o in OUTCOMES] if x12[source] else None
        m = fit_matrix(dixon_coles_matrix(lam, mu, rho), p3, probs["goles"], probs["btts"])
        singles: dict[str, float | None] = {}
        for market, s in legs:
            if market == "1x2":
                singles[market] = x12[source][s] if x12[source] else None
            else:
                p = probs[market]
                singles[market] = None if p is None else (p if s == "si" else 1 - p)
        return m, probs["corners"], singles

    model_m, model_c, model_p = side("modelo")
    market_m, market_c, market_p = side("mercado")
    single = {k: _mean(model_p[k], market_p[k]) for k, _ in legs}

    out: list[dict[str, Any]] = []
    for n in range(2, len(legs) + 1):
        for combo in combinations(legs, n):
            keys = [k for k, _ in combo]
            p_model = _joint(model_m, model_c, combo)
            if p_model is None:
                continue
            priced = all(market_p[k] is not None for k in keys)
            p_market = _joint(market_m, market_c, combo) if priced else None
            # Sin precio en alguna pata se compara solo con el modelo, también por separado
            parts = [single[k] if p_market is not None else model_p[k] for k in keys]
            p = _mean(p_model, p_market)
            if p <= 0:
                continue
            notes = [] if p_market is not None else [NOTE_NO_PRICE]
            if any(s == "no" for _, s in combo):
                notes.append(NOTE_UNDER)
            out.append(
                {
                    "mercados": keys,
                    "prob": round(p, 4),
                    "prob_modelo": round(p_model, 4),
                    "prob_mercado": None if p_market is None else round(p_market, 4),
                    "producto": round(prod(parts), 4),
                    "cuota_justa": round(1 / p, 2),
                    # Parejas: cada mercado por separado y si el otro se cumple
                    "por_separado": [round(v, 4) for v in parts],
                    "si_se_cumple_el_otro": (
                        [round(min(p / parts[1], 1), 4), round(min(p / parts[0], 1), 4)]
                        if n == 2
                        else None
                    ),
                    "aviso": " ".join(notes) or None,
                }
            )
    return out

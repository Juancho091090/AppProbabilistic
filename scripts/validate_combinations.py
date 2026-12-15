"""Compara las probabilidades combinadas con los resultados del registro simulado.

Uso: python scripts/validate_combinations.py paper/latest.json  (rama metrics-data)

El registro no guarda las λ: se recuperan de las probabilidades del modelo (favorito y más de
2.5 goles) y el resto del cálculo es el de producción. Solo entran los partidos cuyo favorito del
modelo es de confianza alta o con dos líneas altas, igual que en DataStake.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict

import numpy as np
from scipy.optimize import least_squares

from sports_analytics.datastake.combinations import _masks, match_combinations
from sports_analytics.models.football.dixon_coles import dixon_coles_matrix

RULES = {
    "Favorito del modelo con confianza Alta": "1x2",
    "Goles 2.5": "goles",
    "Córners 8.5": "corners",
    "Ambos marcan": "btts",
}
RHO, THRESHOLD = -0.10, 0.65


def load(path: str) -> dict:
    matches: dict = defaultdict(dict)
    with open(path, encoding="utf-8") as fh:
        for r in json.load(fh):
            for prefix, market in RULES.items():
                if r["rule"].startswith(prefix) and r["result"] in ("Acertó", "Falló"):
                    matches[r["report_date"], r["match"]][market] = r
    return matches


def entry(m: dict) -> tuple[dict, float, float]:
    def line(k: str) -> dict | None:
        r = m.get(k)
        if r is None or r["model_prob"] is None:
            return None
        no = r["selection"].startswith("Menos") or r["selection"].endswith("No")
        fair = r["fair_prob_taken"]
        return {
            "modelo_si": 1 - r["model_prob"] if no else r["model_prob"],
            "mercado_si": None if fair is None else (1 - fair if no else fair),
            "lado_modelo": "no" if no else "si",
            "alta": r["model_prob"] >= THRESHOLD,
        }

    goals, fav = line("goles"), m.get("1x2")
    over = goals["modelo_si"] if goals else 0.55
    away = bool(fav) and fav["selection"] == "Visitante"
    p_fav = fav["model_prob"] if fav else 0.45
    masks = _masks(11)

    def gap(z):
        mat = dixon_coles_matrix(abs(z[0]), abs(z[1]), RHO)
        return mat[masks["1x2", "home"]].sum() - p_fav, mat[masks["goles", "si"]].sum() - over

    lam, mu = np.abs(least_squares(gap, [1.8, 1.0]).x)
    if away:
        lam, mu = mu, lam
    side = "away" if away else "home"

    def three(p: float | None) -> dict | None:
        if p is None:
            return None
        mat = dixon_coles_matrix(lam, mu, RHO)
        rest = {o: mat[masks["1x2", o]].sum() for o in ("home", "draw", "away") if o != side}
        t = sum(rest.values())
        return {side: p, **{o: (1 - p) * v / t for o, v in rest.items()}}

    e = {
        "x12": {
            "modelo": three(p_fav if fav else None),
            "mercado": three(fav["fair_prob_taken"] if fav else None),
            "favorito_modelo": side,
        },
        "goles_2_5": goals,
        "ambos_marcan": line("btts"),
        "corners_8_5": line("corners"),
        "marcas": {"alta_1x2": bool(fav)},
    }
    return e, float(lam), float(mu)


def main(path: str) -> None:
    groups: dict = defaultdict(list)
    for (day, _), m in load(path).items():
        e, lam, mu = entry(m)
        for c in match_combinations(e, lam, mu, RHO):
            if c["prob_mercado"] is None:
                continue
            hit = all(m[k]["result"] == "Acertó" for k in c["mercados"])
            row = (day, hit, c["prob"], c["prob_modelo"], c["prob_mercado"], c["producto"])
            side = " (con menos/no)" if c["aviso"] else ""
            groups["+".join(c["mercados"]) + side].append(row)
            groups[f"TODAS de {len(c['mercados'])}{side}"].append(row)
            if not side:
                groups["1.ª mitad" if day < "2026-11-21" else "2.ª mitad"].append(row)
    print(f"{'combinación':34}{'n':>5}{'real':>7} |{'estim.':>7}{'modelo':>7}{'mercado':>8}"
          f"{'product':>8} | Brier (mismo orden)")  # fmt: skip
    for name, rows in sorted(groups.items(), key=lambda t: -len(t[1])):
        a = np.array([r[1:] for r in rows], dtype=float)
        brier = " ".join(f"{np.mean((a[:, k] - a[:, 0]) ** 2):.4f}" for k in range(1, 5))
        mean = a.mean(axis=0)
        print(f"{name:34}{len(rows):5d}{mean[0]:7.3f} |{mean[1]:7.3f}{mean[2]:7.3f}"
              f"{mean[3]:8.3f}{mean[4]:8.3f} | {brier}")  # fmt: skip


if __name__ == "__main__":
    main(sys.argv[1])

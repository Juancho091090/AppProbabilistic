"""Efecto del descanso y la carga de partidos sobre los goles esperados.

    λ' = λ · exp(β · (x − x̄)),   x = descanso y carga del equipo que ataca y del rival

β se estima con una regresión de Poisson (offset log λ del modelo Poisson ya ajustado),
ponderada por recencia y con penalización L2 hacia 0 (= sin efecto). Solo entrena con
partidos anteriores a ``as_of``. Los interceptos de local y visitante se estiman pero se
descartan: el efecto mueve goles según el descanso, no el nivel medio.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from sports_analytics.data.schemas import FootballMatch, strictly_before
from sports_analytics.features.recency import recency_weights
from sports_analytics.features.rest import RestCalendar
from sports_analytics.models.football.poisson import PoissonGoalsModel

COEF_NAMES = ["own_rest_days", "rival_rest_days", "own_load", "rival_load"]


def _swap(x: np.ndarray) -> np.ndarray:
    """[local, visitante, ...] → el visitante como equipo que ataca."""
    return x[..., [1, 0, 3, 2]]


@dataclass
class RestGoalsEffect:
    l2: float = 10.0
    min_matches: int = 300
    beta: np.ndarray = field(default_factory=lambda: np.zeros(4))  # por desviación estándar
    mean: np.ndarray = field(default_factory=lambda: np.zeros(4))
    scale: np.ndarray = field(default_factory=lambda: np.ones(4))
    n_train: int = 0

    def fit(
        self,
        matches: Sequence[FootballMatch],
        as_of: datetime,
        poisson: PoissonGoalsModel,
        calendar: RestCalendar,
        recency_cfg: dict,
    ) -> RestGoalsEffect:
        train = [
            m
            for m in strictly_before(matches, as_of)
            if poisson.has_enough_data(m.home_team) and poisson.has_enough_data(m.away_team)
        ]
        self.n_train = len(train)
        if self.n_train < self.min_matches:
            return self
        w = recency_weights([m.kickoff_utc for m in train], as_of, recency_cfg, "football")
        lam = np.array(
            [
                poisson.expected_goals(m.home_team, m.away_team, m.neutral_venue, m.competition_key)
                for m in train
            ]
        )
        xh = np.array([calendar.features(m.home_team, m.away_team, m.kickoff_utc) for m in train])
        x = np.vstack([xh, _swap(xh)])
        y = np.array([m.home_goals for m in train] + [m.away_goals for m in train], dtype=float)
        offset = np.log(np.clip(np.concatenate([lam[:, 0], lam[:, 1]]), 1e-6, None))
        w = np.concatenate([w, w])
        self.mean = np.average(x, axis=0, weights=w)
        sd = np.sqrt(np.average((x - self.mean) ** 2, axis=0, weights=w))
        self.scale = np.where(sd > 1e-9, sd, 1.0)
        is_home = np.repeat([1.0, 0.0], self.n_train)
        design = np.column_stack([is_home, 1 - is_home, (x - self.mean) / self.scale])
        self.beta = _poisson_ridge(design, y, offset, w, self.l2)[2:]
        return self

    def factors(self, features: Sequence[float]) -> tuple[float, float]:
        """Multiplicadores de (λ local, λ visitante)."""
        x = np.asarray(features, dtype=float)
        z = (np.vstack([x, _swap(x)]) - self.mean) / self.scale
        h, a = np.exp(z @ self.beta)
        return float(h), float(a)

    def coefficients(self) -> dict[str, float]:
        """Cambio relativo de goles por cada día de descanso o partido adicional."""
        per_unit = np.exp(self.beta / self.scale) - 1
        return dict(zip(COEF_NAMES, map(float, per_unit), strict=True))


def _poisson_ridge(
    x: np.ndarray, y: np.ndarray, offset: np.ndarray, w: np.ndarray, l2: float
) -> np.ndarray:
    """Newton para la log-verosimilitud de Poisson; no penaliza los dos interceptos."""
    penalty = np.diag([0.0, 0.0] + [l2] * (x.shape[1] - 2))
    b = np.zeros(x.shape[1])
    for _ in range(50):
        mu = np.exp(np.clip(offset + x @ b, -20, 5))
        grad = x.T @ (w * (y - mu)) - penalty @ b
        step = np.linalg.solve((x * (w * mu)[:, None]).T @ x + penalty, grad)
        b = b + step
        if np.abs(step).max() < 1e-9:
            break
    return b

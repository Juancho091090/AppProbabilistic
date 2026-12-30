"""Descanso y carga de partidos por equipo.

Para cada equipo y partido:

* ``days``: días desde su partido anterior (en cualquier competición de la base de datos).
* ``matches``: partidos jugados en los ``window_days`` días previos.

Solo se usan **fechas** de partidos con inicio estrictamente anterior al del partido
evaluado, nunca resultados. Por eso el calendario puede incluir partidos posteriores a
``as_of``: en el backtest se reentrena cada 7 días, y sin ellos un equipo que juega dos
veces en la misma ventana parecería descansado. En producción son fechas ya programadas.

Limitación: las copas nacionales no están en la base de datos, así que la carga real de
los equipos que las juegan puede ser mayor que la calculada.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sports_analytics.core.timeutils import ensure_utc
from sports_analytics.data.schemas import FootballMatch, MatchStatus

REST_FEATURE_NAMES = ["home_rest_days", "away_rest_days", "home_load", "away_load"]


@dataclass(frozen=True)
class TeamRest:
    days: float | None  # None: sin partido anterior conocido
    matches: int


@dataclass
class RestCalendar:
    window_days: int = 14
    max_rest_days: float = 10.0  # a partir de aquí más descanso no cuenta (parones, vacaciones)
    dates: dict[str, list[datetime]] = field(default_factory=dict)

    @classmethod
    def build(cls, matches: Iterable[FootballMatch], as_of: datetime, cfg: dict) -> RestCalendar:
        # Un partido "programado" con fecha ya pasada suele ser un aplazado sin actualizar.
        recent = ensure_utc(as_of) - timedelta(days=1)
        dates: dict[str, set[datetime]] = defaultdict(set)
        for m in matches:
            pending = m.status in (MatchStatus.SCHEDULED, MatchStatus.LIVE)
            if m.is_finished or (pending and m.kickoff_utc >= recent):
                dates[m.home_team].add(m.kickoff_utc)
                dates[m.away_team].add(m.kickoff_utc)
        return cls(
            window_days=int(cfg.get("window_days", 14)),
            max_rest_days=float(cfg.get("max_rest_days", 10)),
            dates={t: sorted(d) for t, d in dates.items()},
        )

    def team(self, team: str, kickoff: datetime) -> TeamRest:
        kickoff = ensure_utc(kickoff)
        ds = self.dates.get(team, [])
        i = bisect_left(ds, kickoff)  # ds[:i] son estrictamente anteriores
        if i == 0:
            return TeamRest(None, 0)
        first = bisect_left(ds, kickoff - timedelta(days=self.window_days))
        return TeamRest((kickoff - ds[i - 1]).total_seconds() / 86400, i - first)

    def features(self, home: str, away: str, kickoff: datetime) -> list[float]:
        h, a = self.team(home, kickoff), self.team(away, kickoff)
        return [self._capped(h), self._capped(a), float(h.matches), float(a.matches)]

    def _capped(self, r: TeamRest) -> float:
        return self.max_rest_days if r.days is None else min(r.days, self.max_rest_days)

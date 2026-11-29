"""Prueba end-to-end del pipeline diario contra PostgreSQL real.

Las APIs externas se simulan con ``httpx.MockTransport`` usando EXACTAMENTE la
estructura de respuesta verificada con las APIs reales (docs/data-sources.md). Claude,
Telegram y SMTP también se simulan. Se ejecutan dos días seguidos:

* Día 1: ingesta de histórico, predicción de los partidos del día, informe y envío.
* Día 2: los partidos del día 1 ya terminaron → se registran resultados y métricas.
"""

import json
import os
import re
import shutil
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, text

from sports_analytics.config.settings import Settings
from sports_analytics.data.clients.api_football import ApiFootballClient
from sports_analytics.data.clients.tennis_api import TennisApiClient
from sports_analytics.db.models import (
    DataSource,
    DatastakeFeed,
    FootballMatchRow,
    FootballStatistics,
    MarketLine,
    MarketOdds,
    MarketOddsCheck,
    ModelMetric,
    PaperSelection,
    PipelineRun,
    PredictionResult,
    PredictionRow,
    Rating,
    TennisMatchRow,
)
from sports_analytics.db.session import session_scope
from sports_analytics.pipeline.daily import Services, run_daily
from sports_analytics.reporting.claude_narrator import ClaudeNarrator
from sports_analytics.reporting.email import EmailService
from sports_analytics.reporting.telegram import TelegramService
from tests.synthetic import football_league, tennis_tour

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not URL, reason="sin TEST_DATABASE_URL")]

DAY1 = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)  # 07:00 en Bogotá
DAY2 = DAY1 + timedelta(days=1)


# ----------------------------------------------------------- API-Football falsa


class FakeFootballApi:
    def __init__(self):
        self.xg_batches = 0
        hist, _ = football_league(n_teams=12, rounds=4, start=DAY1 - timedelta(days=120))
        self.items = [
            self._item(
                m.match_id,
                m.kickoff_utc,
                m.home_team,
                m.away_team,
                "FT",
                m.home_goals,
                m.away_goals,
            )
            for m in hist
        ]
        # Como en la API real, algunos partidos no tienen estadísticas (1 de cada 10)
        self.stats = {
            m.match_id: (None, None) if i % 10 == 0 else (m.home_corners, m.away_corners)
            for i, m in enumerate(hist)
        }
        ko = DAY1.replace(hour=23)  # 18:00 hora local
        self.today = [
            self._item("up1", ko, "Team01", "Team02", "NS", None, None),
            self._item("up2", ko, "Team03", "Team04", "NS", None, None),
        ]
        self.other = self._item("x9", ko, "Foo", "Bar", "NS", None, None, league=41)
        # Benchmark de mercado: up1 con Pinnacle (preferida) y Bet365; up2 solo Bet365
        self.odds = {
            "up1": [
                _bookmaker(4, "Pinnacle", "1.80", "3.70", "4.60", lines=True),
                _bookmaker(8, "Bet365", "1.75", "3.60", "4.50"),
            ],
            "up2": [_bookmaker(8, "Bet365", "2.50", "3.10", "2.90")],
        }
        self.calls: list[str] = []

    @staticmethod
    def _item(fid, ko, home, away, status, hg, ag, league=39):
        tid = lambda name: int(re.sub(r"\D", "", name) or 0) + 100  # noqa: E731
        return {
            "fixture": {"id": fid, "date": ko.isoformat(), "status": {"short": status}},
            "league": {
                "id": league,
                "name": "Premier League" if league == 39 else "League One",
                "season": 2024,
            },
            "teams": {
                "home": {"id": tid(home), "name": home},
                "away": {"id": tid(away), "name": away},
            },
            "goals": {"home": hg, "away": ag},
            "score": {"fulltime": {"home": hg, "away": ag}},
        }

    def finish_today(self):
        for it, (hg, ag) in zip(self.today, [(2, 0), (1, 1)], strict=True):
            it["fixture"]["status"]["short"] = "FT"
            it["goals"] = {"home": hg, "away": ag}
            it["score"] = {"fulltime": {"home": hg, "away": ag}}
            self.stats[it["fixture"]["id"]] = (6, 4)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, q = request.url.path, request.url.params
        self.calls.append(path)
        assert request.headers["x-apisports-key"] == "football-test-key"
        if path == "/leagues":
            resp = [
                {
                    "league": {"id": 39, "name": "Premier League"},
                    "country": {"name": "England"},
                    "seasons": [
                        {
                            "year": 2024,
                            "current": True,
                            "start": "2023-08-01",
                            "end": "2024-12-31",
                            "coverage": {"fixtures": {"events": True, "statistics_fixtures": True}},
                        }
                    ],
                }
            ]
        elif path == "/fixtures" and "date" in q:
            day = q["date"]
            resp = [it for it in self.today + [self.other] if it["fixture"]["date"].startswith(day)]
        elif path == "/fixtures" and "ids" in q:
            # Lote histórico de xG: 20 partidos por llamada
            self.xg_batches += 1
            resp = [
                {
                    "fixture": {"id": fid},
                    "statistics": [
                        {"statistics": [{"type": "expected_goals", "value": "1.20"}]},
                        {"statistics": [{"type": "expected_goals", "value": "0.80"}]},
                    ],
                }
                for fid in q["ids"].split("-")
            ]
        elif path == "/fixtures":
            resp = self.items + self.today if q["season"] == "2024" else []
        elif path == "/fixtures/statistics":
            hc, ac = self.stats.get(q["fixture"], (None, None))
            resp = (
                []
                if hc is None
                else [
                    {
                        "statistics": [
                            {"type": "Corner Kicks", "value": hc},
                            {"type": "Total Shots", "value": 10},
                        ]
                    },
                    {
                        "statistics": [
                            {"type": "Corner Kicks", "value": ac},
                            {"type": "Total Shots", "value": 7},
                        ]
                    },
                ]
            )
        elif path == "/odds":
            assert "bet" not in q  # sin filtro: 1X2 y mercados de línea en una llamada
            resp = [
                {"update": "2024-06-01T10:00:00+00:00", "bookmakers": bks}
                for bks in [self.odds.get(q["fixture"])]
                if bks
            ]
        else:
            return httpx.Response(404)
        return httpx.Response(200, json={"errors": [], "response": resp})


def _bookmaker(bid, name, h, d, a, lines=False):
    vals = [{"value": "Home", "odd": h}, {"value": "Draw", "odd": d}, {"value": "Away", "odd": a}]
    bets = [{"id": 1, "name": "Match Winner", "values": vals}]
    if lines:
        ou = lambda o, u, x: [  # noqa: E731
            {"value": f"Over {x}", "odd": o},
            {"value": f"Under {x}", "odd": u},
        ]
        bets += [
            {"id": 5, "name": "Goals Over/Under", "values": ou("1.90", "1.95", "2.5")},
            {
                "id": 8,
                "name": "Both Teams Score",
                "values": [{"value": "Yes", "odd": "1.85"}, {"value": "No", "odd": "1.95"}],
            },
            {
                "id": 45,
                "name": "Corners Over Under",
                "values": ou("1.60", "2.30", "8.5") + ou("1.80", "2.00", "9.5"),
            },
        ]
    return {"id": bid, "name": name, "bets": bets}


# ------------------------------------------------------------- Tennis API falsa


class FakeTennisApi:
    def __init__(self):
        hist, self.skill = tennis_tour(
            n_players=20, n_matches=1400, start=DAY1 - timedelta(hours=6 * 1400 + 48)
        )
        self.t0 = hist[0].kickoff_utc
        self.results = [self._result(m) for m in hist]
        self.results.append(self._result(hist[0], challenger=True))  # debe filtrarse
        # Torneos sintéticos de 2 semanas (como el calendario real): id -> fecha de inicio
        self.tournaments: dict[int, str] = {}
        for r in self.results:
            tid = r["tournament"]["id"]
            self.tournaments.setdefault(tid, r["date"])
        best = sorted(self.skill, key=self.skill.get)
        ko = DAY1.replace(hour=20).isoformat().replace("+00:00", ".000Z")
        self.fixtures = [
            {
                "id": 1,
                "matchId": 1,
                "date": ko,
                "startTime": ko,
                "roundId": 4,
                "tournamentId": 900,
                "player1Id": self.pid(best[-1]),
                "player2Id": self.pid(best[0]),
                "player1": {"id": self.pid(best[-1]), "name": f"Player {best[-1]}"},
                "player2": {"id": self.pid(best[0]), "name": f"Player {best[0]}"},
            },
        ]

    @staticmethod
    def pid(name):
        return 1000 + int(name[1:])

    def finish_fixture(self):
        """El partido del día 1 (Clay Masters, id 900) termina: gana el jugador 1."""
        fx = self.fixtures[0]
        self.results.append(
            {
                **fx,
                "match_winner": fx["player1Id"],
                "result": "6-3 6-4",
                "result_type": "completed",
                "tournament": {"id": 900, "name": "Clay Masters", "courtId": 2, "rankId": 3},
            }
        )

    def _tid(self, m, challenger=False):
        return 22 if challenger else 500 + (m.kickoff_utc - self.t0).days // 14

    def _result(self, m, challenger=False):
        a, b = self.pid(m.player_a), self.pid(m.player_b)
        tid = self._tid(m, challenger)
        score = "6-4 6-3" if m.winner == "A" else "4-6 3-6"
        return {
            "id": m.match_id + ("c" if challenger else ""),
            "matchId": m.match_id,
            "date": m.kickoff_utc.isoformat().replace("+00:00", ".000Z"),
            "player1Id": a,
            "player2Id": b,
            "tournamentId": tid,
            "match_winner": a if m.winner == "A" else b,
            "result": score,
            "result_type": "completed",
            "player1": {"id": a, "name": f"Player {m.player_a}"},
            "player2": {"id": b, "name": f"Player {m.player_b}"},
            "tournament": {
                "id": tid,
                "name": "Lima Challenger" if challenger else f"Synthetic Open {tid}",
                "courtId": 1,
                "rankId": 1 if challenger else 2,
            },
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.headers["X-RapidAPI-Key"] == "tennis-test-key"
        if "/wta/" in path:
            return httpx.Response(200, json={"data": [], "hasNextPage": False})
        m = re.match(r".*/atp/results/(\d{4}-\d{2}-\d{2})/(\d{4}-\d{2}-\d{2})$", path)
        if m:
            lo = datetime.fromisoformat(m.group(1)).replace(tzinfo=UTC)
            hi = datetime.fromisoformat(m.group(2)).replace(tzinfo=UTC) + timedelta(days=1)
            data = [
                r
                for r in self.results
                if lo <= datetime.fromisoformat(r["date"].replace("Z", "+00:00")) < hi
            ]
        elif "/atp/fixtures/" in path:
            data = self.fixtures if path.endswith(DAY1.date().isoformat()) else []
        elif m2 := re.match(r".*/atp/tournament/results/(\d+)$", path):
            tid = int(m2.group(1))
            singles = [r for r in self.results if r["tournament"]["id"] == tid]
            return httpx.Response(
                200, json={"data": {"singles": singles, "qualifying": [], "doubles": []}}
            )
        elif "/atp/tournament/calendar/" in path:
            data = [
                {
                    "id": tid,
                    "name": "Lima Challenger" if tid == 22 else f"Synthetic Open {tid}",
                    "courtId": 1,
                    "rankId": 1 if tid == 22 else 2,
                    "date": start,
                }
                for tid, start in self.tournaments.items()
            ] + [
                {
                    "id": 900,
                    "name": "Clay Masters",
                    "courtId": 2,
                    "rankId": 3,
                    "tier": "1000",
                    "date": "2024-05-28T00:00:00.000Z",
                    "court": {"id": 2, "name": "Clay"},
                }
            ]
        elif path.endswith("/atp/ranking/singles"):
            data = [
                {"position": i + 1, "player": {"id": self.pid(p)}}
                for i, p in enumerate(sorted(self.skill, key=self.skill.get, reverse=True))
            ]
        else:
            return httpx.Response(404)
        return httpx.Response(200, json={"data": data, "hasNextPage": False})


# ----------------------------------------------------- Claude / Telegram / SMTP


class FakeClaudeClient:
    """Devuelve una narrativa válida construida con los números recibidos."""

    def __init__(self):
        self.messages = self
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        data = json.loads(kwargs["messages"][0]["content"])
        matches = {
            m["event_id"]: [f"Probabilidad principal calculada: {next(iter(m['pct'].values()))}%."]
            for m in data["matches"]
        }
        text = json.dumps({"summary": "Resumen de la jornada.", "matches": matches})
        from types import SimpleNamespace

        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])


class FakeSMTP:
    sent = []

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context):
        pass

    def login(self, u, p):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


try:
    import playwright  # noqa: F401

    from sports_analytics.video.html_engine import chrome_path

    E2E_CHROME = chrome_path() is not None
except ImportError:
    E2E_CHROME = False


@pytest.fixture(scope="module")
def env(engine, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("e2e")
    settings = Settings(
        database_url=URL,
        cache_dir=str(tmp / "cache"),
        api_football_key="football-test-key",
        api_football_daily_limit=5000,
        tennis_api_key="tennis-test-key",
        tennis_api_daily_limit=500,
        football_history_seasons=1,
        football_stats_per_run=600,
        tennis_history_days=400,
        tennis_window_days=60,
        tennis_backfill_calls_per_run=20,
        anthropic_api_key="sk-ant-test-0000000000",
        telegram_bot_token="123456789:ABCdefGhIJKlmNoPQRstuVWxyz0123456789",
        telegram_chat_id="7",
        smtp_host="smtp.test",
        email_from="bot@x.com",
        email_to="me@x.com",
    )
    fb, tn, tg_msgs, tg_photos = FakeFootballApi(), FakeTennisApi(), [], []

    def tg_handler(request):
        mid = 100 + len(tg_msgs) + len(tg_photos)  # id de mensaje como el de Telegram
        if request.url.path.endswith("/sendPhoto"):  # imagen del canal (multipart)
            tg_photos.append(request.content)
        else:
            tg_msgs.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": mid}})

    def services():
        return Services(
            football=ApiFootballClient(
                settings, transport=httpx.MockTransport(fb), sleep=lambda s: None
            ),
            tennis=TennisApiClient(
                settings, transport=httpx.MockTransport(tn), sleep=lambda s: None, min_interval=0
            ),
            narrator=ClaudeNarrator(settings, client=FakeClaudeClient()),
            telegram=TelegramService(settings, transport=httpx.MockTransport(tg_handler)),
            channel=TelegramService(
                settings, transport=httpx.MockTransport(tg_handler), chat_id="@canal"
            ),
            email=EmailService(settings, smtp_factory=FakeSMTP),
        )

    return settings, fb, tn, tg_msgs, tg_photos, services


def test_day1_full_pipeline(env, app_config):
    settings, fb, tn, tg_msgs, tg_photos, services = env
    out = run_daily(settings, app_config, services(), now=DAY1)

    assert out.status in ("success", "partial")
    md = out.markdown
    # Fútbol: solo Premier (la liga 41 no está autorizada) y 2 partidos
    assert "## Premier League" in md and "Team01 vs Team02" in md and "League One" not in md
    assert out.payload.n_football == 2
    # Córners garantizados para los partidos del día gracias a la carga prioritaria
    assert all(f.markets["corners"] is not None for f in out.payload.football[0].forecasts)
    # Tenis: 1 partido del circuito principal, superficie desde el calendario (arcilla)
    assert out.payload.n_tennis("ATP") == 1 and "Superficie: clay" in md
    # Narrativa de Claude validada e insertada; probabilidades intactas
    assert "Resumen de la jornada." in md
    assert "- Ambos marcan: Sí " in md  # BTTS visible (report_btts: true)
    f = out.payload.football[0].forecasts[0]
    assert f"{f.markets['1x2']['home'] * 100:.1f}%" in md
    # Envíos
    assert out.telegram_sent and tg_msgs and all(m["parse_mode"] == "HTML" for m in tg_msgs)
    channel_msgs = [m for m in tg_msgs if m["chat_id"] == "@canal"]
    assert out.channel_sent and len(channel_msgs) == 1
    assert not any(
        i.startswith("Canal") and (E2E_CHROME or "imagen" not in i) for i in out.issues
    )  # mercado leído sin errores
    assert "JC Probabilidades" in channel_msgs[0]["text"]
    assert "Pinnacle" not in channel_msgs[0]["text"]
    assert out.email_sent and FakeSMTP.sent
    mail = FakeSMTP.sent[-1]
    assert [a.get_filename() for a in mail.iter_attachments()] == ["informe_2024-06-01.pdf"]
    assert out.pdf and out.pdf.startswith(b"%PDF")
    # Persistencia
    with session_scope(URL) as s:
        assert s.scalar(select(func.count()).select_from(FootballMatchRow)) >= 264
        assert s.scalar(select(func.count()).select_from(FootballStatistics)) > 0
        n_tennis = s.scalar(select(func.count()).select_from(TennisMatchRow))
        assert n_tennis > 500
        assert (
            s.scalar(
                select(func.count())
                .select_from(TennisMatchRow)
                .where(TennisMatchRow.tournament == "Lima Challenger")
            )
            == 0
        )  # Challenger filtrado
        preds = s.scalars(select(PredictionRow)).all()
        assert {p.sport for p in preds} == {"football", "tennis"}
        assert all(0 <= p.probability <= 1 for p in preds)
        assert s.scalar(select(func.count()).select_from(Rating)) > 0
        # xG histórico por lotes: los partidos con estadísticas reciben xG y quedan marcados
        with_xg = s.scalar(
            select(func.count())
            .select_from(FootballStatistics)
            .where(FootballStatistics.home_xg == 1.2, FootballStatistics.xg_checked.is_(True))
        )
        assert with_xg > 0
        assert (
            s.scalar(
                select(func.count())
                .select_from(FootballStatistics)
                .where(FootballStatistics.home_corners.is_not(None))
            )
            > 0
        )  # el lote de xG no borra los córners
        odds = s.scalars(select(MarketOdds)).all()
        assert sorted(o.bookmaker_id for o in odds) == [4, 8, 8]
        # Registro simulado: selecciones con el precio de la casa de referencia ahora
        paper = s.scalars(select(PaperSelection)).all()
        assert paper and all(p.status == "open" and p.price_taken > 1 for p in paper)
        assert {p.rule for p in paper} >= {"mercado_favorito"}
        # Archivo diario para DataStake: mismas probabilidades del informe, con equipos y mercado
        feed = s.get(DatastakeFeed, out.payload.report_date)
        assert feed is not None and feed.version == 1
        doc = feed.payload
        assert len(doc["futbol"]) == 2 and len(doc["tenis"]) == 1
        assert doc["umbrales"]["alta_lineas"] == 0.65 and doc["umbrales"]["favorito"] == 0.6
        by_id = {x["event_id"]: x for x in doc["futbol"]}
        f0 = out.payload.football[0].forecasts[0]
        assert by_id[f0.event_id]["x12"]["modelo"]["home"] == round(f0.markets["1x2"]["home"], 4)
        assert all(x["local_id"] and x["visitante_id"] for x in doc["futbol"])
        up1 = by_id["up1"]
        assert up1["x12"]["mercado"] and up1["goles_2_5"]["mercado_si"] is not None
        assert up1["goles_2_5"]["casa"] == "Pinnacle"
        assert up1["marcas"]["favorito_60_mercado"] == (max(up1["x12"]["mercado"].values()) >= 0.6)
        # Vistas de solo lectura: últimos partidos de un equipo con córners del partido
        rows = s.execute(
            text(
                "SELECT equipo, rival, condicion, goles_favor, goles_contra, resultado, "
                "corners_total FROM datastake.partidos_equipo WHERE equipo_id = :t "
                "ORDER BY kickoff_utc DESC LIMIT 10"
            ),
            {"t": up1["local_id"]},
        ).all()
        assert len(rows) == 10 and {r.condicion for r in rows} <= {"L", "V"}
        assert all(
            r.resultado
            == (
                "G"
                if r.goles_favor > r.goles_contra
                else "E"
                if r.goles_favor == r.goles_contra
                else "P"
            )
            for r in rows
        )
        assert s.execute(text("SELECT count(*) FROM datastake.informe_diario")).scalar() == 1
        # Vistas tipadas para DataStake: mismas cifras que el archivo, una fila por partido
        typed = {
            r.event_id: r for r in s.execute(text("SELECT * FROM datastake.informe_futbol")).all()
        }
        assert set(typed) == set(by_id)
        t1 = typed["up1"]
        assert float(t1.p_local) == up1["x12"]["modelo"]["home"]
        assert (
            float(t1.g25_mercado_si) == up1["goles_2_5"]["mercado_si"] and t1.g25_casa == "Pinnacle"
        )
        assert t1.alta_1x2 == up1["marcas"]["alta_1x2"] and t1.local_id == up1["local_id"]
        head = s.execute(text("SELECT * FROM datastake.informe_diario")).mappings().one()
        assert (head["n_futbol"], head["n_tenis"]) == (2, 1)
        assert float(head["umbral_alta_lineas"]) == 0.65
        assert s.execute(text("SELECT count(*) FROM datastake.informe_tenis")).scalar() == 1
        # Mercados de línea: solo up1 (Pinnacle) los trae; un lado por regla
        lines = s.scalars(select(MarketLine)).all()
        assert {(x.market, x.line) for x in lines} == {
            ("goals_total", "2.5"),
            ("btts", ""),
            ("corners_total", "8.5"),
        }
        line_sel = [p for p in paper if p.market != "1x2"]
        assert {p.rule for p in line_sel} == {
            "goles_2_5_modelo",
            "corners_8_5_modelo",
            "btts_modelo",
        }
        assert all(p.event_id == "up1" and p.selection in ("yes", "no") for p in line_sel)
        checks = s.scalars(select(MarketOddsCheck)).all()
        assert len(checks) == 2 and not any(c.final for c in checks)  # aún no empiezan
    # El mercado es solo para evaluar: nunca aparece en el informe ni en el correo
    assert "Pinnacle" not in md and "Bet365" not in md and "1.80" not in md
    with session_scope(URL) as s:
        run = s.get(PipelineRun, out.run_id)
        assert run.status == out.status and run.predictions_generated == len(preds)
        assert run.telegram_sent and run.email_sent and run.report_markdown
        # Canal público: mensaje propio y registro de lo publicado (con su regla)
        published = run.details["channel_event_ids"]
        assert all(x["rule"] in ("modelo_alta", "mercado_favorito_60") for x in published)
        assert run.details["loaded"].get("football:statistics_priority", 0) > 0


def test_day1_rerun_is_idempotent(env, app_config):
    settings, *_, services = env
    with session_scope(URL) as s:
        before = s.scalar(select(func.count()).select_from(PredictionRow))
    run_daily(settings, app_config, services(), now=DAY1 + timedelta(minutes=5), send=False)
    with session_scope(URL) as s:
        assert s.scalar(select(func.count()).select_from(PredictionRow)) == before


def test_day2_settles_results(env, app_config):
    settings, fb, *_rest, services = env
    fb.finish_today()
    # Un día después la caché HTTP (TTL de horas) ya expiró: se simula vaciándola
    shutil.rmtree(settings.cache_dir, ignore_errors=True)
    run_daily(settings, app_config, services(), now=DAY2, send=False)
    with session_scope(URL) as s:
        results = s.execute(
            select(PredictionRow, PredictionResult)
            .join(PredictionResult, PredictionResult.prediction_id == PredictionRow.id)
            .where(
                PredictionRow.sport == "football",
                PredictionRow.event_id == "up1",
                PredictionRow.market == "1x2",
                PredictionRow.model == "ensemble_v1",
            )
        ).all()
        by_event = {p.event: r.outcome for p, r in results}
        assert by_event == {"home_win": 1, "draw": 0, "away_win": 0}  # up1 terminó 2-0
        corners = s.execute(
            select(PredictionRow.line, PredictionResult.outcome, PredictionResult.actual_value)
            .join(PredictionResult, PredictionResult.prediction_id == PredictionRow.id)
            .where(PredictionRow.market == "corners_total", PredictionRow.event_id == "up1")
        ).all()
        assert corners and all(v == 10.0 for _, _, v in corners)
        assert all(o == int(line < 10) for line, o, _ in corners)
        # Benchmark de mercado: reconsulta final tras el inicio y métricas vivas comparables
        assert all(c.final for c in s.scalars(select(MarketOddsCheck)))
        metrics = {
            m.model: m
            for m in s.scalars(
                select(ModelMetric).where(
                    ModelMetric.segment_type == "global", ModelMetric.market == "1x2"
                )
            )
        }
        assert metrics["mercado"].n == metrics["ensemble_v1@mercado"].n == 6  # 2 partidos × 3
        # Registro simulado: liquidado con resultado y precio de cierre de la misma casa
        paper = s.scalars(select(PaperSelection)).all()
        assert paper and all(p.status == "settled" for p in paper)
        up1 = [p for p in paper if p.event_id == "up1"]
        assert all(p.outcome == int(p.selection == "home") for p in up1 if p.market == "1x2")
        assert all(p.price_close and p.fair_prob_close for p in paper)
        # up1 terminó 2-0 con 10 córners: menos de 2.5, ambos marcan No, más de 8.5 córners
        happened = {"goals_total": False, "btts": False, "corners_total": True}
        for p in (p for p in up1 if p.market != "1x2"):
            assert p.outcome == int(happened[p.market] == (p.selection == "yes")), p.rule
    from sports_analytics.pipeline.results import live_market_pairs

    with session_scope(URL) as s:
        pairs = {
            p.match_label: p for p in live_market_pairs(s, app_config.models.market, "ensemble_v1")
        }
    assert set(pairs) == {"up1", "up2"} and pairs["up1"].outcome == 0 and pairs["up2"].outcome == 1
    assert pairs["up1"].market[0] == pytest.approx((1 / 1.80) / (1 / 1.80 + 1 / 3.70 + 1 / 4.60))


def test_weekly_recalibration_fit_and_load(env, app_config):
    from sports_analytics.pipeline.recalibration import (
        PROVIDER,
        fit_recalibration,
        load_recalibrator,
    )

    settings, *_ = env
    cal = dict(app_config.models.calibration)
    cal["recalibration_1x2"] = {**cal["recalibration_1x2"], "window_days": 120, "min_samples": 50}
    cfg = app_config.model_copy(
        update={"models": app_config.models.model_copy(update={"calibration": cal})}
    )
    with session_scope(URL) as s:
        res = fit_recalibration(s, settings, cfg, now=DAY2)
        s.commit()
        assert res.n >= 50 and res.status in ("applied", "rejected")
        assert set(res.params) == {"a", "b_home", "b_away", "n_train"}
        assert res.holdout["n_test"] > 0 and res.holdout["favorite"]
        md = res.to_markdown()
        assert "Validación fuera de muestra" in md and "Calibración del favorito" in md
        row = s.scalar(select(DataSource).where(DataSource.provider == PROVIDER))
        assert row.details["status"] == res.status
        loaded = load_recalibrator(s, cfg, DAY2 + timedelta(hours=1))
        assert (loaded is not None) == (res.status == "applied")
        assert load_recalibrator(s, cfg, DAY2 + timedelta(days=40)) is None  # caducado
        assert load_recalibrator(s, cfg, DAY2 - timedelta(days=1)) is None  # futuro: no


def test_pipeline_survives_api_outage(env, app_config):
    settings, *_ = env

    def broken(request):
        return httpx.Response(503)

    svc = Services(
        football=ApiFootballClient(
            settings.model_copy(update={"http_max_retries": 0}),
            transport=httpx.MockTransport(broken),
            sleep=lambda s: None,
        ),
        tennis=None,
        narrator=None,
        telegram=None,
        email=None,
    )
    out = run_daily(settings, app_config, svc, now=DAY2 + timedelta(days=1), send=False)
    assert out.status == "partial"
    assert any("football" in i.lower() or "fútbol" in i.lower() for i in out.issues)
    assert "# INFORME DEPORTIVO" in out.markdown


def test_scheduled_run_does_not_resend_same_day(env, app_config):
    settings, *_rest, services = env
    # Día 1 ya se envió en test_day1_full_pipeline: una corrida programada no debe reenviar
    s2 = settings.model_copy(update={"skip_if_already_sent": True})
    svc = services()
    calls_before = svc.tennis.http.calls_made if svc.tennis else 0
    out = run_daily(s2, app_config, svc, now=DAY1 + timedelta(hours=1))
    assert not out.telegram_sent and not out.email_sent
    # Regresión 16-oct-2026: un cron tardío ingería todo y agotaba la cuota de tenis
    # del informe de la noche. Ahora sale antes de cualquier llamada a las APIs.
    assert out.status == "skipped"
    assert (svc.tennis.http.calls_made if svc.tennis else 0) == calls_before


def test_evening_run_reports_next_day(env, app_config):
    """Fines de semana: la corrida de las 19:00 del viernes informa los partidos del sábado."""
    settings, _fb, *_rest, services = env
    fb = FakeFootballApi()  # partidos de DAY1 aún sin jugar
    tn = FakeTennisApi()
    svc = services()
    svc.football = ApiFootballClient(
        settings, transport=httpx.MockTransport(fb), sleep=lambda s: None
    )
    svc.tennis = TennisApiClient(
        settings, transport=httpx.MockTransport(tn), sleep=lambda s: None, min_interval=0
    )
    evening_before = DAY1 - timedelta(hours=12, minutes=15)  # 31-may 18:45 Bogotá
    shutil.rmtree(settings.cache_dir, ignore_errors=True)
    out = run_daily(settings, app_config, svc, now=evening_before, send=False, days_ahead=1)
    assert out.payload.report_date == DAY1.date()  # informe de los partidos del 1-jun
    assert out.payload.n_football == 2 and "Fecha: 2024-06-01" in out.markdown
    with session_scope(URL) as s:
        assert s.get(PipelineRun, out.run_id).run_date == DAY1.date()
    # El guard de no reenvío usa la fecha del INFORME (1-jun, ya enviado en test_day1)
    s2 = settings.model_copy(update={"skip_if_already_sent": True})
    again = run_daily(s2, app_config, services(), now=evening_before, send=True, days_ahead=1)
    assert again.status == "skipped" and not again.telegram_sent and not again.email_sent


def test_tennis_fixtures_have_priority_over_backfill(env, app_config):
    """Regresión 8-oct-2026: el histórico agotó la cuota y el informe salió sin tenis."""
    settings, *_rest, services = env
    tn = FakeTennisApi()
    s2 = settings.model_copy(
        update={"tennis_api_daily_limit": 8, "cache_dir": settings.cache_dir + "_tight"}
    )
    svc = services()
    svc.tennis = TennisApiClient(
        s2, transport=httpx.MockTransport(tn), sleep=lambda s: None, min_interval=0
    )
    out = run_daily(s2, app_config, svc, now=DAY1 + timedelta(minutes=30), send=False)
    assert out.payload.n_tennis("ATP") == 1  # los partidos del día llegaron pese a la cuota


def test_short_recap_of_yesterday(env, app_config, monkeypatch):
    """Resumen de ayer: lo publicado en el canal (con su regla) y, sin canal, la confianza Alta."""
    from sports_analytics.video import recap as rc

    day = DAY1.date()
    with session_scope(URL) as s:
        published = rc._published(s, day)
        assert published is not None  # el día 1 se envió al canal
        r = rc.build_recap(s, "ensemble_v1", day)
        pub_rows = rc._final_rows(s, "ensemble_v1", day, dict(published))
        settled = sum(
            1
            for items in pub_rows.values()
            if (res := max(items, key=lambda pr: pr[0].probability)[1]) is not None
            and res.outcome is not None
        )
        # Solo cuentan los publicados ya resueltos (el tenis del día 1 sigue sin resultado)
        assert (r.n if r else 0) == settled
        if r:
            assert r.source == "canal"
        for item in r.items if r else []:
            if item.label.startswith("Team01"):  # up1 terminó 2-0
                assert "2-0" in item.label
        # Sin canal: partidos de confianza Alta del modelo, todos ya resueltos
        monkeypatch.setattr(rc, "_published", lambda session, d: None)
        m = rc.build_recap(s, "ensemble_v1", day)
        rows = rc._final_rows(s, "ensemble_v1", day)
        expected = 0
        for items in rows.values():
            p, res = max(items, key=lambda pr: pr[0].probability)
            expected += p.confidence == "high" and res is not None and res.outcome is not None
        assert (m.n if m else 0) == expected
        if m:
            assert m.source == "modelo" and 0 <= m.hits <= m.n


def test_channel_results_next_morning(env, app_config):
    """Mañana siguiente: resultados de lo publicado, como respuesta al mensaje de la noche."""
    from sports_analytics.pipeline.channel_results import run_channel_results

    settings, _fb, _tn, tg_msgs, tg_photos, services = env
    day = DAY1.date()
    with session_scope(URL) as s:
        runs = s.scalars(
            select(PipelineRun).where(PipelineRun.run_type == "daily", PipelineRun.run_date == day)
        ).all()
        evening = next(
            (
                r.details["channel_message_id"]
                for r in runs
                if (r.details or {}).get("channel_message_id")
            ),
            None,
        )
    assert evening  # la noche guardó el id del mensaje del canal
    n_msgs, n_photos = len(tg_msgs), len(tg_photos)
    out = run_channel_results(
        settings, app_config, services=services(), now=DAY2 + timedelta(hours=3), day=day
    )
    # A primera hora el tenis aún no terminó: no se publica (el respaldo lo intentará)
    assert out.status == "skipped" and out.recap is not None and out.recap.pending >= 1
    assert "Todavía no hay resultados" in out.issues[-1]
    assert len(tg_photos) == n_photos and len(tg_msgs) == n_msgs
    _tn.finish_fixture()
    shutil.rmtree(settings.cache_dir, ignore_errors=True)
    out = run_channel_results(
        settings, app_config, services=services(), now=DAY2 + timedelta(hours=5), day=day
    )
    assert out.status == "sent", out.issues
    assert out.recap.n >= 1 and not any("no actualizados" in i for i in out.issues)
    new_msgs = [m for m in tg_msgs[n_msgs:] if m["chat_id"] == "@canal"]
    if len(tg_photos) > n_photos:  # con Chrome: imagen con el texto como pie
        assert b'"message_id": %d' % evening in tg_photos[-1].replace(b"\\", b"")
        assert "Así nos fue ayer".encode() in tg_photos[-1]
    else:
        assert new_msgs and new_msgs[0]["reply_parameters"]["message_id"] == evening
        assert "Así nos fue ayer" in new_msgs[0]["text"]
    # Una sola publicación por día
    again = run_channel_results(
        settings, app_config, services=services(), now=DAY2 + timedelta(hours=6), day=day
    )
    assert again.status == "skipped" and "ya publicados" in again.issues[0]

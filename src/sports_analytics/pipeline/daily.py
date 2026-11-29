"""Pipeline diario: ingesta → liquidación de resultados → modelos → informe → envío.

Diseño tolerante a fallos: cada etapa y cada competición se aíslan; los fallos se
acumulan como "incidencias" del informe y el estado final de la ejecución es
``success``, ``partial`` o ``failed`` (tabla pipeline_runs).
"""

from __future__ import annotations

import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sports_analytics.config.loader import AppConfig
from sports_analytics.config.settings import Settings
from sports_analytics.core.logging import get_logger, redact
from sports_analytics.core.timeutils import ensure_utc, local_today, now_utc, to_local
from sports_analytics.data.clients.api_football import ApiFootballClient
from sports_analytics.data.clients.tennis_api import TennisApiClient
from sports_analytics.data.schemas import FootballMatch, TennisMatch
from sports_analytics.datastake.feed import build_feed as build_datastake_feed
from sports_analytics.datastake.feed import save_feed as save_datastake_feed
from sports_analytics.datastake.feed import team_ids_for as datastake_team_ids
from sports_analytics.db import repository as repo
from sports_analytics.db.session import session_scope
from sports_analytics.evaluation.track_record import lines_record, track_record
from sports_analytics.market.odds import devig
from sports_analytics.models.football.predictor import FootballPredictor
from sports_analytics.models.outputs import MatchForecast
from sports_analytics.models.tennis.predictor import TennisPredictor
from sports_analytics.paper import registry as paper
from sports_analytics.pipeline import ingest
from sports_analytics.pipeline.calibration_state import load_calibration_state
from sports_analytics.pipeline.recalibration import load_recalibrator
from sports_analytics.pipeline.results import (
    latest_global_metrics,
    refresh_live_metrics,
    settle_predictions,
)
from sports_analytics.reporting.builder import (
    markdown_to_telegram_html,
    render_email_summary,
    render_markdown,
)
from sports_analytics.reporting.channel import render_channel_message, select_channel_forecasts
from sports_analytics.reporting.claude_narrator import ClaudeNarrator
from sports_analytics.reporting.payload import CompetitionSection, DailyReportPayload
from sports_analytics.reporting.pdf import render_pdf

log = get_logger(__name__)

FOOTBALL_HISTORY = timedelta(days=3 * 365)
TENNIS_HISTORY = timedelta(days=3 * 365)


@dataclass
class Services:
    """Dependencias inyectables (en tests se sustituyen por mocks)."""

    football: ApiFootballClient | None = None
    tennis: TennisApiClient | None = None
    narrator: ClaudeNarrator | None = None
    telegram: Any | None = None
    channel: Any | None = None  # canal público de Telegram
    email: Any | None = None


@dataclass
class DailyOutcome:
    run_id: int | None
    status: str
    payload: DailyReportPayload | None
    markdown: str = ""
    telegram_sent: bool = False
    channel_sent: bool = False
    short_sent: bool = False
    email_sent: bool = False
    narrative: bool = False
    pdf: bytes | None = None
    issues: list[str] = field(default_factory=list)


def build_services(settings: Settings) -> Services:
    svc = Services()
    if settings.api_football_key:
        svc.football = ApiFootballClient(settings)
    if settings.tennis_api_key:
        svc.tennis = TennisApiClient(settings)
    svc.narrator = ClaudeNarrator(settings)
    if settings.telegram_enabled:
        from sports_analytics.reporting.telegram import TelegramService

        svc.telegram = TelegramService(settings)
    if settings.telegram_channel_enabled:
        from sports_analytics.reporting.telegram import TelegramService

        svc.channel = TelegramService(settings, chat_id=settings.telegram_channel_id)
    if settings.email_enabled:
        from sports_analytics.reporting.email import EmailService

        svc.email = EmailService(settings)
    return svc


def _predict_football(
    session,
    settings,
    config,
    fixtures: list[tuple[FootballMatch, str]],
    as_of: datetime,
    report: ingest.IngestReport,
    payload: DailyReportPayload,
) -> list[MatchForecast]:
    mcfg = config.models
    history = repo.load_football_history(session, as_of - FOOTBALL_HISTORY)
    state = load_calibration_state(
        session,
        "football",
        mcfg.version,
        list(mcfg.football["ensemble_weights_1x2"]),
        mcfg.football["ensemble_weights_1x2"],
        mcfg.calibration,
        as_of,
    )
    predictor = FootballPredictor(
        mcfg.football,
        mcfg.recency,
        mcfg.confidence,
        mcfg.version,
        weights=state.weights,
        calibrator=state.calibrator,
        recalibrator=load_recalibrator(session, config, as_of),
    ).fit(history, as_of)
    log.info(
        "football_models_fitted",
        extra={"history": len(history), "calibrated_events": state.n_events},
    )
    teams = {m.home_team: m.display_home for m, _ in fixtures} | {
        m.away_team: m.display_away for m, _ in fixtures
    }
    repo.save_ratings(
        session,
        "football",
        [
            {
                "entity_key": k,
                "entity_name": name,
                "rating_type": "elo",
                "value": predictor.elo.rating(k),
                "matches": predictor.elo.games_played.get(k, 0),
            }
            for k, name in teams.items()
            if k in predictor.elo.ratings
        ],
        as_of,
    )

    by_comp: dict[str, CompetitionSection] = {}
    failed_comps = {
        k.split(":")[0]
        for k in report.failures
        if not k.startswith(("stats:", "football:", "tennis"))
    }
    forecasts = []
    for match, comp_name in fixtures:
        section = by_comp.setdefault(
            match.competition_key, CompetitionSection(name=comp_name, key=match.competition_key)
        )
        label = f"{match.display_home} vs {match.display_away} ({comp_name})"
        if match.kickoff_utc < as_of:
            payload.skipped.append(f"{label}: ya había comenzado al generar el informe")
            continue
        if match.status.value not in ("scheduled",):
            payload.skipped.append(f"{label}: estado {match.status.value}")
            continue
        try:
            n_home = predictor.poisson.strength(match.home_team).n_matches
            n_away = predictor.poisson.strength(match.away_team).n_matches
            if n_home == 0 or n_away == 0:
                payload.skipped.append(f"{label}: sin histórico de algún equipo")
                continue
            f = predictor.predict(match, comp_name)
            section.forecasts.append(f)
            forecasts.append(f)
        except Exception as exc:  # aislar el fallo del partido
            payload.data_issues.append(f"{label}: error del modelo ({type(exc).__name__})")
            log.exception("football_predict_failed", extra={"match": match.match_id})
    for key, section in by_comp.items():
        if not section.forecasts and key in failed_comps:
            section.unavailable_reason = "La API no respondió para esta competición."
    payload.football = [s for s in by_comp.values() if s.forecasts or s.unavailable_reason]
    return forecasts


def _predict_tennis(
    session,
    settings,
    config,
    fixtures: list[TennisMatch],
    as_of: datetime,
    payload: DailyReportPayload,
) -> list[MatchForecast]:
    mcfg = config.models
    history = repo.load_tennis_history(session, as_of - TENNIS_HISTORY)
    state = load_calibration_state(
        session,
        "tennis",
        mcfg.version,
        list(mcfg.tennis["ensemble_weights_winner"]),
        mcfg.tennis["ensemble_weights_winner"],
        mcfg.calibration,
        as_of,
    )
    predictor = TennisPredictor(
        mcfg.tennis,
        mcfg.recency,
        mcfg.confidence,
        mcfg.version,
        weights=state.weights,
        calibrator=state.calibrator,
    ).fit(history, as_of)
    log.info("tennis_models_fitted", extra={"history": len(history)})
    rows = []
    for m in fixtures:
        for key, name in ((m.player_a, m.display_a), (m.player_b, m.display_b)):
            if key in predictor.elo.overall:
                rows.append(
                    {
                        "entity_key": key,
                        "entity_name": name,
                        "rating_type": "elo",
                        "value": predictor.elo.rating(key),
                        "matches": predictor.elo.matches_played(key),
                    }
                )
                if m.surface in ("hard", "clay", "grass"):
                    rows.append(
                        {
                            "entity_key": key,
                            "entity_name": name,
                            "rating_type": f"elo_{m.surface}",
                            "value": predictor.elo.effective_surface_rating(key, m.surface),
                            "matches": predictor.elo.matches_played(key, m.surface),
                        }
                    )
    repo.save_ratings(
        session,
        "tennis",
        list({(r["entity_key"], r["rating_type"]): r for r in rows}.values()),
        as_of,
    )
    forecasts: list[MatchForecast] = []
    for m in fixtures:
        label = f"{m.display_a} vs {m.display_b} ({m.tour} {m.tournament})"
        if m.kickoff_utc < as_of:
            payload.skipped.append(f"{label}: ya había comenzado al generar el informe")
            continue
        if (
            predictor.elo.matches_played(m.player_a) == 0
            or predictor.elo.matches_played(m.player_b) == 0
        ):
            payload.skipped.append(f"{label}: sin histórico de algún jugador")
            continue
        try:
            f = predictor.predict(m)
            payload.tennis.setdefault(m.tour, []).append(f)
            forecasts.append(f)
        except Exception as exc:
            payload.data_issues.append(f"{label}: error del modelo ({type(exc).__name__})")
            log.exception("tennis_predict_failed", extra={"match": m.match_id})
    return forecasts


def run_daily(
    settings: Settings,
    config: AppConfig,
    services: Services | None = None,
    now: datetime | None = None,
    send: bool = True,
    days_ahead: int | None = None,
) -> DailyOutcome:
    """``days_ahead``: 0 = partidos de hoy; 1 = informe la noche anterior con los partidos
    de mañana (fines de semana). ``today`` es siempre el día del INFORME (los partidos)."""
    started = time.perf_counter()
    now = ensure_utc(now) if now else now_utc()
    tz = settings.tz
    ahead = settings.report_days_ahead if days_ahead is None else days_ahead
    local_day = local_today(tz, now)
    today = local_day + timedelta(days=ahead)
    svc = services or build_services(settings)
    report = ingest.IngestReport()
    payload = DailyReportPayload(
        report_date=today, generated_at=now, timezone=settings.app_timezone
    )
    issues: list[str] = []
    outcome = DailyOutcome(run_id=None, status="failed", payload=payload)
    log.info("pipeline_start", extra={"date": today.isoformat(), "dry_run": settings.dry_run})

    with session_scope(settings.database_url) as session:
        run = repo.start_run(session, "daily", today)
        session.commit()
        outcome.run_id = run.id
        # Respaldo o cron tardío con el informe ya enviado: salir ANTES de ingerir, para no
        # gastar la cuota diaria (sobre todo la de la Tennis API) del siguiente informe.
        if settings.skip_if_already_sent and repo.report_already_sent(
            session, today, exclude_run_id=run.id
        ):
            log.info("report_already_sent_skip_all", extra={"date": today.isoformat()})
            run.details = {"skipped": "already_sent", "local_time": to_local(now, tz).isoformat()}
            repo.finish_run(session, run, "skipped")
            session.commit()
            outcome.status = "skipped"
            outcome.issues = [f"Informe del {today.isoformat()} ya enviado: no se repite"]
            return outcome
        try:
            # 1) Ingesta + partidos del día
            football_fixtures: list[tuple[FootballMatch, str]] = []
            tennis_fixtures: list[TennisMatch] = []
            if svc.football:
                try:
                    coverage = ingest.sync_football(
                        session, svc.football, config, settings, report, include_stats=False
                    )
                    football_fixtures = ingest.football_fixtures_today(
                        svc.football, config, today, report
                    )
                    comp_ids = repo.ensure_competitions(session, config)
                    repo.upsert_football_matches(
                        session, [m for m, _ in football_fixtures], comp_ids
                    )
                    session.commit()
                    # Benchmark de mercado (solo evaluación): antes de la carga masiva de
                    # estadísticas para que no se quede sin presupuesto de llamadas.
                    try:
                        ingest.sync_market_odds(
                            session,
                            svc.football,
                            config,
                            settings,
                            [m.match_id for m, _ in football_fixtures],
                            now,
                            report,
                        )
                    except Exception as exc:
                        session.rollback()
                        report.failures["market"] = f"benchmark de mercado: {exc}"
                    # Córners: primero los equipos que juegan hoy, luego la carga general
                    stats_keys = ingest.stats_competition_keys(config, coverage)
                    teams_today = {
                        t for m, _ in football_fixtures for t in (m.home_team, m.away_team)
                    }
                    ingest.prioritize_team_stats(
                        session, svc.football, teams_today, stats_keys, settings, report
                    )
                    ingest.sync_football_stats(
                        session, svc.football, config, settings, coverage, report
                    )
                    try:
                        ingest.backfill_xg(
                            session, svc.football, settings.football_xg_backfill_calls, report
                        )
                    except Exception as exc:  # noqa: BLE001 - el histórico no frena el informe
                        session.rollback()
                        report.failures["xg_backfill"] = str(exc)[:200]
                    report.calls["api_football"] = svc.football.http.calls_made
                    repo.record_data_source(
                        session,
                        "api_football",
                        ok=True,
                        calls=svc.football.http.calls_made,
                        quota=svc.football.http.last_rate_headers.get(
                            "x-ratelimit-requests-remaining"
                        ),
                    )
                except Exception as exc:
                    session.rollback()
                    issues.append(f"Fútbol: ingesta fallida ({exc})")
                    repo.record_data_source(
                        session, "api_football", ok=False, calls=0, error=str(exc)[:500]
                    )
            else:
                issues.append("Fútbol: API_FOOTBALL_KEY no configurada")
            if svc.tennis:
                try:
                    # Primero los partidos del informe (prioridad); el histórico usa lo que sobre
                    tennis_fixtures = ingest.tennis_fixtures_today(
                        svc.tennis, config, today, report, session, tz
                    )
                    session.commit()
                    ingest.sync_tennis(session, svc.tennis, config, settings, local_day, report)
                    session.commit()
                except Exception as exc:
                    session.rollback()
                    issues.append(f"Tenis: ingesta fallida ({exc})")
            else:
                issues.append("Tenis: TENNIS_API_KEY no configurada")
            for key, err in report.failures.items():
                if not key.startswith(("stats:", "odds:")):
                    issues.append(f"{key}: {err[:160]}")
            n_stats_fail = sum(1 for k in report.failures if k.startswith("stats:"))
            if n_stats_fail:
                issues.append(f"Estadísticas de {n_stats_fail} partidos no disponibles")
            n_odds_fail = sum(1 for k in report.failures if k.startswith("odds:"))
            if n_odds_fail:
                issues.append(f"Mercado de referencia: {n_odds_fail} consultas fallidas")

            # 2) Resultados reales de días anteriores + métricas vivas
            settled = settle_predictions(session, now)
            refresh_live_metrics(session, now, config.models.market, config.models.version)
            session.commit()

            # 3) Modelos y predicciones (as_of = ahora: solo datos anteriores)
            forecasts: list[MatchForecast] = []
            if football_fixtures:
                forecasts += _predict_football(
                    session, settings, config, football_fixtures, now, report, payload
                )
            if tennis_fixtures:
                forecasts += _predict_tennis(
                    session, settings, config, tennis_fixtures, now, payload
                )
            n_saved = repo.save_forecasts(session, forecasts, run.id, today)
            session.commit()
            _paper_trading(session, config, forecasts, today, now, report, issues)

            # 4) Informe (números de Python; narrativa de Claude validada)
            payload.data_issues = issues + payload.data_issues
            payload.load_summary = _load_summary(report)
            payload.model_quality = [
                {
                    "sport": m.sport,
                    "model": m.model,
                    "market": m.market,
                    "n": m.n,
                    "brier": m.brier,
                    "log_loss": m.log_loss,
                    "ece": m.ece,
                }
                for m in latest_global_metrics(session)
                if m.model == config.models.version and m.n >= 30
            ]
            payload.show_btts = bool(config.models.football.get("report_btts", False))
            settled_pairs = repo.settled_predictions(session)
            payload.track_record = track_record(settled_pairs, config.models.version)
            payload.lines_record = lines_record(settled_pairs)
            narrative = svc.narrator.narrate(payload) if svc.narrator else None
            markdown = render_markdown(
                payload,
                narrative.matches if narrative else None,
                narrative.summary if narrative else None,
            )
            outcome.markdown = markdown
            try:
                outcome.pdf = render_pdf(
                    payload,
                    narrative.matches if narrative else None,
                    narrative.summary if narrative else None,
                )
            except Exception as exc:  # el PDF no debe impedir el envío del informe
                issues.append(f"PDF: {type(exc).__name__}: {exc}")
                outcome.pdf = None
            outcome.narrative = narrative is not None
            if narrative is None and svc.narrator and svc.narrator.last_error:
                issues.append(redact(f"Claude: {svc.narrator.last_error}"))
            run.report_markdown = markdown
            _datastake_feed(
                session, config, payload, forecasts, markdown, narrative, run, now, issues
            )

            # 5) Envío
            already = settings.skip_if_already_sent and repo.report_already_sent(
                session, today, exclude_run_id=run.id
            )
            if already:
                log.info("report_already_sent_today", extra={"date": today.isoformat()})
                run.details = {**(run.details or {}), "skipped_send": "already_sent_today"}
            channel_ids: list[dict] | None = None
            channel_msg_id: int | None = None
            if send and not settings.dry_run and not already:
                if svc.telegram:
                    try:
                        svc.telegram.send_daily_report(markdown_to_telegram_html(markdown))
                        outcome.telegram_sent = True
                    except Exception as exc:
                        issues.append(f"Telegram: {exc}")
                fair = (
                    _market_fair(session, config, forecasts, issues)
                    if svc.channel or settings.short_enabled
                    else {}
                )
                recap = (
                    _short_recap(session, config, local_day, issues)
                    if (svc.channel and settings.channel_image) or settings.short_enabled
                    else None
                )
                if svc.channel:
                    try:
                        selected = select_channel_forecasts(payload, fair)
                        photo_id = (
                            _channel_card(svc.channel, payload, selected, recap, issues)
                            if settings.channel_image
                            else None
                        )
                        svc.channel.send_message(
                            render_channel_message(payload, selected), parse_mode="HTML"
                        )
                        outcome.channel_sent = True
                        # La publicación de resultados de la mañana responde a este mensaje
                        text_id = getattr(svc.channel, "last_message_id", None)
                        channel_msg_id = photo_id or text_id
                        # Registro de lo publicado: base del informe mensual de transparencia
                        channel_ids = [
                            {"event_id": p.forecast.event_id, "rule": p.rule} for p in selected
                        ]
                    except Exception as exc:
                        issues.append(f"Canal de Telegram: {exc}")
                if settings.short_enabled and svc.telegram:
                    try:
                        picks = select_channel_forecasts(payload, fair)
                        outcome.short_sent = (
                            _daily_shorts(settings, payload, fair, picks, svc, recap, issues) > 0
                        )
                    except Exception as exc:  # noqa: BLE001 - el video no frena el informe
                        issues.append(redact(f"Short: {type(exc).__name__}: {exc}")[:300])
                if svc.email:
                    try:
                        svc.email.send_daily_report(
                            today.isoformat(),
                            render_email_summary(payload, narrative.summary if narrative else None),
                            outcome.pdf,
                        )
                        outcome.email_sent = True
                    except Exception as exc:
                        issues.append(f"Email: {type(exc).__name__}: {exc}")

            run.matches_found = sum(
                v for k, v in report.loaded.items() if k.endswith("fixtures_found")
            )
            run.matches_filtered = len(football_fixtures) + len(tennis_fixtures)
            run.predictions_generated = n_saved
            run.telegram_sent, run.email_sent = outcome.telegram_sent, outcome.email_sent
            run.errors = issues
            run.details = {
                "loaded": report.loaded,
                "calls": report.calls,
                "settled": settled,
                "forecasts": len(forecasts),
                "narrative": narrative is not None,
                "local_time": to_local(now, tz).isoformat(),
                **({"channel_event_ids": channel_ids} if channel_ids is not None else {}),
                **({"channel_message_id": channel_msg_id} if channel_msg_id else {}),
            }
            outcome.status = "success" if not issues else "partial"
            repo.finish_run(session, run, outcome.status)
        except Exception as exc:
            session.rollback()
            tb = traceback.format_exc()
            log.error("pipeline_failed", extra={"error": str(exc)})
            run = session.merge(run)
            run.errors = [*issues, f"FATAL: {exc}"]
            repo.finish_run(session, run, "failed")
            session.commit()
            _notify_failure(svc, settings, f"{exc}\n\n{tb[-2500:]}", send)
            outcome.issues = run.errors
            raise
    outcome.issues = issues
    log.info(
        "pipeline_end",
        extra={
            "status": outcome.status,
            "seconds": round(time.perf_counter() - started, 1),
            "football": payload.n_football,
            "atp": payload.n_tennis("ATP"),
            "wta": payload.n_tennis("WTA"),
            "telegram": outcome.telegram_sent,
            "email": outcome.email_sent,
        },
    )
    return outcome


def _paper_trading(session, config, forecasts, today, now, report, issues) -> None:
    """Registro simulado: liquida las selecciones ya jugadas y registra las nuevas con el
    precio de este momento. Nunca frena el informe."""
    pcfg = config.models.paper_trading
    if not pcfg.get("enabled"):
        return
    try:
        res = paper.settle_selections(
            session,
            lambda ids: repo.load_market_quotes(session, ids),
            now,
            lines_by_event=lambda ids: repo.load_market_lines(session, ids),
        )
        ids = [f.event_id for f in forecasts if f.sport == "football"]
        n = paper.create_selections(
            session,
            forecasts,
            repo.load_market_quotes(session, ids),
            pcfg.get("rules", []),
            config.models.market.preferred_bookmakers,
            today,
            now,
            line_quotes=repo.load_market_lines(session, ids),
            league_keys=frozenset(
                c.key for c in config.competitions.football if c.kind == "league"
            ),
        )
        session.commit()
        report.add("paper:created", n)
        report.add("paper:settled", res["settled"])
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        issues.append(f"Registro simulado: {type(exc).__name__}: {str(exc)[:160]}")


def _channel_card(channel, payload, selected, recap, issues) -> int | None:
    """Imagen de los partidos de confianza Alta antes del mensaje del canal. Devuelve el id
    del mensaje publicado (o ``None``). Si falla, se anota y el texto sale igual."""
    import tempfile
    from pathlib import Path

    try:
        from sports_analytics.video.channel_card import render_card

        with tempfile.TemporaryDirectory() as tmp:
            card = render_card(
                selected,
                payload.report_date,
                Path(tmp) / "canal.png",
                payload.timezone,
                recap=recap,
            )
            if card is None:
                return None
            only_market = all(p.rule != "modelo_alta" for p in selected)
            head = "Favoritos claros de mañana" if only_market else "Confianza Alta de mañana"
            return channel.send_photo(card, f"📊 <b>{head}</b>. El detalle, abajo 👇")
    except Exception as exc:  # noqa: BLE001 - la imagen no frena el mensaje
        issues.append(redact(f"Canal (imagen): {type(exc).__name__}: {exc}")[:300])
        return None


def _short_recap(session, config, local_day, issues):
    """Resumen de ayer (día local anterior a la ejecución) para abrir el Short."""
    from sports_analytics.video.recap import build_recap

    try:
        return build_recap(session, config.models.version, local_day - timedelta(days=1))
    except Exception as exc:  # noqa: BLE001 - sin resumen, el Short sale igual
        session.rollback()
        issues.append(f"Short: resumen de ayer no disponible ({type(exc).__name__})")
        return None


def _daily_shorts(settings, payload, fair, picks, svc, recap=None, issues=None) -> int:
    """Genera los Shorts del día (fútbol y tenis, el que tenga partidos) y los envía al chat
    personal para revisarlos y subirlos. Devuelve cuántos se enviaron."""
    from sports_analytics.video.script import build_short_script, build_tennis_script
    from sports_analytics.video.tts import GoogleTTS

    issues = issues if issues is not None else []
    n_all = sum(1 for p in picks if p.rule == "modelo_alta")
    n_tennis = sum(1 for p in picks if p.rule == "modelo_alta" and p.forecast.sport == "tennis")
    football = build_short_script(
        payload,
        fair,
        n_all,
        recap,
        settings.short_intro,
        published=[p.forecast.event_id for p in picks],
        n_published=len(picks),
    )
    tennis = build_tennis_script(
        payload,
        n_tennis,
        None if football else recap,  # el resumen va en el primer video del día
        settings.short_intro and football is None,
        payload.timezone,
    )
    tts = None
    if settings.google_tts_api_key:
        tts = GoogleTTS(settings.google_tts_api_key.get_secret_value(), settings.google_tts_voice)
    sent = 0
    try:
        for script in (s for s in (football, tennis) if s is not None):
            try:
                path, used = _render_short(settings, payload, script, tts, issues)
                label = "⚽ Short de fútbol" if script.sport == "football" else "🎾 Short de tenis"
                caption = (
                    f"{label} (plantilla: {used})\n\nTítulo:\n{script.title}\n\nDescripción:\n"
                    f"{script.description}\n\n📌 Comentario para fijar:\n{script.pinned_comment}"
                )
                svc.telegram.send_video(path, caption)
                sent += 1
            except Exception as exc:  # noqa: BLE001 - un video no frena al otro
                issues.append(redact(f"Short {script.sport}: {type(exc).__name__}: {exc}")[:300])
    finally:
        if tts:
            tts.close()
    return sent


def _render_short(settings, payload, script, tts, issues):
    """Plantillas HTML (rotan por día). Si Chrome falla, el fútbol sale con el diseño anterior."""
    import tempfile
    from pathlib import Path

    from sports_analytics.video.html_engine import render_short_html, style_for
    from sports_analytics.video.render import render_short

    out = Path(tempfile.mkdtemp()) / f"short_{script.sport}.mp4"
    style = settings.short_style or style_for(payload.report_date, script.sport)
    if settings.short_engine == "html":
        try:
            render_short_html(script, out, payload.timezone, tts, settings.short_music_file, style)
            return out, style
        except Exception as exc:  # noqa: BLE001
            if script.sport != "football":
                raise
            issues.append(
                redact(f"Short: plantilla {style} falló ({type(exc).__name__}); diseño anterior")[
                    :300
                ]
            )
    render_short(
        script, out, payload.timezone, tts, settings.short_music_file, settings.short_theme
    )
    return out, "clásica"


def _datastake_feed(session, config, payload, forecasts, markdown, narrative, run, now, issues):
    """Archivo diario para DataStake (tabla datastake_feed). Nunca frena el informe."""
    dcfg = config.models.datastake
    if not dcfg.get("enabled", True):
        return
    try:
        ids = [f.event_id for f in forecasts if f.sport == "football"]
        feed = build_datastake_feed(
            payload,
            team_ids=datastake_team_ids(session, ids),
            quotes_1x2=repo.load_market_quotes(session, ids),
            line_quotes=repo.load_market_lines(session, ids),
            preferred=config.models.market.preferred_bookmakers,
            thresholds={k: float(v) for k, v in dcfg.items() if k in ("alta_lineas", "favorito")},
            summary=narrative.summary if narrative else None,
            markdown=markdown,
            model_version=config.models.version,
        )
        # Punto de guardado: si falla, solo se deshace el archivo, no el resto de la corrida
        with session.begin_nested():
            save_datastake_feed(session, payload.report_date, feed, now, run.id)
        session.commit()
    except Exception as exc:  # noqa: BLE001 - DataStake no debe frenar el informe
        issues.append(redact(f"DataStake: {type(exc).__name__}: {exc}")[:300])


def _market_fair(session, config, forecasts, issues) -> dict[str, tuple[float, ...]]:
    """1X2 sin margen de la casa de referencia (misma lógica que el registro simulado).
    Si falla, el canal publica solo los partidos de confianza Alta."""
    try:
        ids = [f.event_id for f in forecasts if f.sport == "football"]
        out = {}
        for event_id, quotes in repo.load_market_quotes(session, ids).items():
            q = paper.reference_quote(quotes, config.models.market.preferred_bookmakers)
            if q is not None:
                out[event_id] = tuple(devig(q.prices))
        return out
    except Exception as exc:  # noqa: BLE001 - el canal no debe frenar el informe
        issues.append(f"Canal: mercado no disponible ({type(exc).__name__})")
        return {}


def _notify_failure(svc: Services, settings: Settings, message: str, send: bool) -> None:
    if not send or settings.dry_run:
        return
    for name, fn in (
        ("telegram", lambda: svc.telegram.send_error_notification(message)),
        ("email", lambda: svc.email.send_critical_error(message)),
    ):
        target = svc.telegram if name == "telegram" else svc.email
        if target is None:
            continue
        try:
            fn()
        except Exception:  # no enmascarar el error original
            log.warning("failure_notification_failed", extra={"channel": name})


LOAD_LABELS = {
    "football:statistics_priority": "Estadísticas de equipos que juegan hoy",
    "football:statistics": "Estadísticas (carga general)",
    "football:fixtures_found": "Partidos de fútbol del día (todas las ligas)",
    "football:fixtures_kept": "Partidos de fútbol en competiciones autorizadas",
    "football:market_checked": "Mercado de referencia (evaluación): partidos consultados",
    "football:market_with_prices": "Mercado de referencia (evaluación): partidos con datos",
}


def _load_summary(report: ingest.IngestReport) -> list[str]:
    football = sum(
        v for k, v in report.loaded.items() if k.startswith("football:") and k not in LOAD_LABELS
    )
    lines = [f"Partidos de fútbol actualizados: {football}"] if football else []
    lines += [
        f"{label}: {report.loaded[k]}" for k, label in LOAD_LABELS.items() if k in report.loaded
    ]
    tennis = sum(
        v
        for k, v in report.loaded.items()
        if k.startswith("tennis:") and k.endswith(("recent", "backfill"))
    )
    if tennis:
        lines.append(f"Partidos de tenis guardados: {tennis}")
    if report.calls:
        lines.append("Llamadas a APIs: " + ", ".join(f"{k} {v}" for k, v in report.calls.items()))
    return lines

"""Punto de entrada: ``sports-analytics <comando>``.

Comandos:
  check-apis   Diagnóstico de claves, plan y cobertura de las APIs.
  run-daily    Pipeline completo del día (ingesta, resultados, modelos, informe, envío).
  settle       Solo registra resultados reales y recalcula métricas.
  backtest     Backtesting walk-forward sobre el histórico de la base de datos.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from sports_analytics.config.loader import get_config
from sports_analytics.config.settings import get_settings
from sports_analytics.core.logging import configure_logging


def _check_apis(_: argparse.Namespace) -> int:
    from sports_analytics.diagnostics import run_diagnostics

    print(run_diagnostics(get_settings(), get_config()))
    return 0


def _run_daily(args: argparse.Namespace) -> int:
    from sports_analytics.pipeline.daily import run_daily

    settings = get_settings()
    if args.dry_run:
        settings = settings.model_copy(update={"dry_run": True})
    outcome = run_daily(settings, get_config(), send=not args.no_send, days_ahead=args.days_ahead)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(outcome.markdown, encoding="utf-8")
        if outcome.pdf:
            Path(args.output).with_suffix(".pdf").write_bytes(outcome.pdf)
    summary = (
        f"Estado: {outcome.status} · Telegram: {outcome.telegram_sent} · "
        f"Canal: {outcome.channel_sent} · "
        f"Email: {outcome.email_sent} · Narrativa Claude: {outcome.narrative}"
    )
    print(summary)
    for issue in outcome.issues:
        print(f"- {issue}")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        from sports_analytics.diagnostics import _escape_annotation

        text = "\n".join([summary, *[f"- {i}" for i in outcome.issues]])
        print(f"::notice title=resultado-envio::{_escape_annotation(text)}")
    return 0 if outcome.status in ("success", "partial", "skipped") else 1


def _channel_results(args: argparse.Namespace) -> int:
    from datetime import date

    from sports_analytics.pipeline.channel_results import run_channel_results

    day = date.fromisoformat(args.day) if args.day else None
    out = run_channel_results(
        get_settings(), get_config(), day=day, send=not args.no_send, preview=args.preview
    )
    r = out.recap
    summary = f"Resultados del {out.day}: {out.status}" + (
        f" · {r.hits} de {r.n} acertados, {r.pending} sin resultado" if r else ""
    )
    if args.output and r is not None:
        from sports_analytics.reporting.channel import render_results_message
        from sports_analytics.video.channel_card import render_results_card

        render_results_card(r, Path(args.output), totals=out.totals)
        Path(args.output).with_suffix(".txt").write_text(
            render_results_message(r, out.totals), encoding="utf-8"
        )
    print(summary)
    for issue in out.issues:
        print(f"- {issue}")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        from sports_analytics.diagnostics import _escape_annotation

        text = "\n".join([summary, *[f"- {i}" for i in out.issues]])
        print(f"::notice title=resultados-canal::{_escape_annotation(text)}")
    return 1 if out.status == "failed" else 0


def _nacional_short(args: argparse.Namespace) -> int:
    from pathlib import Path

    from sports_analytics.config.settings import get_settings

    settings = get_settings()
    if args.sample:  # datos inventados: prueba de diseño sin API
        from sports_analytics.video.html_engine import render_short_html
        from sports_analytics.video.nacional_script import (
            build_nacional_round_script,
            build_nacional_script,
        )
        from sports_analytics.video.sample import sample_nacional, sample_round
        from sports_analytics.video.tts import GoogleTTS

        if (settings.nacional_format or "").lower() == "fecha":
            script = build_nacional_round_script(sample_round())
        else:
            script = build_nacional_script(sample_nacional(), settings.nacional_criticism)
        tts = None
        if settings.google_tts_api_key and not args.no_voice:
            tts = GoogleTTS(
                settings.google_tts_api_key.get_secret_value(), settings.google_tts_voice
            )
        path = Path(args.output) / "nacional_ejemplo.mp4"
        render_short_html(script, path, settings.app_timezone, tts, None, "nacional")
        print(f"Video de ejemplo: {path}\n{script.title}")
        if not args.no_send and settings.telegram_bot_token:
            from sports_analytics.reporting.telegram import TelegramService

            TelegramService(settings).send_video(
                path, f"💚 Short de Nacional (EJEMPLO, datos inventados)\n\n{script.title}"
            )
        return 0
    from sports_analytics.pipeline.nacional_short import run_nacional_short

    out = run_nacional_short(
        settings, force=args.force, send=not args.no_send, out_dir=Path(args.output)
    )
    summary = f"Short de Nacional ({out.round}): {out.status}" + (
        f" · {out.title}" if out.title else ""
    )
    print(summary)
    for issue in out.issues:
        print(f"- {issue}")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        from sports_analytics.diagnostics import _escape_annotation

        text = "\n".join([summary, *[f"- {i}" for i in out.issues]])
        print(f"::notice title=nacional-short::{_escape_annotation(text)}")
    return 1 if out.status == "failed" else 0


def _settle(_: argparse.Namespace) -> int:
    from sports_analytics.db.session import session_scope
    from sports_analytics.pipeline.results import refresh_live_metrics, settle_predictions

    with session_scope(get_settings().database_url) as session:
        print(settle_predictions(session))
        cfg = get_config().models
        print(f"métricas: {refresh_live_metrics(session, None, cfg.market, cfg.version)}")
    return 0


def _backtest(args: argparse.Namespace) -> int:
    from sports_analytics.backtesting.engine import run_backtest
    from sports_analytics.core.timeutils import local_day_bounds_utc
    from sports_analytics.db import repository as repo
    from sports_analytics.db.session import session_scope

    settings, config = get_settings(), get_config()
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    since, _ = local_day_bounds_utc(start - timedelta(days=3 * 365), settings.tz)
    market = None
    with session_scope(settings.database_url) as session:
        if args.sport == "football":
            history = repo.load_football_history(session, since)
            if config.models.market.enabled:
                from sports_analytics.market.benchmark import market_probs_by_match

                market = market_probs_by_match(
                    repo.load_market_quotes(
                        session, since=local_day_bounds_utc(start, settings.tz)[0]
                    ),
                    config.models.market,
                )
        else:
            history = repo.load_tennis_history(session, since)
    names = {c.key: c.name for c in config.competitions.football}
    report = run_backtest(
        args.sport, history, config, start, end, settings.tz, args.refit_days, names, market
    )
    md = report.to_markdown(config.models.version)
    out = Path(args.output or f"reports/output/backtest_{args.sport}_{start}_{end}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    print(md)
    _publish(md, "backtest")
    return 0


def _fit_recalibration(_: argparse.Namespace) -> int:
    from sports_analytics.db.session import session_scope
    from sports_analytics.pipeline.recalibration import fit_recalibration

    with session_scope(get_settings().database_url) as session:
        result = fit_recalibration(session, get_settings(), get_config())
    md = result.to_markdown()
    print(md)
    _publish(md, "recalibracion")
    return 0


def _export_metrics(args: argparse.Namespace) -> int:
    """Backtest walk-forward de fútbol y tenis → métricas avanzadas en JSON."""
    import json

    from sports_analytics.backtesting.engine import run_backtest
    from sports_analytics.core.timeutils import local_today, now_utc
    from sports_analytics.db import repository as repo
    from sports_analytics.db.session import session_scope
    from sports_analytics.evaluation.export import football_tables, tennis_tables

    settings, config = get_settings(), get_config()
    tz = settings.tz
    end = local_today(tz) - timedelta(days=1)
    names = {c.key: c.name for c in config.competitions.football}
    since = now_utc() - timedelta(days=3 * 365)
    with session_scope(settings.database_url) as session:
        fh = repo.load_football_history(session, since)
        th = repo.load_tennis_history(session, since)
    out: dict = {
        "generated_at": now_utc().isoformat(),
        "model_version": config.models.version,
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "sections": {},
    }
    for sport, hist, days, fn in (
        ("football", fh, args.football_days, football_tables),
        ("tennis", th, args.tennis_days, tennis_tables),
    ):
        start = end - timedelta(days=days)
        bt = run_backtest(sport, hist, config, start, end, tz, args.refit_days, names)
        out["sections"][sport] = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "matches": bt.n_matches,
            "skipped": bt.n_skipped,
            "tables": fn(bt.match_rows),
        }
        print(f"{sport}: {bt.n_matches} partidos, {len(out['sections'][sport]['tables'])} tablas")
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"escrito {path}")
    return 0


def _ab_test(args: argparse.Namespace) -> int:
    """Compara la configuración en producción con la de la Fase A (mismo backtest)."""
    import json

    from sports_analytics.core.timeutils import local_today, now_utc
    from sports_analytics.db import repository as repo
    from sports_analytics.db.session import session_scope
    from sports_analytics.evaluation.ab import run_ab, to_markdown

    settings, config = get_settings(), get_config()
    end = local_today(settings.tz) - timedelta(days=1)
    start = end - timedelta(days=args.days)
    with session_scope(settings.database_url) as session:
        hist = repo.load_football_history(session, now_utc() - timedelta(days=3 * 365))
    variants = (
        json.loads(args.variants)
        if args.variants
        else {
            "actual": {},
            "fase_a": {
                "football.league_effects.enabled": True,
                "confidence.method": "favorite_probability",
            },
        }
    )
    names = {c.key: c.name for c in config.competitions.football}
    res = run_ab(hist, config, variants, start, end, settings.tz, args.refit_days, names)
    md = to_markdown(res, start, end)
    print(md)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    out.with_suffix(".md").write_text(md, encoding="utf-8")
    _publish(md, "ab-test")
    return 0


def _ingest_football(_: argparse.Namespace) -> int:
    """Solo fútbol: temporadas pendientes y estadísticas (no llama a la Tennis API)."""
    from sports_analytics.data.clients.api_football import ApiFootballClient
    from sports_analytics.db.session import session_scope
    from sports_analytics.pipeline.ingest import IngestReport, backfill_xg, sync_football

    settings, config = get_settings(), get_config()
    report = IngestReport()
    with session_scope(settings.database_url) as s:
        client = ApiFootballClient(settings)
        sync_football(s, client, config, settings, report)
        backfill_xg(s, client, settings.football_xg_backfill_calls, report)
        report.calls["api_football"] = client.http.calls_made
    lines = [f"- {k}: {v}" for k, v in sorted(report.loaded.items())]
    lines += [f"- fallo {k}: {v[:160]}" for k, v in report.failures.items()]
    lines.append(f"- llamadas API-Football: {report.calls.get('api_football')}")
    text = "\n".join(lines)
    print(text)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        from sports_analytics.diagnostics import _escape_annotation

        print(f"::notice title=ingesta-futbol::{_escape_annotation(text)}")
    return 0


def _track_record(_: argparse.Namespace) -> int:
    """Aciertos reales frente a esperados, con detalle por partido (solo lectura)."""
    from sqlalchemy import select
    from sqlalchemy.orm import aliased

    from sports_analytics.db import repository as repo
    from sports_analytics.db.models import FootballMatchRow, Team
    from sports_analytics.db.session import session_scope
    from sports_analytics.evaluation.track_record import (
        football_1x2_detail,
        lines_record,
        track_record,
    )

    version = get_config().models.version
    lines = ["# Balance de aciertos", ""]
    with session_scope(get_settings().database_url) as s:
        pairs = repo.settled_predictions(s)
        for t in track_record(pairs, version):
            lines.append(
                f"- {t['label']}: {t['hits']} de {t['n']} ({t['hit_rate']:.0%}); "
                f"esperado {t['expected_rate']:.0%}"
            )
        lines += ["", "## Goles y córners (predicho vs real)", ""]
        for t in lines_record(pairs):
            lines.append(
                f"- {t['label']}: n={t['n']} · predicho {t['predicted_rate']:.1%} · real "
                f"{t['observed_rate']:.1%} · lado más probable {t['hit_rate']:.0%} "
                f"(esperado {t['expected_rate']:.0%})"
            )
        detail = football_1x2_detail(pairs, version)
        h, a = aliased(Team), aliased(Team)
        ids = [d["event_id"] for d in detail]
        names = {
            ext: f"{hn} vs {an}"
            for ext, hn, an in s.execute(
                select(FootballMatchRow.external_id, h.name, a.name)
                .join(h, h.id == FootballMatchRow.home_team_id)
                .join(a, a.id == FootballMatchRow.away_team_id)
                .where(FootballMatchRow.external_id.in_(ids))
            )
        }
    lines += ["", "## Detalle 1X2", ""]
    for d in detail:
        lines.append(
            f"- {d['date']} · {d['competition']} · {names.get(d['event_id'], d['event_id'])}: "
            f"favorito {d['favorite']} {d['probability']:.0%} ({d['confidence']}) → "
            f"resultado {d['result']} {'✔' if d['hit'] else '✘'}"
        )
    text = "\n".join(lines)
    print(text)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        from sports_analytics.diagnostics import _escape_annotation

        chunk, n = [], 0
        for line in lines:
            chunk.append(line)
            if sum(len(x) for x in chunk) > 3500:
                n += 1
                print(f"::notice title=balance {n}::{_escape_annotation(chr(10).join(chunk))}")
                chunk = []
        if chunk:
            n += 1
            print(f"::notice title=balance {n}::{_escape_annotation(chr(10).join(chunk))}")
    return 0


def _data_audit(_: argparse.Namespace) -> int:
    """Auditoría de la base de datos (solo lectura, sin llamadas a APIs)."""
    from sqlalchemy import case, func, select

    from sports_analytics.db.models import (
        Competition,
        FootballMatchRow,
        FootballStatistics,
        TennisMatchRow,
    )
    from sports_analytics.db.session import session_scope

    lines = ["# Auditoría de datos", "", "## Tenis", ""]
    with session_scope(get_settings().database_url) as s:
        t = TennisMatchRow
        rows = s.execute(
            select(
                t.tour,
                func.count(),
                func.sum(case((t.status == "finished", 1), else_=0)),
                func.sum(case((t.winner == "A", 1), else_=0)),
                func.sum(case((t.winner == "B", 1), else_=0)),
                func.sum(case((t.retired.is_(True), 1), else_=0)),
                func.min(t.kickoff_utc),
                func.max(t.kickoff_utc),
            ).group_by(t.tour)
        ).all()
        lines += [
            "| Circuito | Partidos | Terminados | Gana jugador 1 | Gana jugador 2 | "
            "Retiros | Desde | Hasta |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in rows:
            lines.append("| " + " | ".join(str(v)[:10] for v in r) + " |")
        players = s.execute(
            select(
                func.count(func.distinct(t.player_a_id)), func.count(func.distinct(t.player_b_id))
            )
        ).one()
        lines += [
            "",
            f"Jugadores distintos como jugador 1: {players[0]} · como jugador 2: {players[1]}",
        ]
        by_surface = s.execute(select(t.surface, func.count()).group_by(t.surface)).all()
        lines.append("Superficies: " + ", ".join(f"{a}={b}" for a, b in by_surface))
        month = func.to_char(t.kickoff_utc, "YYYY-MM").label("mes")
        by_month = s.execute(select(month, func.count()).group_by("mes").order_by("mes")).all()
        lines.append("Partidos por mes: " + ", ".join(f"{a}={b}" for a, b in by_month))

        lines += ["", "## Fútbol", ""]
        f, st = FootballMatchRow, FootballStatistics
        fr = s.execute(
            select(
                Competition.name,
                func.count(f.id),
                func.sum(case((f.status == "finished", 1), else_=0)),
                func.sum(case((st.available.is_(True), 1), else_=0)),
                func.sum(case((st.home_xg.is_not(None), 1), else_=0)),
                func.sum(case((f.neutral_venue.is_(True), 1), else_=0)),
            )
            .join(Competition, Competition.id == f.competition_id)
            .outerjoin(st, st.match_id == f.id)
            .group_by(Competition.name)
            .order_by(func.count(f.id).desc())
        ).all()
        lines += [
            "| Competición | Partidos | Terminados | Con estadísticas | Con xG | Sede neutral |",
            "|---|---|---|---|---|---|",
        ]
        for r in fr:
            lines.append("| " + " | ".join(str(v) for v in r) + " |")
    md = "\n".join(lines)
    print(md)
    _publish(md, "auditoria")
    return 0


def _market_benchmark(_: argparse.Namespace) -> int:
    """Predicciones reales del informe diario (ya liquidadas) frente al mercado."""
    from sports_analytics.db.session import session_scope
    from sports_analytics.market.benchmark import (
        divergence_markdown,
        divergence_table,
        summarize,
        to_markdown,
    )
    from sports_analytics.pipeline.results import live_market_pairs

    cfg = get_config().models
    with session_scope(get_settings().database_url) as session:
        pairs = live_market_pairs(session, cfg.market, cfg.version)
    md = "\n".join(
        to_markdown(
            summarize(pairs, cfg.market.bootstrap_samples),
            "Informe diario vs mercado (predicciones reales liquidadas)",
            "modelo a la hora del informe; mercado con el último precio previo al inicio",
        )
        + divergence_markdown(divergence_table(pairs))
    )
    print(md)
    _publish(md, "benchmark-mercado")
    return 0


def _export_live(args: argparse.Namespace) -> int:
    """Partidos reales del informe ya jugados (modelo final + mercado), para la hoja."""
    import json

    from sqlalchemy import select
    from sqlalchemy.orm import aliased

    from sports_analytics.core.timeutils import to_local
    from sports_analytics.db import repository as repo
    from sports_analytics.db.models import FootballMatchRow, Team
    from sports_analytics.db.session import session_scope
    from sports_analytics.market.benchmark import EVENT_INDEX
    from sports_analytics.market.odds import overround

    settings, cfg = get_settings(), get_config().models
    rows_out = []
    with session_scope(settings.database_url) as s:
        preds: dict[str, dict] = {}
        for p, _r in repo.settled_predictions(s, sport="football"):
            key = p.event_id
            e = preds.setdefault(
                key, {"date": p.prediction_date, "p": [None] * 3, "o25": None, "comp": None}
            )
            if p.prediction_date > e["date"]:
                e.update(date=p.prediction_date, p=[None] * 3, o25=None)
            if p.prediction_date != e["date"]:
                continue
            e["comp"] = p.competition
            if p.market == "1x2" and p.model == cfg.version and p.event in EVENT_INDEX:
                e["p"][EVENT_INDEX[p.event]] = p.probability
            elif p.market == "goals_total" and p.line_key == "2.5":
                e["o25"] = p.probability
        ids = [k for k, e in preds.items() if None not in e["p"]]
        h, a = aliased(Team), aliased(Team)
        matches = {
            m.external_id: (m, hn, an)
            for m, hn, an in s.execute(
                select(FootballMatchRow, h.name, a.name)
                .join(h, h.id == FootballMatchRow.home_team_id)
                .join(a, a.id == FootballMatchRow.away_team_id)
                .where(FootballMatchRow.external_id.in_(ids))
            )
        }
        quotes = repo.load_market_quotes(s, ids)
        for ext in ids:
            if ext not in matches:
                continue
            m, hn, an = matches[ext]
            if m.home_goals is None or m.status != "finished":
                continue
            e = preds[ext]
            ref = None
            qs = quotes.get(ext) or []
            by_id = {q.bookmaker_id: q for q in qs}
            ref = next((by_id[b] for b in cfg.market.preferred_bookmakers if b in by_id), None)
            if ref is None and qs:
                ref = min(qs, key=lambda q: overround(q.prices))
            rows_out.append(
                {
                    "kickoff_local": to_local(m.kickoff_utc, settings.tz).date().isoformat(),
                    "report_date": e["date"].isoformat(),
                    "competition": e["comp"],
                    "match": f"{hn} vs {an}",
                    "p": [round(x, 4) for x in e["p"]],
                    "goals": [m.home_goals, m.away_goals],
                    "p_over25": round(e["o25"], 4) if e["o25"] is not None else None,
                    "market": (
                        {"bookmaker": ref.bookmaker_name, "prices": list(ref.prices)}
                        if ref
                        else None
                    ),
                }
            )
    rows_out.sort(key=lambda r: (r["kickoff_local"], r["competition"], r["match"]))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows_out, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"{len(rows_out)} partidos → {out}")
    return 0


def _export_paper(args: argparse.Namespace) -> int:
    """Registro simulado para la hoja: todas las filas y el bloque a actualizar."""
    import json

    from sports_analytics.core.timeutils import now_utc
    from sports_analytics.db.session import session_scope
    from sports_analytics.paper.registry import export_rows, sheet_updates

    settings = get_settings()
    with session_scope(settings.database_url) as s:
        rows = export_rows(s, settings.tz)
    since = now_utc() - timedelta(days=args.days)
    block = sheet_updates(rows, since, args.tab)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "latest.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8"
    )
    (out / "sheet_update.json").write_text(
        json.dumps(
            {"generated_at": now_utc().isoformat(), "total_rows": len(rows), "block": block},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    n_block = len(block["formulas"]) if block else 0
    print(f"{len(rows)} selecciones; bloque a actualizar: {n_block} filas")
    return 0


def _export_datastake(args: argparse.Namespace) -> int:
    """Copia del archivo diario de DataStake (el más reciente) para la rama metrics-data."""
    import json

    from sqlalchemy import select

    from sports_analytics.db.models import DatastakeFeed
    from sports_analytics.db.session import session_scope

    settings = get_settings()
    with session_scope(settings.database_url) as s:
        row = s.scalars(select(DatastakeFeed).order_by(DatastakeFeed.report_date.desc())).first()
        if row is None:
            print("Sin archivo diario todavía")
            return 0
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(row.payload, ensure_ascii=False, indent=1), encoding="utf-8")
        n = len(row.payload.get("futbol", [])), len(row.payload.get("tenis", []))
        print(f"Archivo del {row.report_date}: {n[0]} partidos de fútbol, {n[1]} de tenis -> {out}")
    return 0


def _datastake_grant(_: argparse.Namespace) -> int:
    """Crea o actualiza el rol de solo lectura de DataStake (contraseña en DATASTAKE_RO_PASSWORD)."""
    import os

    from sports_analytics.datastake.access import ROLE, grant_access
    from sports_analytics.db.session import get_engine

    settings = get_settings()
    password = os.environ.get("DATASTAKE_RO_PASSWORD")
    try:
        with get_engine(settings.database_url).begin() as conn:
            views = grant_access(conn, password)
    except ValueError as exc:
        print(f"No se cambió nada: {exc}")
        return 2
    print(f"Rol {ROLE} listo: solo lectura sobre {', '.join(views) or '(ninguna vista)'}")
    return 0


def _historical_odds(args: argparse.Namespace) -> int:
    """Descarga cuotas de cierre de football-data.co.uk y prueba patrones (sin APIs propias)."""
    import json
    from pathlib import Path

    import httpx

    from sports_analytics.market import history

    cache = Path(args.cache_dir)
    cache.mkdir(parents=True, exist_ok=True)

    def get(url: str) -> str | None:
        f = cache / url.split("football-data.co.uk/")[-1].replace("/", "_")
        if f.exists():
            return f.read_text(encoding="utf-8")
        try:
            r = httpx.get(url, timeout=60, follow_redirects=True)
        except httpx.HTTPError:
            return None
        if r.status_code != 200 or not r.content:
            return None
        text = r.content.decode("utf-8-sig", errors="replace")
        f.write_text(text, encoding="utf-8")
        return text

    seasons = history.season_codes(args.first_season, args.last_season)
    df, missing = history.download_history(get, seasons)
    res = history.analyze(df, recent_from=args.recent_from)
    res["missing_files"] = missing
    out = Path(args.output)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    out.with_suffix(".md").write_text(history.to_markdown(res), encoding="utf-8")
    print(f"Partidos: {res['matches']} · ficheros que faltan: {len(missing)} · {out}")
    return 0


def _market_patterns(_: argparse.Namespace) -> int:
    """Reglas sistemáticas sobre precios reales guardados (investigación, sin APIs)."""
    from sqlalchemy import select

    from sports_analytics.db import repository as repo
    from sports_analytics.db.models import Competition, FootballMatchRow
    from sports_analytics.db.session import session_scope
    from sports_analytics.market.benchmark import EVENT_INDEX
    from sports_analytics.market.patterns import priced_match, to_markdown

    cfg = get_config().models
    with session_scope(get_settings().database_url) as s:
        quotes = repo.load_market_quotes(s)
        rows = s.execute(
            select(FootballMatchRow, Competition.name)
            .join(Competition, Competition.id == FootballMatchRow.competition_id)
            .where(
                FootballMatchRow.external_id.in_(list(quotes)),
                FootballMatchRow.status == "finished",
                FootballMatchRow.home_goals.is_not(None),
            )
        ).all()
        # Predicción del informe (modelo final, la más reciente por partido)
        model: dict[str, dict] = {}
        for p, _r in repo.settled_predictions(s, sport="football"):
            if p.market != "1x2" or p.model != cfg.version or p.event not in EVENT_INDEX:
                continue
            e = model.setdefault(p.event_id, {"date": p.prediction_date, "p": [None] * 3})
            if p.prediction_date > e["date"]:
                e.update(date=p.prediction_date, p=[None] * 3)
            if p.prediction_date == e["date"]:
                e["p"][EVENT_INDEX[p.event]] = p.probability
                e["conf"] = p.confidence
        matches = []
        for m, comp in rows:
            y = 0 if m.home_goals > m.away_goals else 1 if m.home_goals == m.away_goals else 2
            e = model.get(m.external_id)
            probs = tuple(e["p"]) if e and None not in e["p"] else None
            pm = priced_match(
                m.external_id,
                comp,
                quotes[m.external_id],
                y,
                cfg.market.preferred_bookmakers,
                probs,
                e.get("conf") if e else None,
            )
            if pm:
                matches.append(pm)
    md = to_markdown(matches)
    print(md)
    _publish(md, "patrones-mercado")
    return 0


def _publish(md: str, title: str) -> None:
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md + "\n")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        from sports_analytics.diagnostics import emit_annotations

        emit_annotations(md)


def _short_sample(args: argparse.Namespace) -> int:
    """Shorts de ejemplo (sin base de datos): prueba de diseño, voz y envío."""
    from datetime import date
    from pathlib import Path

    from sports_analytics.config.settings import get_settings
    from sports_analytics.video.html_engine import render_short_html, style_for
    from sports_analytics.video.render import render_short
    from sports_analytics.video.sample import FAVORITE_FAIR, sample_payload, sample_recap
    from sports_analytics.video.script import build_short_script, build_tennis_script
    from sports_analytics.video.tts import GoogleTTS

    settings = get_settings()
    payload, fair, n_high = sample_payload()
    if not args.open_match:  # formato actual: favorito claro del mercado
        fair = {**fair, **FAVORITE_FAIR}
    recap = None if args.no_recap else sample_recap()
    intro = args.intro or settings.short_intro
    scripts = []
    if args.sport in ("football", "both"):
        scripts.append(
            build_short_script(
                payload, fair, n_high, recap, intro, ["ej2"], n_published=5, host=args.host
            )
        )
    if args.sport in ("tennis", "both"):
        first = not scripts
        scripts.append(
            build_tennis_script(
                payload, 2, recap if first else None, intro and first, payload.timezone
            )
        )
    tts = None
    if settings.google_tts_api_key and not args.no_voice:
        tts = GoogleTTS(settings.google_tts_api_key.get_secret_value(), settings.google_tts_voice)
    base = Path(args.output)
    svc = None
    if args.send:
        from sports_analytics.reporting.telegram import TelegramService

        svc = TelegramService(settings)
    for script in scripts:
        out = base.with_name(f"{base.stem}_{script.sport}{base.suffix or '.mp4'}")
        engine = args.engine or settings.short_engine
        if engine == "html":
            style = args.style or settings.short_style or style_for(date.today(), script.sport)
            render_short_html(script, out, payload.timezone, tts, settings.short_music_file, style)
        else:
            style = "clásica"
            render_short(
                script,
                out,
                payload.timezone,
                tts,
                settings.short_music_file,
                args.theme or settings.short_theme,
            )
        print(f"Video: {out} · plantilla: {style} · voz: {'sí' if tts else 'no'}")
        if svc:
            svc.send_video(
                out,
                f"🎬 Short de prueba ({script.sport}, plantilla {style})\n\n{script.title}\n\n"
                f"{script.description}\n\n📌 Comentario para fijar:\n{script.pinned_comment}",
            )
            print("Enviado por Telegram")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sports-analytics",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-apis", help="Verifica claves, plan y cobertura").set_defaults(
        func=_check_apis
    )

    daily = sub.add_parser("run-daily", help="Pipeline diario completo")
    daily.add_argument("--dry-run", action="store_true", help="No envía Telegram/Email")
    daily.add_argument("--no-send", action="store_true", help="Genera el informe sin enviarlo")
    daily.add_argument("--output", help="Ruta donde guardar el informe en Markdown")
    daily.add_argument(
        "--days-ahead",
        type=int,
        default=None,
        help="0 = partidos de hoy; 1 = partidos de mañana (informe la noche anterior)",
    )
    daily.set_defaults(func=_run_daily)

    sh = sub.add_parser("short-sample", help="Short de ejemplo (diseño, voz y envío)")
    sh.add_argument("--output", default="data/short_prueba.mp4")
    sh.add_argument("--no-voice", action="store_true", help="Sin Google TTS")
    sh.add_argument("--send", action="store_true", help="Enviar al chat personal")
    sh.add_argument("--no-recap", action="store_true", help="Sin el resumen de ayer")
    sh.add_argument(
        "--open-match", action="store_true", help="Formato anterior: el partido más abierto"
    )
    sh.add_argument("--host", action="store_true", help="Con Leo, el presentador dibujado")
    sh.add_argument("--intro", action="store_true", help="Con la presentación del canal")
    sh.add_argument("--theme", default=None, help="Paleta del diseño anterior (motor pillow)")
    sh.add_argument("--sport", choices=["football", "tennis", "both"], default="both")
    sh.add_argument("--style", default=None, help="Plantilla: cuaderno, pizarra, marcador o cancha")
    sh.add_argument("--engine", choices=["html", "pillow"], default=None)
    sh.set_defaults(func=_short_sample)

    na = sub.add_parser("nacional-short", help="Short semanal de Atlético Nacional")
    na.add_argument("--force", action="store_true", help="Genera aunque hoy no toque")
    na.add_argument("--no-send", action="store_true", help="No lo envía a Telegram")
    na.add_argument("--sample", action="store_true", help="Datos de ejemplo (sin API)")
    na.add_argument("--no-voice", action="store_true", help="Sin voz (solo con --sample)")
    na.add_argument("--output", default="data", help="Carpeta del MP4")
    na.set_defaults(func=_nacional_short)
    cr = sub.add_parser("channel-results", help="Resultados de ayer en el canal (mañana)")
    cr.add_argument("--day", help="Día de los partidos (AAAA-MM-DD); por defecto, ayer")
    cr.add_argument("--no-send", action="store_true", help="No publica en el canal")
    cr.add_argument(
        "--preview", action="store_true", help="Lo envía a tu chat personal, no al canal"
    )
    cr.add_argument("--output", help="Guarda la imagen (PNG) y el texto (.txt) para revisarlos")
    cr.set_defaults(func=_channel_results)
    sub.add_parser("settle", help="Registra resultados y recalcula métricas").set_defaults(
        func=_settle
    )

    bt = sub.add_parser("backtest", help="Backtesting walk-forward")
    bt.add_argument("--sport", choices=["football", "tennis"], required=True)
    bt.add_argument("--start", required=True, help="YYYY-MM-DD")
    bt.add_argument("--end", required=True, help="YYYY-MM-DD")
    bt.add_argument("--refit-days", type=int, default=7)
    bt.add_argument("--output")
    bt.set_defaults(func=_backtest)

    ex = sub.add_parser("export-metrics", help="Métricas avanzadas (JSON) para la hoja")
    ex.add_argument("--football-days", type=int, default=150)
    ex.add_argument("--tennis-days", type=int, default=180)
    ex.add_argument("--refit-days", type=int, default=7)
    ex.add_argument("--output", default="reports/metrics/metrics.json")
    ex.set_defaults(func=_export_metrics)

    ab = sub.add_parser("ab-test", help="Backtest A/B: configuración anterior vs actual")
    ab.add_argument("--days", type=int, default=150)
    ab.add_argument("--refit-days", type=int, default=7)
    ab.add_argument("--output", default="reports/metrics/ab.json")
    ab.add_argument(
        "--variants",
        default=None,
        help='JSON {"nombre": {"ruta.con.puntos": valor}}; la primera es la referencia',
    )
    ab.set_defaults(func=_ab_test)

    sub.add_parser("ingest-football", help="Carga solo fútbol (sin Tennis API)").set_defaults(
        func=_ingest_football
    )

    pp = sub.add_parser("export-paper", help="Registro simulado (JSON para la hoja)")
    pp.add_argument("--output-dir", default="reports/paper")
    pp.add_argument("--days", type=int, default=3, help="filas creadas o liquidadas en N días")
    pp.add_argument("--tab", default="Registro simulado")
    pp.set_defaults(func=_export_paper)

    ds = sub.add_parser("export-datastake", help="Archivo diario de DataStake (el más reciente)")
    ds.add_argument("--output", default="reports/datastake/latest.json")
    ds.set_defaults(func=_export_datastake)

    sub.add_parser(
        "datastake-grant", help="Rol de solo lectura de DataStake (DATASTAKE_RO_PASSWORD)"
    ).set_defaults(func=_datastake_grant)

    lv = sub.add_parser("export-live", help="Partidos reales del informe (JSON para la hoja)")
    lv.add_argument("--output", default="reports/metrics/live.json")
    lv.set_defaults(func=_export_live)

    sub.add_parser(
        "market-patterns", help="Reglas sistemáticas sobre precios reales (sin APIs)"
    ).set_defaults(func=_market_patterns)

    ho = sub.add_parser(
        "historical-odds", help="Patrones en cuotas de cierre históricas (football-data.co.uk)"
    )
    ho.add_argument("--first-season", type=int, default=2012)
    ho.add_argument("--last-season", type=int, default=2025)
    ho.add_argument("--recent-from", default="2022/23")
    ho.add_argument("--cache-dir", default=".cache/football-data")
    ho.add_argument("--output", default="history.json")
    ho.set_defaults(func=_historical_odds)

    sub.add_parser("track-record", help="Aciertos reales vs esperados (sin APIs)").set_defaults(
        func=_track_record
    )

    sub.add_parser("data-audit", help="Auditoría de la base de datos (sin APIs)").set_defaults(
        func=_data_audit
    )

    sub.add_parser(
        "fit-recalibration", help="Ajusta y valida la recalibración 1X2 (walk-forward)"
    ).set_defaults(func=_fit_recalibration)

    sub.add_parser(
        "market-benchmark", help="Compara las predicciones liquidadas con el mercado"
    ).set_defaults(func=_market_benchmark)
    return parser


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

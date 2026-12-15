"""Comandos de la CLI: el diario imprime el resumen del envío y guarda el informe."""

import pytest

from sports_analytics import cli
from sports_analytics.pipeline import daily


def test_run_daily_prints_summary_and_saves_report(monkeypatch, tmp_path, capsys):
    outcome = daily.DailyOutcome(
        run_id=1, status="success", payload=None, markdown="# Informe", telegram_sent=True
    )
    monkeypatch.setattr(daily, "run_daily", lambda *a, **k: outcome)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    path = tmp_path / "daily.md"
    args = cli.build_parser().parse_args(["run-daily", "--output", str(path)])
    assert args.func(args) == 0
    assert "Telegram: True" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == "# Informe"


@pytest.mark.parametrize("command", ["short-sample", "nacional-short", "channel-results"])
def test_video_and_channel_commands_are_gone(command):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([command])

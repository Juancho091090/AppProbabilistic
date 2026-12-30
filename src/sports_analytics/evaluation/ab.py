"""Experimentos A/B de configuración sobre el mismo backtest walk-forward.

Cada variante es un conjunto de cambios sobre ``models.yaml`` con rutas con puntos,
p. ej. ``{"football.league_effects.enabled": False}``. Todas se evalúan con los mismos
partidos y el mismo periodo, así que las diferencias son atribuibles al cambio.
"""

from __future__ import annotations

import copy
from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from sports_analytics.backtesting.engine import run_backtest
from sports_analytics.config.loader import AppConfig, ModelsConfig
from sports_analytics.evaluation import scores as sc
from sports_analytics.evaluation.export import CONF_LABEL

BOOTSTRAP_SAMPLES = 2000
SHORT_REST_DAYS = 4.0  # menos de 4 días desde el partido anterior
HIGH_LOAD_MATCHES = 4  # partidos en los 14 días previos


def with_overrides(config: AppConfig, overrides: dict[str, Any]) -> AppConfig:
    data = copy.deepcopy(config.models.model_dump())
    for path, value in overrides.items():
        node = data
        *parents, leaf = path.split(".")
        for key in parents:
            node = node.setdefault(key, {})
        node[leaf] = value
    return config.model_copy(update={"models": ModelsConfig(**data)})


def _line_brier(rows: Sequence[dict], key: str, total: str, line: float) -> float:
    pairs = [(r[key][line], float(r[total] > line)) for r in rows if r.get(key) and line in r[key]]
    return float(np.mean([(p - y) ** 2 for p, y in pairs])) if pairs else float("nan")


def _line_mean(rows: Sequence[dict], key: str, line: float) -> float:
    vals = [r[key][line] for r in rows if r.get(key) and line in r[key]]
    return float(np.mean(vals)) if vals else float("nan")


def _summary(rows: Sequence[dict]) -> dict[str, Any]:
    p = np.array([r["p"] for r in rows])
    y = np.array([r["y"] for r in rows])
    clim = np.bincount(y, minlength=3) / len(y)
    pc = np.tile(clim, (len(y), 1))
    pooled_p, pooled_y = p.ravel(), np.eye(3)[y].ravel()
    out = {
        "n": len(y),
        "rps": sc.rps(p, y),
        "rpss": sc.skill(sc.rps(p, y), sc.rps(pc, y)),
        "logloss": sc.log_loss_multiclass(p, y),
        "brier": sc.brier_multiclass(p, y),
        "fav": sc.favorite_accuracy(p, y),
        "ece": sc.ece(pooled_p, pooled_y),
        "goals25_brier": _line_brier(rows, "goal_lines", "goals", 2.5),
        "goals25_pred": _line_mean(rows, "goal_lines", 2.5),
        "goals25_real": float(np.mean([r["goals"] > 2.5 for r in rows])),
        "home_pred": float(p[:, 0].mean()),
        "home_real": float((y == 0).mean()),
    }
    comp: dict[str, list[int]] = defaultdict(list)
    conf: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        comp[r["competition"]].append(i)
        conf[r["confidence"]].append(i)
    out["by_competition"] = {
        c: {
            "n": len(ix),
            "rps": sc.rps(p[ix], y[ix]),
            "home_pred": float(p[ix, 0].mean()),
            "home_real": float((y[ix] == 0).mean()),
            "goals_exp": float(np.mean([rows[i]["xg"] for i in ix])),
            "goals_real": float(np.mean([rows[i]["goals"] for i in ix])),
        }
        for c, ix in comp.items()
    }
    out["by_confidence"] = {
        CONF_LABEL.get(c, c): {
            "n": len(ix),
            "share": len(ix) / len(y),
            "fav": sc.favorite_accuracy(p[ix], y[ix]),
            "rps": sc.rps(p[ix], y[ix]),
        }
        for c, ix in conf.items()
    }
    return out


def paired_difference(rows: Sequence[dict], base: Sequence[dict], seed: int = 0) -> dict[str, Any]:
    """Diferencia media (variante − referencia) por partido e IC 95 % por bootstrap pareado."""
    y = np.array([r["y"] for r in rows])
    if len(rows) != len(base) or any(
        r["y"] != b["y"] or r["kickoff"] != b["kickoff"] for r, b in zip(rows, base, strict=True)
    ):
        raise ValueError("Las variantes deben evaluar los mismos partidos")
    p, q = (np.array([r["p"] for r in x]) for x in (rows, base))
    onehot = np.eye(3)[y]
    i = np.arange(len(y))

    def rps_each(z: np.ndarray) -> np.ndarray:
        return (((np.cumsum(z - onehot, axis=1))[:, :-1]) ** 2).sum(axis=1) / 2

    diffs = {
        "rps": rps_each(p) - rps_each(q),
        "logloss": np.log(np.clip(q[i, y], sc.EPS, 1)) - np.log(np.clip(p[i, y], sc.EPS, 1)),
    }
    rng = np.random.default_rng(seed)
    idx = [rng.integers(0, len(y), len(y)) for _ in range(BOOTSTRAP_SAMPLES)]
    out = {}
    for k, d in diffs.items():
        lo, hi = np.percentile([d[s].mean() for s in idx], [2.5, 97.5])
        out[k] = {"diff": float(d.mean()), "low": float(lo), "high": float(hi)}
    return out


def _year_end(r: dict) -> bool:
    k = r["kickoff"]
    return (k.month == 12 and k.day >= 15) or (k.month == 1 and k.day <= 10)


def rest_segments(results: dict[str, Sequence[dict]]) -> list[dict[str, Any]]:
    """Favoritos (según la referencia) por descanso y carga, con las métricas de cada variante."""
    base = results[next(iter(results))]
    fav = [0 if r["p"][0] >= r["p"][2] else 2 for r in base]

    def side(i: int, rival: bool = False) -> dict:
        home = (fav[i] == 0) != rival
        return base[i]["rest"]["home" if home else "away"]

    def short(t: dict) -> bool:
        return t["days"] is not None and t["days"] < SHORT_REST_DAYS

    days = f"{SHORT_REST_DAYS:.0f}"
    tests = {
        "Todos": lambda i: True,
        f"Favorito con < {days} días de descanso": lambda i: short(side(i)),
        f"Solo el favorito con < {days} días": lambda i: (
            short(side(i)) and not short(side(i, rival=True))
        ),
        f"Solo el rival con < {days} días": lambda i: (
            short(side(i, rival=True)) and not short(side(i))
        ),
        f"Favorito con {HIGH_LOAD_MATCHES}+ partidos en la ventana": lambda i: (
            side(i)["matches"] >= HIGH_LOAD_MATCHES
        ),
        "Fin de año (15-dic a 10-ene)": lambda i: _year_end(base[i]),
        f"Fin de año y favorito con < {days} días": lambda i: _year_end(base[i]) and short(side(i)),
    }
    out = []
    for label, test in tests.items():
        ix = [i for i in range(len(base)) if test(i)]
        if not ix:
            continue
        y = np.array([base[i]["y"] for i in ix])
        row: dict[str, Any] = {
            "segment": label,
            "n": len(ix),
            "fav_real": float(np.mean([base[i]["y"] == fav[i] for i in ix])),
            "variants": {},
        }
        for name, rows in results.items():
            p = np.array([rows[i]["p"] for i in ix])
            row["variants"][name] = {
                "fav_pred": float(np.mean([rows[i]["p"][fav[i]] for i in ix])),
                "rps": sc.rps(p, y),
                "logloss": sc.log_loss_multiclass(p, y),
            }
        out.append(row)
    return out


def run_ab(
    history,
    config: AppConfig,
    variants: dict[str, dict[str, Any]],
    start: date,
    end: date,
    tz: ZoneInfo,
    refit_days: int,
    names: dict[str, str],
) -> dict[str, Any]:
    results = {}
    rows: dict[str, list[dict]] = {}
    for name, overrides in variants.items():
        cfg = with_overrides(config, overrides)
        bt = run_backtest("football", history, cfg, start, end, tz, refit_days, names)
        results[name] = {"overrides": overrides, **_summary(bt.match_rows)}
        rows[name] = bt.match_rows
        coefs = [r["rest_coefficients"] for r in bt.match_rows if r.get("rest_coefficients")]
        if coefs:
            results[name]["rest_coefficients"] = coefs[-1]  # último reentrenamiento
    base = next(iter(rows))
    for name in list(rows)[1:]:
        results[name]["vs_base"] = paired_difference(rows[name], rows[base])
    results[base]["rest_segments"] = rest_segments(rows)
    return results


def _difference_markdown(results: dict[str, Any], base: str) -> list[str]:
    rows = [(n, r["vs_base"]) for n, r in results.items() if r.get("vs_base")]
    if not rows:
        return []
    lines = [
        "",
        f"## Diferencia con {base} (negativo = mejor; IC 95 % pareado)",
        "",
        "| Variante | Δ RPS | IC 95 % | Δ log-loss | IC 95 % |",
        "|---|---|---|---|---|",
    ]
    for n, d in rows:
        cells = [
            f"{d[k]['diff']:+.5f} | [{d[k]['low']:+.5f}, {d[k]['high']:+.5f}]"
            for k in ("rps", "logloss")
        ]
        lines.append(f"| {n} | " + " | ".join(cells) + " |")
    return lines


def _rest_markdown(results: dict[str, Any], base: str) -> list[str]:
    segments = results[base].get("rest_segments") or []
    if not segments:
        return []
    names = list(segments[0]["variants"])
    lines = [
        "",
        f"## Favoritos por descanso y carga (favorito según {base})",
        "",
        "| Segmento | Partidos | Ganó el favorito | "
        + " | ".join(f"Predicho {n}" for n in names)
        + " | "
        + " | ".join(f"RPS {n}" for n in names)
        + " | "
        + " | ".join(f"Log-loss {n}" for n in names)
        + " |",
        "|---|---|---|" + "---|" * (3 * len(names)),
    ]
    for s in segments:
        v = s["variants"]
        lines.append(
            f"| {s['segment']} | {s['n']} | {s['fav_real']:.1%} | "
            + " | ".join(f"{v[n]['fav_pred']:.1%}" for n in names)
            + " | "
            + " | ".join(f"{v[n]['rps']:.4f}" for n in names)
            + " | "
            + " | ".join(f"{v[n]['logloss']:.4f}" for n in names)
            + " |"
        )
    for n, r in results.items():
        if r.get("rest_coefficients"):
            coefs = ", ".join(f"{k} {c:+.2%}" for k, c in r["rest_coefficients"].items())
            lines += ["", f"Efecto en goles por unidad · {n}: {coefs}"]
    return lines


def to_markdown(results: dict[str, Any], start: date, end: date) -> str:
    names = list(results)
    base = names[0]
    lines = [f"# Experimento A/B · fútbol · {start} → {end}", ""]
    for n in names:
        lines.append(f"- **{n}**: {results[n]['overrides'] or 'configuración actual'}")
    lines += [
        "",
        "## Global",
        "",
        "| Métrica | " + " | ".join(names) + " |",
        "|---|" + "---|" * len(names),
    ]
    fmt = {
        "n": "{:.0f}",
        "rps": "{:.4f}",
        "rpss": "{:.1%}",
        "logloss": "{:.4f}",
        "brier": "{:.4f}",
        "fav": "{:.1%}",
        "ece": "{:.4f}",
        "goals25_brier": "{:.4f}",
        "goals25_pred": "{:.1%}",
        "goals25_real": "{:.1%}",
        "home_pred": "{:.1%}",
        "home_real": "{:.1%}",
    }
    labels = {
        "n": "Partidos",
        "rps": "RPS (menor mejor)",
        "rpss": "RPSS vs climatología",
        "logloss": "Log-loss",
        "brier": "Brier multiclase",
        "fav": "Acierto del favorito",
        "ece": "ECE",
        "goals25_brier": "Brier más de 2.5 goles",
        "goals25_pred": "Más de 2.5 predicho",
        "goals25_real": "Más de 2.5 real",
        "home_pred": "Local predicho",
        "home_real": "Local real",
    }
    for k, f in fmt.items():
        lines.append(
            f"| {labels[k]} | " + " | ".join(f.format(results[n][k]) for n in names) + " |"
        )
    lines += _difference_markdown(results, base) + _rest_markdown(results, base)
    lines += [
        "",
        "## Por competición (RPS y sesgo de local)",
        "",
        "| Competición | Partidos | "
        + " | ".join(f"RPS {n}" for n in names)
        + " | "
        + " | ".join(f"Local pred. {n}" for n in names)
        + " | Local real |",
        "|---|---|" + "---|" * (2 * len(names) + 1),
    ]
    comps = sorted(results[base]["by_competition"].items(), key=lambda kv: -kv[1]["n"])
    for c, v in comps:
        rps = [results[n]["by_competition"].get(c, {}).get("rps", float("nan")) for n in names]
        hp = [results[n]["by_competition"].get(c, {}).get("home_pred", float("nan")) for n in names]
        lines.append(
            f"| {c} | {v['n']} | "
            + " | ".join(f"{x:.4f}" for x in rps)
            + " | "
            + " | ".join(f"{x:.1%}" for x in hp)
            + f" | {v['home_real']:.1%} |"
        )
    for n in names:
        lines += [
            "",
            f"## Confianza · {n}",
            "",
            "| Nivel | Partidos | % | Acierto del favorito | RPS |",
            "|---|---|---|---|---|",
        ]
        for lvl in ("Alta", "Media", "Baja"):
            v = results[n]["by_confidence"].get(lvl)
            if v:
                lines.append(
                    f"| {lvl} | {v['n']} | {v['share']:.1%} | {v['fav']:.1%} | {v['rps']:.4f} |"
                )
    return "\n".join(lines) + "\n"

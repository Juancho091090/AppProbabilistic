# Experimento A/B · fútbol · 2025-12-29 → 2026-12-29

- **actual**: configuración actual
- **logistica**: {'football.rest.logistic': True}
- **goles**: {'football.rest.goals': True}
- **ambos**: {'football.rest.logistic': True, 'football.rest.goals': True}

## Global

| Métrica | actual | logistica | goles | ambos |
|---|---|---|---|---|
| Partidos | 8823 | 8823 | 8823 | 8823 |
| RPS (menor mejor) | 0.2053 | 0.2053 | 0.2052 | 0.2053 |
| RPSS vs climatología | 9.9% | 9.9% | 10.0% | 10.0% |
| Log-loss | 1.0055 | 1.0055 | 1.0052 | 1.0053 |
| Brier multiclase | 0.6014 | 0.6014 | 0.6011 | 0.6012 |
| Acierto del favorito | 50.0% | 50.0% | 50.0% | 49.9% |
| ECE | 0.0115 | 0.0104 | 0.0118 | 0.0109 |
| Brier más de 2.5 goles | 0.2417 | 0.2417 | 0.2416 | 0.2416 |
| Más de 2.5 predicho | 51.2% | 51.2% | 51.3% | 51.3% |
| Más de 2.5 real | 52.6% | 52.6% | 52.6% | 52.6% |
| Local predicho | 45.1% | 45.2% | 45.2% | 45.2% |
| Local real | 44.1% | 44.1% | 44.1% | 44.1% |

## Diferencia con actual (negativo = mejor; IC 95 % pareado)

| Variante | Δ RPS | IC 95 % | Δ log-loss | IC 95 % |
|---|---|---|---|---|
| logistica | -0.00001 | [-0.00007, +0.00004] | -0.00002 | [-0.00019, +0.00015] |
| goles | -0.00011 | [-0.00025, +0.00003] | -0.00032 | [-0.00074, +0.00012] |
| ambos | -0.00008 | [-0.00027, +0.00011] | -0.00022 | [-0.00078, +0.00035] |

## Favoritos por descanso y carga (favorito según actual)

| Segmento | Partidos | Ganó el favorito | Predicho actual | Predicho logistica | Predicho goles | Predicho ambos | RPS actual | RPS logistica | RPS goles | RPS ambos | Log-loss actual | Log-loss logistica | Log-loss goles | Log-loss ambos |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Todos | 8823 | 50.0% | 49.6% | 49.6% | 49.7% | 49.7% | 0.2053 | 0.2053 | 0.2052 | 0.2053 | 1.0055 | 1.0055 | 1.0052 | 1.0053 |
| Favorito con < 4 días de descanso | 2021 | 52.9% | 51.3% | 51.5% | 52.2% | 52.4% | 0.1986 | 0.1986 | 0.1982 | 0.1983 | 0.9756 | 0.9755 | 0.9744 | 0.9745 |
| Solo el favorito con < 4 días | 1093 | 56.4% | 53.2% | 53.6% | 54.7% | 55.1% | 0.1931 | 0.1930 | 0.1924 | 0.1923 | 0.9522 | 0.9517 | 0.9498 | 0.9497 |
| Solo el rival con < 4 días | 484 | 47.1% | 47.4% | 47.0% | 46.4% | 46.0% | 0.2109 | 0.2109 | 0.2107 | 0.2109 | 1.0282 | 1.0282 | 1.0278 | 1.0282 |
| Favorito con 4+ partidos en la ventana | 230 | 55.7% | 52.5% | 52.9% | 53.8% | 54.1% | 0.1963 | 0.1965 | 0.1963 | 0.1965 | 0.9574 | 0.9580 | 0.9574 | 0.9583 |
| Fin de año (15-dic a 10-ene) | 432 | 48.6% | 51.0% | 51.0% | 51.1% | 51.1% | 0.1958 | 0.1958 | 0.1956 | 0.1956 | 0.9952 | 0.9952 | 0.9941 | 0.9941 |
| Fin de año y favorito con < 4 días | 120 | 48.3% | 50.8% | 50.8% | 51.2% | 51.2% | 0.2123 | 0.2124 | 0.2123 | 0.2124 | 1.0087 | 1.0092 | 1.0084 | 1.0089 |

Efecto en goles por unidad · goles: own_rest_days -0.85%, rival_rest_days +0.89%, own_load +1.88%, rival_load -1.78%

Efecto en goles por unidad · ambos: own_rest_days -0.85%, rival_rest_days +0.89%, own_load +1.88%, rival_load -1.78%

## Por competición (RPS y sesgo de local)

| Competición | Partidos | RPS actual | RPS logistica | RPS goles | RPS ambos | Local pred. actual | Local pred. logistica | Local pred. goles | Local pred. ambos | Local real |
|---|---|---|---|---|---|---|---|---|---|---|
| EFL Championship | 569 | 0.2210 | 0.2210 | 0.2209 | 0.2210 | 45.0% | 45.1% | 45.0% | 45.1% | 40.8% |
| Liga Profesional Argentina | 508 | 0.2106 | 0.2107 | 0.2110 | 0.2110 | 43.4% | 43.4% | 43.5% | 43.5% | 41.9% |
| Liga BetPlay (Primera A) | 418 | 0.1989 | 0.1990 | 0.1996 | 0.1998 | 44.2% | 44.3% | 44.2% | 44.2% | 46.2% |
| UEFA Conference League | 389 | 0.2097 | 0.2097 | 0.2093 | 0.2093 | 45.6% | 45.5% | 45.6% | 45.5% | 46.8% |
| LaLiga | 378 | 0.2015 | 0.2015 | 0.2015 | 0.2015 | 45.3% | 45.3% | 45.3% | 45.3% | 46.6% |
| Brasileirão Serie A | 377 | 0.2018 | 0.2018 | 0.2018 | 0.2018 | 44.6% | 44.6% | 44.6% | 44.6% | 48.5% |
| Serie A | 374 | 0.2005 | 0.2005 | 0.2003 | 0.2004 | 45.1% | 45.1% | 45.2% | 45.2% | 42.2% |
| Premier League | 373 | 0.2105 | 0.2106 | 0.2111 | 0.2113 | 45.5% | 45.6% | 45.6% | 45.6% | 39.7% |
| Saudi Pro League | 357 | 0.1737 | 0.1739 | 0.1739 | 0.1742 | 45.3% | 45.3% | 45.3% | 45.3% | 44.5% |
| Liga MX | 333 | 0.2214 | 0.2213 | 0.2213 | 0.2213 | 45.3% | 45.3% | 45.3% | 45.3% | 41.4% |
| Premier League Egipto | 313 | 0.1942 | 0.1941 | 0.1941 | 0.1941 | 43.8% | 43.7% | 43.8% | 43.7% | 36.7% |
| LigaPro Serie A | 310 | 0.2187 | 0.2187 | 0.2188 | 0.2189 | 44.0% | 44.0% | 43.9% | 44.0% | 45.2% |
| Eredivisie | 308 | 0.2039 | 0.2039 | 0.2043 | 0.2045 | 46.7% | 46.7% | 46.7% | 46.7% | 39.0% |
| Liga 1 | 307 | 0.2068 | 0.2069 | 0.2072 | 0.2073 | 44.9% | 44.9% | 44.9% | 44.9% | 51.5% |
| Primeira Liga | 304 | 0.1826 | 0.1827 | 0.1829 | 0.1830 | 45.0% | 45.0% | 45.0% | 45.0% | 43.1% |
| Jupiler Pro League | 303 | 0.2066 | 0.2066 | 0.2058 | 0.2058 | 45.8% | 45.8% | 45.8% | 45.8% | 42.9% |
| Bundesliga | 299 | 0.1956 | 0.1956 | 0.1951 | 0.1951 | 46.1% | 46.1% | 46.2% | 46.2% | 45.8% |
| 2. Bundesliga | 296 | 0.2151 | 0.2151 | 0.2152 | 0.2152 | 45.9% | 45.8% | 45.9% | 45.8% | 47.0% |
| Süper Lig | 295 | 0.1988 | 0.1987 | 0.1980 | 0.1979 | 45.3% | 45.3% | 45.3% | 45.3% | 47.1% |
| Ligue 1 | 287 | 0.2095 | 0.2093 | 0.2093 | 0.2092 | 45.7% | 45.7% | 45.7% | 45.6% | 43.6% |
| UEFA Champions League | 273 | 0.2110 | 0.2110 | 0.2109 | 0.2110 | 45.8% | 45.8% | 45.8% | 45.9% | 50.2% |
| UEFA Europa League | 264 | 0.2153 | 0.2147 | 0.2140 | 0.2135 | 45.3% | 45.2% | 45.3% | 45.3% | 47.0% |
| Scottish Premiership | 238 | 0.2070 | 0.2072 | 0.2070 | 0.2072 | 45.9% | 45.9% | 45.9% | 45.9% | 46.6% |
| Super League Grecia | 235 | 0.1846 | 0.1843 | 0.1831 | 0.1829 | 44.6% | 44.6% | 44.6% | 44.6% | 43.4% |
| UEFA Nations League | 160 | 0.1965 | 0.1965 | 0.1964 | 0.1964 | 45.8% | 45.8% | 45.8% | 45.8% | 42.5% |
| A-League | 157 | 0.2345 | 0.2343 | 0.2340 | 0.2339 | 46.7% | 46.7% | 46.8% | 46.8% | 35.7% |
| Copa Sudamericana | 153 | 0.2029 | 0.2025 | 0.2027 | 0.2024 | 44.8% | 44.8% | 44.8% | 44.8% | 45.1% |
| Copa Libertadores | 152 | 0.2214 | 0.2212 | 0.2199 | 0.2198 | 44.3% | 44.4% | 44.4% | 44.4% | 45.4% |
| FIFA World Cup | 81 | 0.2020 | 0.2026 | 0.2018 | 0.2024 | 48.0% | 48.0% | 48.0% | 48.0% | 44.4% |
| Eliminatorias UEFA | 12 | 0.2062 | 0.2063 | 0.2063 | 0.2065 | 46.9% | 46.7% | 46.9% | 46.7% | 41.7% |

## Confianza · actual

| Nivel | Partidos | % | Acierto del favorito | RPS |
|---|---|---|---|---|
| Alta | 1281 | 14.5% | 73.0% | 0.1401 |
| Media | 3668 | 41.6% | 52.2% | 0.2069 |
| Baja | 3874 | 43.9% | 40.3% | 0.2254 |

## Confianza · logistica

| Nivel | Partidos | % | Acierto del favorito | RPS |
|---|---|---|---|---|
| Alta | 1273 | 14.4% | 72.9% | 0.1407 |
| Media | 3664 | 41.5% | 52.1% | 0.2067 |
| Baja | 3886 | 44.0% | 40.5% | 0.2252 |

## Confianza · goles

| Nivel | Partidos | % | Acierto del favorito | RPS |
|---|---|---|---|---|
| Alta | 1322 | 15.0% | 72.4% | 0.1425 |
| Media | 3684 | 41.8% | 52.6% | 0.2067 |
| Baja | 3817 | 43.3% | 39.7% | 0.2256 |

## Confianza · ambos

| Nivel | Partidos | % | Acierto del favorito | RPS |
|---|---|---|---|---|
| Alta | 1335 | 15.1% | 72.2% | 0.1437 |
| Media | 3669 | 41.6% | 52.5% | 0.2065 |
| Baja | 3819 | 43.3% | 39.6% | 0.2256 |

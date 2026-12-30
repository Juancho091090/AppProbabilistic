# Experimento A/B · fútbol · 2026-08-01 → 2026-12-29

- **actual**: configuración actual
- **logistica**: {'football.rest.logistic': True}
- **goles**: {'football.rest.goals': True}
- **ambos**: {'football.rest.logistic': True, 'football.rest.goals': True}

## Global

| Métrica | actual | logistica | goles | ambos |
|---|---|---|---|---|
| Partidos | 4044 | 4044 | 4044 | 4044 |
| RPS (menor mejor) | 0.2043 | 0.2042 | 0.2040 | 0.2040 |
| RPSS vs climatología | 11.1% | 11.2% | 11.3% | 11.3% |
| Log-loss | 0.9965 | 0.9963 | 0.9956 | 0.9954 |
| Brier multiclase | 0.5950 | 0.5949 | 0.5944 | 0.5943 |
| Acierto del favorito | 50.9% | 50.7% | 50.7% | 50.6% |
| ECE | 0.0140 | 0.0145 | 0.0137 | 0.0133 |
| Brier más de 2.5 goles | 0.2398 | 0.2398 | 0.2397 | 0.2397 |
| Más de 2.5 predicho | 52.5% | 52.5% | 52.5% | 52.5% |
| Más de 2.5 real | 55.1% | 55.1% | 55.1% | 55.1% |
| Local predicho | 45.2% | 45.2% | 45.2% | 45.2% |
| Local real | 43.9% | 43.9% | 43.9% | 43.9% |

## Diferencia con actual (negativo = mejor; IC 95 % pareado)

| Variante | Δ RPS | IC 95 % | Δ log-loss | IC 95 % |
|---|---|---|---|---|
| logistica | -0.00007 | [-0.00014, +0.00000] | -0.00023 | [-0.00044, -0.00000] |
| goles | -0.00030 | [-0.00051, -0.00010] | -0.00092 | [-0.00155, -0.00030] |
| ambos | -0.00034 | [-0.00060, -0.00008] | -0.00105 | [-0.00183, -0.00027] |

## Favoritos por descanso y carga (favorito según actual)

| Segmento | Partidos | Ganó el favorito | Predicho actual | Predicho logistica | Predicho goles | Predicho ambos | RPS actual | RPS logistica | RPS goles | RPS ambos | Log-loss actual | Log-loss logistica | Log-loss goles | Log-loss ambos |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Todos | 4044 | 50.9% | 49.3% | 49.4% | 49.6% | 49.6% | 0.2043 | 0.2042 | 0.2040 | 0.2040 | 0.9965 | 0.9963 | 0.9956 | 0.9954 |
| Favorito con < 4 días de descanso | 932 | 54.0% | 51.2% | 51.4% | 52.0% | 52.2% | 0.1932 | 0.1930 | 0.1922 | 0.1921 | 0.9563 | 0.9556 | 0.9531 | 0.9526 |
| Solo el favorito con < 4 días | 493 | 60.0% | 52.9% | 53.2% | 54.4% | 54.7% | 0.1805 | 0.1801 | 0.1786 | 0.1783 | 0.9094 | 0.9080 | 0.9032 | 0.9021 |
| Solo el rival con < 4 días | 206 | 48.1% | 46.8% | 46.4% | 45.8% | 45.4% | 0.2112 | 0.2112 | 0.2110 | 0.2111 | 1.0133 | 1.0133 | 1.0129 | 1.0132 |
| Favorito con 4+ partidos en la ventana | 99 | 56.6% | 52.6% | 52.8% | 53.8% | 54.0% | 0.1917 | 0.1913 | 0.1904 | 0.1900 | 0.9458 | 0.9444 | 0.9419 | 0.9407 |
| Fin de año (15-dic a 10-ene) | 237 | 49.4% | 50.8% | 50.8% | 51.1% | 51.0% | 0.1883 | 0.1883 | 0.1877 | 0.1877 | 0.9783 | 0.9781 | 0.9763 | 0.9761 |
| Fin de año y favorito con < 4 días | 34 | 50.0% | 52.5% | 52.7% | 53.5% | 53.6% | 0.2020 | 0.2020 | 0.2018 | 0.2019 | 0.9787 | 0.9786 | 0.9771 | 0.9772 |

Efecto en goles por unidad · goles: own_rest_days -0.86%, rival_rest_days +0.92%, own_load +1.81%, rival_load -1.63%

Efecto en goles por unidad · ambos: own_rest_days -0.86%, rival_rest_days +0.92%, own_load +1.81%, rival_load -1.63%

## Por competición (RPS y sesgo de local)

| Competición | Partidos | RPS actual | RPS logistica | RPS goles | RPS ambos | Local pred. actual | Local pred. logistica | Local pred. goles | Local pred. ambos | Local real |
|---|---|---|---|---|---|---|---|---|---|---|
| EFL Championship | 286 | 0.2211 | 0.2212 | 0.2211 | 0.2212 | 45.0% | 45.0% | 45.0% | 45.0% | 42.0% |
| Liga Profesional Argentina | 228 | 0.2093 | 0.2093 | 0.2096 | 0.2097 | 43.6% | 43.6% | 43.6% | 43.6% | 40.4% |
| UEFA Conference League | 216 | 0.1998 | 0.1996 | 0.1992 | 0.1991 | 45.6% | 45.6% | 45.7% | 45.7% | 47.2% |
| Liga BetPlay (Primera A) | 205 | 0.1996 | 0.1998 | 0.2004 | 0.2006 | 44.0% | 44.1% | 44.0% | 44.0% | 43.4% |
| Brasileirão Serie A | 175 | 0.2000 | 0.2000 | 0.2001 | 0.2002 | 44.7% | 44.7% | 44.8% | 44.8% | 51.4% |
| Premier League | 173 | 0.2059 | 0.2060 | 0.2063 | 0.2064 | 45.2% | 45.3% | 45.3% | 45.3% | 41.6% |
| LaLiga | 169 | 0.1917 | 0.1916 | 0.1910 | 0.1909 | 45.3% | 45.3% | 45.3% | 45.4% | 42.0% |
| Serie A | 159 | 0.1968 | 0.1968 | 0.1961 | 0.1961 | 45.3% | 45.3% | 45.4% | 45.4% | 46.5% |
| UEFA Europa League | 157 | 0.2139 | 0.2130 | 0.2118 | 0.2111 | 45.3% | 45.3% | 45.4% | 45.3% | 45.2% |
| UEFA Nations League | 156 | 0.1952 | 0.1952 | 0.1951 | 0.1951 | 45.7% | 45.7% | 45.7% | 45.7% | 42.3% |
| Eredivisie | 151 | 0.2109 | 0.2109 | 0.2115 | 0.2116 | 46.6% | 46.6% | 46.6% | 46.6% | 35.1% |
| Liga MX | 146 | 0.2270 | 0.2269 | 0.2267 | 0.2266 | 45.2% | 45.2% | 45.2% | 45.2% | 39.0% |
| Jupiler Pro League | 143 | 0.1959 | 0.1957 | 0.1945 | 0.1944 | 45.5% | 45.4% | 45.6% | 45.5% | 46.2% |
| UEFA Champions League | 142 | 0.2074 | 0.2071 | 0.2058 | 0.2056 | 45.9% | 45.9% | 45.9% | 45.9% | 50.7% |
| 2. Bundesliga | 142 | 0.2117 | 0.2118 | 0.2119 | 0.2120 | 45.9% | 45.9% | 45.9% | 45.9% | 47.2% |
| Saudi Pro League | 141 | 0.1725 | 0.1727 | 0.1725 | 0.1727 | 45.8% | 45.8% | 45.8% | 45.8% | 43.3% |
| Süper Lig | 141 | 0.2040 | 0.2039 | 0.2031 | 0.2030 | 45.6% | 45.6% | 45.7% | 45.6% | 46.8% |
| Liga 1 | 138 | 0.2155 | 0.2156 | 0.2162 | 0.2163 | 45.2% | 45.2% | 45.3% | 45.3% | 46.4% |
| Primeira Liga | 138 | 0.1840 | 0.1839 | 0.1842 | 0.1842 | 44.8% | 44.7% | 44.8% | 44.7% | 39.9% |
| LigaPro Serie A | 135 | 0.2209 | 0.2210 | 0.2211 | 0.2211 | 44.4% | 44.3% | 44.3% | 44.3% | 43.0% |
| Bundesliga | 126 | 0.2020 | 0.2018 | 0.2007 | 0.2005 | 46.4% | 46.4% | 46.5% | 46.5% | 50.0% |
| Premier League Egipto | 125 | 0.1956 | 0.1954 | 0.1954 | 0.1952 | 44.1% | 44.0% | 44.1% | 44.1% | 38.4% |
| Ligue 1 | 124 | 0.2135 | 0.2133 | 0.2131 | 0.2129 | 44.7% | 44.7% | 44.7% | 44.6% | 46.0% |
| Scottish Premiership | 116 | 0.2159 | 0.2158 | 0.2155 | 0.2154 | 46.1% | 46.1% | 46.1% | 46.1% | 43.1% |
| Super League Grecia | 103 | 0.1693 | 0.1690 | 0.1672 | 0.1670 | 45.2% | 45.2% | 45.3% | 45.3% | 48.5% |
| A-League | 51 | 0.2250 | 0.2251 | 0.2249 | 0.2250 | 45.6% | 45.6% | 45.7% | 45.7% | 41.2% |
| Copa Libertadores | 29 | 0.2009 | 0.2007 | 0.2008 | 0.2008 | 43.7% | 43.7% | 43.6% | 43.7% | 27.6% |
| Copa Sudamericana | 29 | 0.2117 | 0.2113 | 0.2113 | 0.2110 | 43.6% | 43.7% | 43.8% | 44.0% | 48.3% |

## Confianza · actual

| Nivel | Partidos | % | Acierto del favorito | RPS |
|---|---|---|---|---|
| Alta | 539 | 13.3% | 75.7% | 0.1312 |
| Media | 1701 | 42.1% | 53.7% | 0.2036 |
| Baja | 1804 | 44.6% | 40.8% | 0.2268 |

## Confianza · logistica

| Nivel | Partidos | % | Acierto del favorito | RPS |
|---|---|---|---|---|
| Alta | 534 | 13.2% | 76.4% | 0.1294 |
| Media | 1700 | 42.0% | 53.5% | 0.2040 |
| Baja | 1810 | 44.8% | 40.6% | 0.2265 |

## Confianza · goles

| Nivel | Partidos | % | Acierto del favorito | RPS |
|---|---|---|---|---|
| Alta | 566 | 14.0% | 75.8% | 0.1311 |
| Media | 1693 | 41.9% | 53.8% | 0.2041 |
| Baja | 1785 | 44.1% | 39.8% | 0.2270 |

## Confianza · ambos

| Nivel | Partidos | % | Acierto del favorito | RPS |
|---|---|---|---|---|
| Alta | 574 | 14.2% | 76.0% | 0.1307 |
| Media | 1689 | 41.8% | 53.7% | 0.2045 |
| Baja | 1781 | 44.0% | 39.6% | 0.2271 |

# Integración con DataStake

DataStake (repositorio `Juancho091090/DataStake`, Spring Boot) muestra el informe diario y
los módulos de confianza alta y favoritos con 60 % o más. Las cifras salen solo de aquí:
DataStake no calcula probabilidades, solo las muestra (y cuenta los últimos 10 partidos).

## Qué recibe DataStake

1. **Archivo diario** (`datastake/feed.py`): un JSON por fecha de informe, guardado en la
   tabla `datastake_feed` al terminar el informe de cada noche. Copia del más reciente en
   `datastake/latest.json` de la rama `metrics-data`.
2. **Datos frescos**: vistas de solo lectura del esquema `datastake` en Neon, que siempre
   reflejan la base actual (resultados, estadísticas y córners que van llegando).

DataStake se conecta con el rol `datastake_ro`, que **solo** puede hacer `SELECT` sobre el
esquema `datastake`: no ve las tablas internas, sus sesiones son de solo lectura y cada
consulta tiene un máximo de 15 s.

## Vistas (contrato: no quitar ni renombrar columnas)

| Vista | Una fila por | Columnas |
|---|---|---|
| `datastake.informe_diario` | fecha de informe | `fecha_informe`, `generado_en`, `version`, `contenido` (JSON del archivo), `modelo`, `resumen`, `umbral_alta_lineas`, `umbral_favorito`, `n_futbol`, `n_tenis` |
| `datastake.informe_futbol` | partido de fútbol del archivo | `fecha_informe`, `event_id`, competición, `inicio_utc`, equipos e ids, `confianza`, 1X2 del modelo (`p_*`) y del mercado (`m_*`), favoritos, goles esperados, y para goles 2.5 (`g25_*`), ambos marcan (`am_*`) y córners 8.5 (`c85_*`): `modelo_si`, `mercado_si`, `casa`, `lado`, `prob_lado`, `alta`; marcas `alta_1x2`, `favorito_60_modelo`, `favorito_60_mercado` |
| `datastake.informe_tenis` | partido de tenis del archivo | `fecha_informe`, `event_id`, `circuito`, `torneo`, `superficie`, `inicio_utc`, `jugador_a`, `jugador_b`, `p_a`, `p_b`, `confianza`, `jugador_a_id`, `jugador_b_id` (ids de `partidos_tenis`; nulos en informes anteriores al 24-dic-2026) |
| `datastake.partidos` | partido de fútbol | `event_id`, `competicion_clave`, `competicion`, `temporada`, `kickoff_utc`, `local_id`, `local`, `visitante_id`, `visitante`, `estado`, `goles_local`, `goles_visitante` |
| `datastake.partidos_equipo` | partido terminado y equipo | `event_id`, `kickoff_utc`, `temporada`, `competicion_clave`, `competicion`, `equipo_id`, `equipo`, `rival_id`, `rival`, `condicion` (L/V), `goles_favor`, `goles_contra`, `resultado` (G/E/P), `goles_total`, `ambos_marcan`, `corners_favor`, `corners_contra`, `corners_total`, `tiros_arco_favor`, `tiros_arco_contra`, `xg_favor`, `xg_contra` |
| `datastake.partidos_tenis` | partido de tenis terminado y jugador (cada partido aparece dos veces) | `event_id`, `inicio_utc`, `temporada`, `circuito` (ATP/WTA), `torneo`, `categoria`, `superficie` (hard/clay/grass/unknown), `mejor_de`, `jugador_id`, `jugador`, `rival_id`, `rival`, `ranking_jugador`, `ranking_rival`, `resultado` (G/P), `sets_favor`, `sets_contra`, `juegos_favor`, `juegos_contra`, `juegos_total`, `incompleto` (retiro o walkover) |

**Tenis, qué hay y qué no.** Solo el circuito principal ATP y WTA (250 en adelante; sin
Challenger ni ITF), desde el 26-oct-2024. Los ids de jugador son los de Tennis API. El
ranking casi siempre es nulo: la API solo da el ranking actual y los resultados se guardan
sin él. El marcador por sets llega de la API pero hoy no se guarda (solo los totales), así
que todavía no hay marcador ni desempates. Ronda, país, duración y estadísticas de saque y
resto no los entrega Tennis API. Los sets y juegos pueden ser nulos en retiros y walkovers.

Los córners son nulos cuando la API todavía no entregó las estadísticas de ese partido.
Para agregar columnas: nueva migración con `CREATE OR REPLACE VIEW` (solo se pueden
añadir al final).

## Archivo diario (versión 1)

```json
{
  "version": 1, "fecha_informe": "2026-11-29", "generado_en": "...", "zona_horaria": "America/Bogota",
  "modelo": "ensemble_v1", "resumen": "texto de Claude o null",
  "umbrales": {"alta_1x2": "confianza Alta del modelo", "alta_lineas": 0.65, "favorito": 0.60},
  "futbol": [{
    "event_id": "...", "competicion": "...", "competicion_clave": "...", "inicio_utc": "...",
    "local": "...", "visitante": "...", "local_id": 10, "visitante_id": 20, "confianza": "high|medium|low",
    "x12": {"modelo": {"home": 0.62, "draw": 0.22, "away": 0.16}, "mercado": {...} | null,
            "favorito_modelo": "home", "favorito_mercado": "home" | null},
    "goles_esperados": {"home": 1.71, "away": 0.94, "total": 2.65},
    "goles_2_5":    {"linea": "2.5", "modelo_si": 0.70, "mercado_si": 0.62, "casa": "Pinnacle",
                     "lado_modelo": "si|no", "prob_lado_modelo": 0.70, "alta": true},
    "ambos_marcan": {...igual, "linea": null},
    "corners_esperados": 9.4, "corners_8_5": {...igual},
    "marcas": {"alta_1x2": true, "favorito_60_modelo": true, "favorito_60_mercado": false},
    "combinaciones": [{"mercados": ["1x2", "goles"], "prob": 0.52, "prob_modelo": 0.54,
                       "prob_mercado": 0.50, "producto": 0.45, "cuota_justa": 1.92,
                       "por_separado": [0.60, 0.66], "si_se_cumple_el_otro": [0.79, 0.87],
                       "aviso": null}]
  }],
  "tenis": [{"event_id": "...", "circuito": "ATP", "torneo": "...", "superficie": "clay",
             "inicio_utc": "...", "jugador_a": "...", "jugador_b": "...",
             "modelo": {"a": 0.64, "b": 0.36}, "confianza": "high"}],
  "omitidos": [], "avisos": [], "informe_markdown": "..."
}
```

- `mercado`: casa de referencia (Pinnacle; si no, la de menor margen), margen quitado de
  forma proporcional.
- `alta` en goles, córners y ambos marcan: el lado al que el modelo da `alta_lineas` o más.
- Umbrales en `models.yaml → datastake`.
- `combinaciones`: solo si el partido tiene dos o más mercados de confianza alta. Probabilidad de
  que se cumplan **a la vez** (parejas, tríos y los cuatro). Resultado, goles y ambos marcan
  salen de una sola matriz de marcadores ajustada a las probabilidades del informe; córners se
  toma como independiente. `prob` es el promedio de modelo y mercado (solo el modelo si falta un
  precio); `producto` es lo que daría multiplicar; `si_se_cumple_el_otro` (parejas) es la
  probabilidad de cada mercado si se cumple el otro. DataStake lo lee de `contenido`: no hay
  vistas ni migraciones nuevas.

### Validación de las combinaciones (registro simulado, 27-oct a 14-dic-2026)

| Grupo | Casos | Ocurrió | Estimación | Multiplicando |
|---|---|---|---|---|
| Parejas | 651 | 52,2 % | 52,0 % | 49,4 % |
| Tríos | 222 | 43,2 % | 40,5 % | 35,1 % |
| Más de 2.5 + ambos marcan | 105 | 62,9 % | 57,7 % | 46,5 % |
| Favorito + más de 8.5 córners | 183 | 45,4 % | 50,5 % | 50,5 % |

Un partido aporta varias combinaciones, así que los casos no son independientes. El registro no
guarda las λ y el script las recupera de las probabilidades. Los lados «menos de» y «no» casi no
tienen casos (llevan aviso). Repetir: `python scripts/validate_combinations.py paper/latest.json`.

## Activar el acceso

1. Crear el secreto de GitHub **`DATASTAKE_RO_PASSWORD`** en este repositorio
   (Settings → Secrets and variables → Actions): 16 caracteres o más, con letras y números.
2. Ejecutar el workflow **datastake-access** (Actions → datastake-access → Run workflow).
   Aplica las migraciones y crea o actualiza el rol `datastake_ro`.
3. En DataStake, la misma contraseña va en `APPPROB_DB_PASSWORD` (ver el README de DataStake).

Para cambiar la contraseña: actualizar el secreto, volver a ejecutar el workflow y cambiarla
en DataStake.

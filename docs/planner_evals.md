# Evaluación del planner

`eval_planner` mide si el planner elige las tools, capas y argumentos correctos para una lista de objetivos. Sirve para comparar antes y después de tocar el prompt del planner, cambiar de modelo o recortar el catálogo de tools.

Cada caso se planifica con el LLM real (`plan_run`, con su validación y normalización) y el plan se puntúa con comprobaciones deterministas. No se ejecuta ninguna tool ni se guarda nada en la base de datos.

## Uso

```bash
python manage.py eval_planner                                  # suite base, modelo por defecto
python manage.py eval_planner --model gpt-4o --repeat 3        # otro modelo, 3 intentos por caso
python manage.py eval_planner --only nearby-portales           # un caso (se puede repetir --only)
python manage.py eval_planner --json informe.json --min-pass-rate 0.9
```

Necesita `OPENAI_API_KEY` y consume tokens: la suite base son 14 llamadas al planner por pasada.

Salida:

```text
PASA  nearby-portales                      1840 ms  spatial.nearby
FALLA within-distance                      2110 ms  spatial.nearby
        tools: faltan ['spatial.within_distance'] (plan: ['spatial.nearby'])

13/14 casos pasan (93%) · latencia media 1900 ms, máxima 2600 ms · tokens: 41000 de entrada (30000 en caché), 2100 de salida
```

- `--repeat N` planifica cada caso N veces; un caso que pasa unas veces y falla otras delata un prompt ambiguo.
- `--min-pass-rate` hace que el comando salga con error por debajo de esa tasa, para usarlo como control antes de publicar un cambio de prompt.
- `--json` guarda el informe completo (fallos, tools, latencia y tokens por caso).

## Fichero de casos

La suite base está en `evals/planner_cases.json`. Usa un catálogo ficticio (portales, arquetas, tramos, parcelas, zonas); para evaluar con tus capas, copia el fichero y pon tu catálogo en el formato de `Agent.gis_layers_catalog`.

```json
{
  "profile": "compact",
  "tool_allowlist": ["spatial.nearby", "spatial.query_layer"],
  "catalog": [{"name": "portales", "table": "portales", "geom_col": "the_geom", "id_col": "id",
               "fields": ["numero"], "filter_fields": ["numero"], "geometry_kind": "point", "srid": 4326}],
  "cases": [
    {
      "id": "nearby-portales",
      "goal": "¿Qué portales hay a menos de 100 metros del punto -3.7035, 40.4170?",
      "map_context": {"bbox": {"west": -3.708, "south": 40.414, "east": -3.699, "north": 40.42}, "zoom": 17},
      "expect": {
        "tools_include": ["spatial.nearby"],
        "layers": ["portales"],
        "max_tool_steps": 2,
        "args": [{"tool": "spatial.nearby", "path": "radius_m", "equals": 100}]
      }
    }
  ]
}
```

Sin `tool_allowlist` el agente de evaluación tiene todas las tools. Un caso puede fijar su propio `profile`.

Comprobaciones de `expect` (todas opcionales):

| Clave | Pasa si |
| --- | --- |
| `tools` | las tools del plan son exactamente esa secuencia |
| `tools_include` | todas aparecen en el plan, en cualquier orden |
| `tools_forbid` | ninguna aparece |
| `layers` | todas las capas se usan en algún argumento de capa |
| `min_tool_steps`, `max_tool_steps` | el número de tools está en el rango |
| `args` | en la primera llamada a `tool`, el valor en `path` cumple `equals`, `min`, `max` o `exists` |

Un plan que el validador rechaza cuenta como fallo y como error.

## Qué no mide

- No ejecuta las tools: un plan correcto puede fallar después contra datos reales.
- No evalúa el texto final del sintetizador.
- Las heurísticas aprendidas (`EpisodePattern`) de la base de datos entran en el prompt, así que el resultado puede variar entre entornos.
- Las expectativas de la suite base se escribieron sin contrastarlas con un modelo real: revisa los casos que fallen antes de darlos por regresiones.

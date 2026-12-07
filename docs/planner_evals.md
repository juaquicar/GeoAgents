# Planner evaluation

`eval_planner` measures whether the planner picks the right tools, layers and arguments for a list of goals. It is used to compare before and after touching the planner prompt, switching models or trimming the tool catalog.

Each case is planned with the real LLM (`plan_run`, with its validation and normalization) and the plan is scored with deterministic checks. No tool is executed and nothing is saved to the database.

## Usage

```bash
python manage.py eval_planner                                  # base suite, default model
python manage.py eval_planner --model gpt-4o --repeat 3        # another model, 3 attempts per case
python manage.py eval_planner --only nearby-portales           # a single case (--only can be repeated)
python manage.py eval_planner --json informe.json --min-pass-rate 0.9
```

It calls the configured LLM provider (`AGENTS_LLM_PROVIDER` and its key) and consumes tokens: the base suite is 16 planner calls per pass.

Output:

```text
PASA  nearby-portales                      1840 ms  spatial.nearby
FALLA within-distance                      2110 ms  spatial.nearby
        tools: faltan ['spatial.within_distance'] (plan: ['spatial.nearby'])

13/14 casos pasan (93%) · latencia media 1900 ms, máxima 2600 ms · tokens: 41000 de entrada (30000 en caché), 2100 de salida
```

- `--repeat N` plans each case N times; a case that passes sometimes and fails other times points to an ambiguous prompt.
- `--min-pass-rate` makes the command exit with an error below that rate, so it can be used as a gate before shipping a prompt change.
- `--json` saves the full report (failures, tools, latency and tokens per case). Each result carries `plan` (the final plan) and `raw_plan` (what the LLM returned before normalization): when they differ, the failure may come from plan normalization and not from the model.

## Cases file

The base suite is in `evals/planner_cases.json`. It uses a fictional catalog (portales, arquetas, tramos, parcelas, zonas); to evaluate with your own layers, copy the file and put in your catalog in the `Agent.gis_layers_catalog` format.

```json
{
  "profile": "compact",
  "tool_allowlist": ["spatial.nearby", "spatial.query_layer"],
  "catalog": [{"name": "portales", "table": "portales", "geom_col": "the_geom", "id_col": "id",
               "fields": ["numero"], "filter_fields": ["numero"], "geometry_kind": "point", "srid": 4326}],
  "cases": [
    {
      "id": "nearby-portales",
      "goal": "Which portales are within 100 meters of the point -3.7035, 40.4170?",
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

Without `tool_allowlist` the evaluation agent has all the tools. A case can set its own `profile`.

`expect` checks (all optional):

| Key | Passes if |
| --- | --- |
| `tools` | the plan's tools are exactly that sequence |
| `tools_include` | all of them appear in the plan, in any order |
| `tools_forbid` | none of them appears |
| `layers` | all the layers are used in some layer argument |
| `layers_forbid` | none of the layers is used in a layer argument |
| `values` | each value appears somewhere in the args of some step (a filter value, an element name) |
| `min_tool_steps`, `max_tool_steps` | the number of tools is within the range |
| `args` | in the first call to `tool`, the value at `path` satisfies `equals`, `min`, `max` or `exists` |

A plan rejected by the validator counts as a failure and as an error.

## What it does not measure

- It does not execute the tools: a correct plan can still fail later against real data.
- It does not evaluate the synthesizer's final text.
- The learned heuristics (`EpisodePattern`) from the database go into the prompt, so the result can vary between environments.
- A pass depends on the model: the base suite passes 16/16 (32/32 with `--repeat 2`) with the model it was checked against, at about 7,200 input tokens (over 90% of them served from the provider's prompt cache) and 1.9 s per plan. Run it again when you change `AGENTS_DEFAULT_LLM_MODEL`.

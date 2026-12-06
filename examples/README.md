# GeoAgents examples

Reproducible request payloads for demos, onboarding and manual regression. They assume the demo data from
`python scripts/bootstrap_geoagents_db.py` and an agent with id `1`.

| File | What it shows |
| --- | --- |
| `01_simple_layer_query.json` | Minimal flow: one `spatial.query_layer` step, clean trace, no replan |
| `02_multi_tool_with_references.json` | Multi-step plan where a step uses the output of another (`$step:...`) |
| `03_refuted_hypothesis_with_replan.json` | `success_criteria`, a `refuted` verification and a basic replan |

`canonical_plans.py` holds the same cases as canonical plans, which the planner uses as reference examples.

## Running one

```bash
# create the run
curl -X POST http://localhost:8000/api/runs/ \
  -H "Authorization: Token YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d @examples/01_simple_layer_query.json

# execute it and inspect the trace
curl -X POST http://localhost:8000/api/runs/<id>/execute/ -H "Authorization: Token YOUR_TOKEN"
curl http://localhost:8000/api/runs/<id>/trace/ -H "Authorization: Token YOUR_TOKEN"
```

See [`docs/examples.md`](../docs/examples.md) and [`docs/manual_regression.md`](../docs/manual_regression.md) (in Spanish) for the expected results.

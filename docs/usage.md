# GeoAgents Usage Guide

This guide explains how to:

* create agents
* create and execute runs
* interpret results
* use `trace` and `steps`
* execute tools directly
* extend the framework

---

# Creating an agent

Example in the Django shell:

```bash
python manage.py shell
```

```python id="7tdehe"
from agents_core.models import Agent

agent = Agent.objects.create(
    name="geo-agent",
    system_prompt="You are an expert in spatial analysis.",
    profile="rich",
    tool_allowlist=[
        "spatial.intersects",
        "spatial.nearby",
        "spatial.query_layer",
        "spatial.context_pack",
        "spatial.network_trace",
    ],
)
```

---

# Creating a run

Example:

```python id="kyhedk"
from agents_core.models import Run

run = Run.objects.create(
    agent=agent,
    user=user,
    input_json={
        "goal": "Check whether a valid network route exists between two points",
        "map_context": {
            "bbox": {
                "west": -6.06,
                "south": 37.32,
                "east": -6.05,
                "north": 37.33
            },
            "zoom": 18
        }
    }
)
```

Expected status right after creation:

```python id="vti8dj"
run.status
# "queued"
```

---

# Executing a run

```python id="c2xb2n"
from agents_core.runner import execute_run

run = execute_run(run)
```

This triggers the full cycle:

```text id="q994tc"
plan -> execute -> verify -> optional replan -> synthesize
```

---

# Reading the result

## Final answer

```python id="rvgr5p"
run.final_text
```

It contains the synthesis in natural language.

## Full technical payload

```python id="rwjw4a"
run.output_json
```

It contains the structured result of the run.

Typical fields:

* `ok`
* `goal`
* `plan`
* `plan_history`
* `replan_count`
* `executed_outputs`
* `final_text`

---

# Inspecting executed outputs

You can review each executed tool step in:

```python id="8s2x0x"
run.output_json["executed_outputs"]
```

Example content:

```json id="z0ercf"
[
  {
    "id": "s1",
    "type": "tool",
    "name": "spatial.network_trace",
    "ok": true,
    "resolved_args": {
      "layer": "demo_lines",
      "start_point": {"lon": -6.055, "lat": 37.325},
      "end_point": {"lon": -6.056, "lat": 37.326}
    },
    "attempt_count": 1,
    "latency_ms": 10,
    "latency_ms_total": 10,
    "verification": {
      "status": "verified",
      "observed": true,
      "reason": "Evaluated equals on path 'data.path_found'."
    }
  }
]
```

---

# Inspecting verifications

Each tool step can have a `verification` block.

Possible statuses:

* `verified`
* `refuted`
* `inconclusive`
* `not_evaluated`

Example:

```python id="6upm4l"
step = run.output_json["executed_outputs"][0]
step["verification"]["status"]
```

Example of reading it:

```python id="3l1v5a"
if step["verification"]["status"] == "verified":
    print("Hypothesis confirmed")
```

---

# Inspecting the plan history

```python id="4m14m0"
run.output_json["plan_history"]
```

This includes the initial plan and, if there was a replan, the subsequent plans.

Example:

```json id="7asw6k"
[
  {
    "label": "initial",
    "steps": [
      {"id": "s1", "type": "tool", "name": "spatial.network_trace"},
      {"type": "final"}
    ]
  }
]
```

---

# Reading the persisted steps

The runner stores technical steps in `RunStep`.

```python id="s4a0k5"
from agents_core.models import RunStep

steps = RunStep.objects.filter(run=run).order_by("idx")
for s in steps:
    print(s.idx, s.kind, s.name)
```

This is useful for:

* debugging
* auditing
* observability
* reconstructing the cycle

---

# Example of a multi-step run with references

```python id="wtk9is"
run = Run.objects.create(
    agent=agent,
    user=user,
    input_json={
        "goal": "Find elements near the first point of the layer",
        "map_context": {
            "bbox": {
                "west": -6.06,
                "south": 37.32,
                "east": -6.05,
                "north": 37.33
            },
            "zoom": 18
        }
    }
)
run = execute_run(run)
```

A possible internal plan would be:

```json id="u48j8w"
{
  "steps": [
    {
      "id": "s1",
      "type": "tool",
      "name": "spatial.query_layer",
      "args": {
        "layer": "demo_points",
        "bbox": {
          "west": -6.06,
          "south": 37.32,
          "east": -6.05,
          "north": 37.33
        }
      }
    },
    {
      "id": "s2",
      "type": "tool",
      "name": "spatial.nearby",
      "depends_on": ["s1"],
      "args": {
        "layer": "demo_points",
        "point": "$step:s1.data.features.0.centroid",
        "radius_m": 100
      }
    },
    {
      "type": "final"
    }
  ]
}
```

---

# Example of a step with verification

```json id="b10mi0"
{
  "id": "s1",
  "type": "tool",
  "name": "spatial.network_trace",
  "hypothesis": "A valid route exists between the two points",
  "verification_target": "Check whether path_found is true",
  "success_criteria": {
    "path": "data.path_found",
    "equals": true
  },
  "args": {
    "layer": "demo_lines",
    "start_point": {"lon": -6.055, "lat": 37.325},
    "end_point": {"lon": -6.056, "lat": 37.326}
  }
}
```

---

# Executing a direct tool_call

The runner can also accept a direct call to a tool inside `input_json`.

```python id="5q2a0z"
run = Run.objects.create(
    agent=agent,
    user=user,
    input_json={
        "tool_call": {
            "name": "spatial.query_layer",
            "args": {
                "layer": "demo_points",
                "bbox": {
                    "west": -6.06,
                    "south": 37.32,
                    "east": -6.05,
                    "north": 37.33
                }
            }
        }
    }
)

run = execute_run(run)
print(run.output_json)
```

This mode is useful for:

* tests
* debugging
* direct validation of tools
* simple integrations

---

# Usage via the API

## Create a run

```bash id="bex1pb"
curl -X POST http://localhost:8000/api/runs/ \
  -H "Authorization: Token YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "agent": 1,
    "input_json": {
      "goal": "Trace a route through the network",
      "map_context": {
        "bbox": {
          "west": -6.06,
          "south": 37.32,
          "east": -6.05,
          "north": 37.33
        },
        "zoom": 18
      }
    }
  }'
```

## Execute a run

```bash id="hb7frt"
curl -X POST http://localhost:8000/api/runs/42/execute/ \
  -H "Authorization: Token YOUR_TOKEN"
```

## Query the trace

```bash id="s07c0c"
curl http://localhost:8000/api/runs/42/trace/ \
  -H "Authorization: Token YOUR_TOKEN"
```

## Query the steps

```bash id="7puctk"
curl http://localhost:8000/api/runs/42/steps/ \
  -H "Authorization: Token YOUR_TOKEN"
```

---

# Running tests

## Core tests

```bash id="if8n0o"
python manage.py test agents_core.tests
```

## API tests

```bash id="6h6zpo"
python manage.py test agents_core.tests_api
```

# Official examples and manual regression

GeoAgents includes a small official set of reproducible examples for:

- demo
- QA
- onboarding
- manual validation after internal changes

Related documentation:

```text
docs/examples.md
docs/manual_regression.md
```

## Full suite

```bash id="db1jnt"
python manage.py test
```

---

# Extending the system

## New tool

Typical implementation in:

```text id="qh3owg"
agents_gis/
```

depending on the type of tool.

## New heuristics

* `agents_llm/plan_postprocessor.py`
* a future heuristics layer if it is split out of the postprocessor

## New inferences

```text id="hlrrj7"
agents_gis/inference.py
```

## New examples

```text id="pnm1gh"
agents_llm/examples.py
examples/
```

---

# Best practices

* limit tools per agent
* use the postprocessor to complete args
* keep tools deterministic
* use structured, verifiable outputs
* do not treat `final_text` as a substitute for the trace
* inspect `verification_summary` when a hypothesis matters
* use `steps` and `trace` for serious debugging


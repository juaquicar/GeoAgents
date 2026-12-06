# GeoAgents Manual Regression / Demo Guide

This document defines a small, stable manual test set for:

- framework demos
- functional QA
- technical onboarding
- quick validation after changes to the planner, runner, serializers or API

The idea is to check not only that the run finishes, but that the external contract stays consistent and that the `trace` accurately reflects the agent's behavior.

---

# Setup

## Requirements

- Django server running
- authentication available
- at least one active `Agent`
- demo datasets loaded
- API endpoints reachable

## Example base URL

```text
http://localhost:8000/api
```

## Authentication header

```text
Authorization: Token YOUR_TOKEN
Content-Type: application/json
```

---

# Standard manual flow

Each case is validated with this flow:

1. create the run
2. execute the run
3. fetch the run
4. fetch the trace
5. validate the final output and the contract

Endpoints:

```text
POST /api/runs/
POST /api/runs/{id}/execute/
GET  /api/runs/{id}/
GET  /api/runs/{id}/trace/
GET  /api/runs/{id}/steps/
```

---

# Case 1 — Simple layer query

## Goal

Validate the minimal layer exploration case.

It checks:

* the run is created and executed correctly
* a simple plan with a single tool
* stable `executed_outputs`
* `trace` with no replan

## Input payload

Recommended file:

```text
examples/01_simple_layer_query.json
```

Payload:

```json
{
  "agent": 1,
  "input_json": {
    "goal": "Explore the points layer within this area",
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
}
```

## Expected response

### When creating the run

Expected:

* HTTP `201`
* `status = "queued"`
* `replan_count = 0`
* `plan_history = []`
* `executed_outputs = []`

### When executing the run

Expected:

* HTTP `200`
* `status = "succeeded"`
* non-empty `final_text`
* `replan_count = 0`
* at least one item in `executed_outputs`

### Expected plan shape

The plan should look similar to this:

```json
{
  "steps": [
    {
      "id": "s1",
      "type": "tool",
      "name": "spatial.query_layer"
    },
    {
      "type": "final"
    }
  ]
}
```

Exact equality is not required, but the following is:

* a single tool step
* `name = "spatial.query_layer"`
* last step is `final`

## What to check in trace

Request:

```text
GET /api/runs/{id}/trace/
```

Minimum validations:

### `trace.plan`

* exists
* contains a `spatial.query_layer` step

### `trace.plan_history`

* exists
* expected length: `1`
* expected label: `initial`

### `trace.replan_count`

Expected:

```text
0
```

### `trace.executed_outputs[0]`

It must clearly contain:

* `id`
* `type`
* `name`
* `ok`
* `attempt_count`
* `depends_on`
* `resolved_args`
* `verification.status`
* `verification.reason`

Minimum expected contract:

```json
{
  "type": "tool",
  "name": "spatial.query_layer",
  "attempt_count": 1,
  "depends_on": [],
  "resolved_args": {},
  "verification": {
    "status": "verified | refuted | inconclusive | not_evaluated",
    "reason": "..."
  }
}
```

### `trace.stats`

Expected:

* `tool_steps_executed = 1`
* `total_attempts >= 1`

---

# Case 2 — Multi-tool workflow with references

## Goal

Validate step chaining and resolution of `$step:...` references.

It checks:

* multi-step plan
* explicit dependency between steps
* use of the output of a previous step
* `resolved_args` contract

## Input payload

Recommended file:

```text
examples/02_multi_tool_with_references.json
```

Payload:

```json
{
  "agent": 1,
  "input_json": {
    "goal": "Find elements near the first point detected within this area",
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
}
```

## Expected response

### When executing the run

Expected:

* HTTP `200`
* `status = "succeeded"`
* `executed_outputs` with at least two steps
* non-empty `final_text`

### Expected plan shape

There must be a flow similar to:

```json
{
  "steps": [
    {
      "id": "s1",
      "type": "tool",
      "name": "spatial.query_layer"
    },
    {
      "id": "s2",
      "type": "tool",
      "name": "spatial.nearby",
      "depends_on": ["s1"]
    },
    {
      "type": "final"
    }
  ]
}
```

It does not need to match down to the last detail, but the following must hold:

* first tool step is an exploration step
* second tool step depends on the first
* `depends_on = ["s1"]` or the equivalent for the actual ids
* a reference between steps is used

## What to check in trace

### `trace.plan.steps`

Validate that there are at least two tools.

### `trace.executed_outputs`

Validate:

* minimum length `2`
* first step with `name = spatial.query_layer`
* second step with `name = spatial.nearby`

### `trace.executed_outputs[1].depends_on`

Expected:

```json
["s1"]
```

or the equivalent id of the previous step.

### `trace.executed_outputs[1].resolved_args`

This is one of the most important checks.

The `point` argument must no longer contain the textual reference, but the resolved value.

Conceptually expected:

```json
{
  "layer": "demo_points",
  "point": {
    "lon": -6.055,
    "lat": 37.325
  },
  "radius_m": 100
}
```

This must not remain:

```text
$step:s1.data.features.0.centroid
```

### `trace.verification_summary`

It must always exist, even if the steps had no complex criteria.

Check that:

* `counts` exists
* the statuses are present:

  * `verified`
  * `refuted`
  * `inconclusive`
  * `not_evaluated`

---

# Case 3 — Refuted hypothesis with replan

## Goal

Validate the basic verification and replan cycle.

It checks:

* `success_criteria`
* `refuted` status
* `replan_count` increment
* more than one plan in `plan_history`

## Input payload

Recommended file:

```text
examples/03_refuted_hypothesis_with_replan.json
```

Payload:

```json
{
  "agent": 1,
  "input_json": {
    "goal": "Check whether a valid network route exists between two points and, if it does not, inspect the network available in the area",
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
}
```

## Expected response

This case comes with an important caveat:

The actual replan depends on the dataset or the test environment. In a pure demo environment, this case may not always refute the hypothesis if the network does connect. That is why this scenario is especially useful with mocks or controlled datasets.

### In the expected refutation scenario

Expected:

* `status = "succeeded"` or a controlled `failed`, depending on policy
* at least one step with `verification.status = "refuted"`
* `replan_count >= 1`
* `plan_history` with more than one item

## What to check in trace

### `trace.replan_count`

Expected:

```text
>= 1
```

### `trace.plan_history`

Expected:

* length `>= 2`
* first item with `label = "initial"`
* following items like `replan_1`, `replan_2`, etc.

### `trace.verification_summary.refuted`

There must be at least one item.

Conceptually expected:

```json
{
  "id": "s1",
  "tool": "spatial.network_trace",
  "criteria": {
    "path": "data.path_found",
    "equals": true
  },
  "observed": false,
  "reason": "Evaluated equals on path 'data.path_found'."
}
```

### `trace.executed_outputs`

It must show:

* an initial step that fails or is refuted
* one or more later steps after the replan, if applicable

### `trace.stats`

Check that:

* `tool_steps_executed >= 1`
* `total_attempts >= 1`

---

# Quick validation checklist

## Case 1 — simple layer query

* run created as `queued`
* execution ends as `succeeded`
* plan with one tool
* `replan_count = 0`
* `trace.stats.tool_steps_executed = 1`

## Case 2 — multi-tool with references

* run executed correctly
* two or more tools
* second step with `depends_on`
* `resolved_args` already resolved
* `trace` consistent with the pipeline

## Case 3 — refuted hypothesis with replan

* `success_criteria` exists
* a `refuted` item exists, or the expected controlled behavior occurs
* `replan_count >= 1` in a controlled scenario
* `plan_history` with more than one plan

---

# Suggested manual commands

## Create run

```bash
curl -X POST http://localhost:8000/api/runs/ \
  -H "Authorization: Token YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d @examples/01_simple_layer_query.json
```

## Execute run

```bash
curl -X POST http://localhost:8000/api/runs/42/execute/ \
  -H "Authorization: Token YOUR_TOKEN"
```

## Fetch trace

```bash
curl http://localhost:8000/api/runs/42/trace/ \
  -H "Authorization: Token YOUR_TOKEN"
```

## Fetch steps

```bash
curl http://localhost:8000/api/runs/42/steps/ \
  -H "Authorization: Token YOUR_TOKEN"
```

---

# What to record when something fails

If a regression shows up, record at least:

* payload used
* run id
* response from `/runs/{id}/`
* response from `/runs/{id}/trace/`
* difference from the expected behavior
* whether the failure is in the:

  * planner
  * runner
  * serializer
  * tool
  * synthesizer

---

# Recommended use of this test set

## For demos

Use:

* case 1 to show the minimal flow
* case 2 to show multi-step reasoning
* case 3 to show verification and replan

## For QA

Always run after changes to:

* `planner.py`
* `plan_postprocessor.py`
* `runner.py`
* `serializers.py`
* `views.py`
* GIS tools

## For onboarding

Ask the new developer to:

1. create and execute the three runs
2. read the `trace`
3. explain what happened in each case
4. identify where each responsibility lives in the code

---

# Acceptance criteria for this test set

This manual test set is considered valid if it allows a quick check that:

* the framework responds
* the external contract is still stable
* the trace accurately reflects the execution
* multi-tool reasoning still works
* verification and replan have not been broken


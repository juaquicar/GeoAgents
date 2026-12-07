# GeoAgents Examples

This document collects the **official examples** and serves as a quick entry point for:

* framework demos
* manual testing
* technical onboarding
* functional validation of the agent cycle

The examples are meant as **conceptual fixtures** of the framework. They are not just API payloads: they represent canonical behaviors that GeoAgents must keep preserving.

---

# Goals of the official examples

The examples cover three key capabilities of the framework:

1. **simple layer query**
2. **multi-tool workflow with references**
3. **refuted hypothesis with replan**

These three cases cover the most important building blocks:

* planning
* execution
* references between steps
* verification
* basic replan
* trace and observability

---

# Location of the examples

The official examples live in two different, complementary places.

## 1) Examples used by the planner

They are reused as the system's canonical examples in:

```text
examples/canonical_plans.py
```

They are the only examples in the planner prompt. Each one shows which tool answers a kind of question and writes only the step fields that differ from their defaults.

## 2) Reproducible payloads

The input payloads live in:

```text
examples/01_simple_layer_query.json
examples/02_multi_tool_with_references.json
examples/03_refuted_hypothesis_with_replan.json
```

These files can be used directly with `curl`, Postman or any HTTP client.

---

# Case 1 — Simple layer query

## Goal

Validate the minimal flow of the framework.

This case checks:

* run creation
* simple execution
* plan with a single tool
* basic traceability
* no replan

## Payload

File:

```text
examples/01_simple_layer_query.json
```

Expected content:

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

## Expected behavior

Typical plan:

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

Expected results:

* `status = "succeeded"`
* `replan_count = 0`
* `plan_history` with a single plan
* `executed_outputs` with a single tool step
* `trace.stats.tool_steps_executed = 1`

## What to check in `trace`

* `trace.plan`
* `trace.plan_history`
* `trace.replan_count`
* `trace.executed_outputs[0].name`
* `trace.executed_outputs[0].attempt_count`
* `trace.executed_outputs[0].verification.status`
* `trace.executed_outputs[0].verification.reason`

---

# Case 2 — Multi-tool workflow with references

## Goal

Validate that GeoAgents can chain steps and resolve references between previous outputs and later arguments.

This case checks:

* multi-step reasoning
* explicit dependency between steps
* resolution of `$step:...`
* consistency of `resolved_args`

## Payload

File:

```text
examples/02_multi_tool_with_references.json
```

Expected content:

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

## Expected behavior

Typical plan:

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

Expected results:

* `status = "succeeded"`
* `executed_outputs` with two or more tool steps
* the second step depends on the first
* `resolved_args.point` appears already resolved, not as a `$step:...` string

## What to check in `trace`

* `trace.plan.steps`
* `trace.executed_outputs[0].name`
* `trace.executed_outputs[1].name`
* `trace.executed_outputs[1].depends_on`
* `trace.executed_outputs[1].resolved_args`
* `trace.verification_summary`

Critical point:

`resolved_args` must contain the final resolved value and not the textual reference.

---

# Case 3 — Refuted hypothesis with replan

## Goal

Validate the basic verification and replan cycle.

This case checks:

* `success_criteria`
* hypothesis evaluation
* `refuted` status
* `replan_count` increment
* plan history (`plan_history`) with more than one version

## Payload

File:

```text
examples/03_refuted_hypothesis_with_replan.json
```

Expected content:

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

## Expected behavior

Typical initial plan:

```json
{
  "steps": [
    {
      "id": "s1",
      "type": "tool",
      "name": "spatial.network_trace",
      "success_criteria": {
        "path": "data.path_found",
        "equals": true
      },
      "can_replan": true
    },
    {
      "type": "final"
    }
  ]
}
```

## Important note

This case depends on the dataset or the test environment.

If the real dataset does contain a valid route, the hypothesis will not be refuted. That is why this example works best as:

* a controlled QA case
* a prepared dataset
* a demo with mocks
* a conceptual fixture for the planner and the runner

## What to check in `trace`

* `trace.replan_count`
* `trace.plan_history`
* `trace.verification_summary.refuted`
* `trace.executed_outputs`
* `trace.stats`

If the refutation scenario happens correctly, you should see:

* at least one step with `verification.status = "refuted"`
* `replan_count >= 1`
* `plan_history` with two or more plans

---

# How to run the examples

## 1. Create run

Example:

```bash
curl -X POST http://localhost:8000/api/runs/ \
  -H "Authorization: Token YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d @examples/01_simple_layer_query.json
```

## 2. Execute run

```bash
curl -X POST http://localhost:8000/api/runs/42/execute/ \
  -H "Authorization: Token YOUR_TOKEN"
```

## 3. Fetch trace

```bash
curl http://localhost:8000/api/runs/42/trace/ \
  -H "Authorization: Token YOUR_TOKEN"
```

## 4. Fetch persisted steps

```bash
curl http://localhost:8000/api/runs/42/steps/ \
  -H "Authorization: Token YOUR_TOKEN"
```

---

# What each example validates

## Case 1

Validates:

* minimal flow
* basic run serialization
* simple traceability
* no replan

## Case 2

Validates:

* multi-tool reasoning
* references between steps
* argument resolution
* actual chaining of outputs

## Case 3

Validates:

* verifiable hypotheses
* `success_criteria`
* refutation
* replan
* `plan_history`

---

# Recommended use

## For demos

* case 1 to show the simplest flow
* case 2 to show multi-step reasoning
* case 3 to show verification and replan

## For QA

Run these examples after changes to:

* `planner.py`
* `plan_postprocessor.py`
* `runner.py`
* `serializers.py`
* `views.py`
* GIS tools

## For onboarding

Ask the new developer to:

1. run the three examples
2. read the `trace` output
3. identify what the planner did
4. explain how the steps were resolved
5. locate where each responsibility lives in the code

---

# Related documents

To fully understand these examples, it is also worth reading:

* `docs/architecture.md`
* `docs/api.md`
* `docs/tools.md`
* `docs/usage.md`
* `docs/manual_regression.md`

---

# Acceptance criteria

The official examples are considered well maintained if:

* they remain reproducible
* the `trace` correctly reflects the expected behavior
* the external contract is still stable
* the planner still produces coherent plans
* the executed steps remain interpretable
* verifications and replans do not break after internal changes

---

# Summary

These three official examples are the practical foundation because they show that GeoAgents can already behave as a traceable, defensible agent:

* it plans
* it executes
* it verifies
* it replans
* it synthesizes
* it exposes everything through the API


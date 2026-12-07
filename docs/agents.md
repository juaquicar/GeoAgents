# GeoAgents Agents

An agent is a system configuration that defines:

- allowed tools
- system prompt
- behavior profile
- operational limits on the agent's reasoning

In GeoAgents, an `Agent` does not execute tools by itself and has no memory of its own. Its role is to define the frame within which the runner can plan and execute a `Run`.

---

# Agent model

Main fields:

```text
name
system_prompt
profile
tool_allowlist
is_active
```

Practical meaning of each field:

* `name`: functional name of the agent.
* `system_prompt`: base instructions for the agent's behavior.
* `profile`: depth or aggressiveness of the reasoning.
* `tool_allowlist`: closed list of tools authorized for that agent.
* `is_active`: enables or disables use of the agent.

---

# Profiles

GeoAgents supports three base profiles.

---

## compact

Minimal mode.

Goal:

answer the query with as few tools as possible and at the lowest reasonable execution cost.

Example:

```text
intersects -> intersects only
```

When to use it:

* simple queries
* contexts where latency matters
* lightweight integrations
* quick answers in a viewer or API

---

## rich

Enriched mode.

Goal:

answer the query with somewhat more context and traceability, avoiding redundancy.

Example:

```text
intersects + context_pack
```

When to use it:

* explanatory answers
* general GIS use cases
* analysis for end users
* situations where combining result and context is useful

---

## investigate

Exploratory mode.

Goal:

allow deeper, multi-step analysis with greater capacity for cross-checking or verification.

Example:

```text
query_layer
nearby
intersects
```

It can also include workflows such as:

```text
query_layer -> nearby -> network_trace
```

When to use it:

* debugging
* complex analysis
* technical inspection
* workflows where the detail of the reasoning matters

---

# Tool allowlist

Each agent defines which tools it can use.

Example:

```python
[
    "spatial.summary",
    "spatial.query_layer",
    "spatial.nearby",
    "spatial.intersects",
    "spatial.context_pack",
    "spatial.network_trace",
]
```

This prevents the LLM from invoking tools that are not allowed and makes tool selection a capability governed by configuration.

The `tool_allowlist` serves several purposes:

* security
* domain control
* fewer planner errors
* reproducibility
* specialization per agent

---

# Agent example

```python
from agents_core.models import Agent

Agent.objects.create(
    name="GIS Agent",
    system_prompt="You are an agent expert in geospatial analysis",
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

# Actual responsibility of an Agent

An `Agent` in GeoAgents is not a complete autonomous entity. Its actual responsibility is to:

* bound the planner's decision space
* define the reasoning style
* control which tools can enter the plan
* modulate the depth of the analysis
* indirectly condition plan normalization

Actual execution belongs to the runner.

---

# Phase 1: A real agent

GeoAgents includes capabilities for a more robust and traceable execution cycle.

## Multi-tool reasoning

The planner can propose multiple tools in an explicit order.

This makes it possible to build workflows such as:

* explore a layer
* reuse the result in a later step
* verify a hypothesis
* synthesize the final answer

Conceptual example:

```text
query_layer -> nearby -> final
```

## Verifiable hypotheses

Each step of type tool can include:

* `hypothesis`
* `verification_target`
* `success_criteria`

This makes each step a unit that is not only executable but also evaluable.

The planner writes these fields only when they differ from the default: a step without `success_criteria` is verified with the criterion of its tool (for example `data.items` not empty for `spatial.query_layer`), and `verification_target` falls back to `hypothesis`. A plan sent by hand can set all of them.

Example:

```json
{
  "id": "s1",
  "type": "tool",
  "name": "spatial.network_trace",
  "hypothesis": "A valid network route exists between the points",
  "verification_target": "Confirm whether path_found is true",
  "success_criteria": {
    "path": "data.path_found",
    "equals": true
  }
}
```

## References between steps

Arguments accept references of the form:

```text
$step:s1.data.features.0.centroid
```

This lets a later step directly consume the output of an earlier step.

## Execution control

Each step can define:

* `depends_on`
* `on_fail`
* `required`
* `timeout_s`
* `max_retries`
* `retry_backoff_s`
* `can_replan`

This means the agent is not a simple blind sequence of tools, but a controlled and observable flow.

Runner behavior:

* **`timeout_s` cancels the query.** While the step is running, the GIS connections limit `statement_timeout` to the time it has left, so PostgreSQL cuts off the query when the deadline expires. The step ends up with `ok: false` and the error `step timeout exceeded`. Tools that do not go through the GIS database (computation in Python) are only marked as exceeded when they finish.
* **A replan does not repeat what already succeeded.** The new plan is walked from the beginning, but a step with the same tool and the same arguments as another one already executed successfully reuses its result. In `executed_outputs` it appears with `reused: true` and `attempt_count: 0`.
* **A step that cannot be resolved does not bring down the run.** If its `depends_on` does not exist or a `$step:` reference cannot be resolved (for example, because the previous step failed), the step is recorded with `skipped: true` and `ok: false` without being executed, and its policy is applied: `on_fail: continue` carries on; `abort` triggers a replan or aborts.

---

# Multi-tool step example

```json
{
  "id": "s2",
  "type": "tool",
  "name": "spatial.nearby",
  "depends_on": ["s1"],
  "hypothesis": "There are points near the center detected in s1",
  "on_fail": "continue",
  "args": {
    "layer": "demo_points",
    "point": "$step:s1.data.features.0.centroid",
    "radius_m": 100
  }
}
```

---

# What “a real agent” means today in GeoAgents

In the current state of the framework, an agent can already:

* plan several steps
* chain tools
* reuse previous outputs
* verify hypotheses
* record attempts and timings
* replan in a basic way
* produce a final synthesis based on evidence

The agent's logical cycle is:

```text
plan -> execute -> verify -> optional replan -> synthesize
```

---

# What the Agent does not solve yet

Although Phase 1.5 leaves the agent well consolidated, it does not yet imply:

* persistent memory between runs
* stable learning between episodes
* advanced reusable heuristics
* parallelization of branches
* adaptive selection based on history

That belongs to later phases of the roadmap.

---

# Best practices for defining agents

* keep `tool_allowlist` as closed as possible
* use `compact` when latency or cost matters a lot
* use `rich` as the general default profile
* use `investigate` for technical analysis agents
* do not mix irrelevant tools from different domains in the same allowlist
* treat the `system_prompt` as a decision guide, not as a substitute for validation

---

# Recommendations by agent type

## GIS viewer agent

Suggested profile:

```text
rich
```

Suggested tools:

* `spatial.query_layer`
* `spatial.nearby`
* `spatial.intersects`
* `spatial.context_pack`

## Network agent

Suggested profile:

```text
investigate
```

Suggested tools:

* `spatial.query_layer`
* `spatial.network_trace`
* `spatial.intersects`

## Quick inspection agent

Suggested profile:

```text
compact
```

Suggested tools:

* one or two specialized tools
* avoid long pipelines




# GeoAgents API

The GeoAgents API exposes the core of the agent framework through REST resources for:

* agents (`agents`)
* runs (`runs`)
* execution traces (`trace`)
* persisted steps (`steps`)
* operational memory persisted within each run (`run_memory`)
* derived episodic memory (`episode`)

It lets you:

* list and query the available agents
* create runs (`Run`)
* execute a run on demand
* inspect the final result
* review the persisted steps in detail
* audit the plan, the replans, the verifications and the execution times
* retrieve structured memory from previous runs
* filter runs by verification status, domain, tool, layer or analysis type

The API is designed to integrate with:

* GIS viewers
* web applications
* backends
* automation scripts
* debugging and observability tools
* agent evaluation and benchmarking pipelines

---

# API architecture

The actual execution flow is:

```text
Client
│
▼
GeoAgents API
│
▼
Run
│
▼
Planner
│
▼
Tool execution
│
▼
Verification / optional replan
│
▼
Synthesizer
│
▼
Persistent run intelligence
```

In terms of the agent's logical cycle:

```text
plan -> execute -> verify -> optional replan -> synthesize -> persist memory
```

---

# Base URL

Example prefix:

```text
/api/agents/
```

With the current router, the published resources are:

```text
/api/agents/agents/
/api/runs/
```

Relevant derived endpoints:

```text
/api/runs/{id}/execute/
/api/runs/{id}/steps/
/api/runs/{id}/trace/
```

---

# Authentication

The viewsets require authentication and are currently protected with DRF authenticated-user permissions.

Depending on the project configuration, you can use:

* Django session
* DRF token
* other DRF-compatible mechanisms

Example with a DRF token:

```text
Authorization: Token <token>
```

Note: in the current implementation, the correct documented scheme for DRF tokens is `Token`, not `Bearer`.

---

# Main resources

## Agent

Represents a configurable agent of the framework.

Relevant fields:

* `id`
* `name`
* `system_prompt`
* `is_active`
* `tool_allowlist`
* `profile`
* `created_at`

## Run

Represents an execution of an agent for a specific user.

Relevant fields:

* `id`
* `agent`
* `agent_name`
* `user`
* `session_id` — conversational session identifier (optional). Runs with the same `session_id` form a multi-turn thread; the planner receives a condensed history of previous turns.
* `status`
* `input_json`
* `output_json`
* `final_text`
* `error`
* `verification_summary`
* `replan_count`
* `plan_history`
* `executed_outputs`
* `llm_usage`: LLM usage in the run. `stages` holds one entry per phase (`plan`, `replan_N`, `synthesize`) and `total` holds the sum; each one has `calls`, `prompt_tokens`, `completion_tokens`, `cached_tokens` and `latency_ms`. `cached_tokens` are the input tokens that the provider served from its prefix cache.
* `run_memory`
* `episode`
* `created_at`
* `started_at`
* `ended_at`

## RunStep

Represents a persisted step of the execution cycle.

Relevant fields:

* `id`
* `run`
* `idx`
* `kind`
* `name`
* `input_json`
* `output_json`
* `latency_ms`
* `error`
* `created_at`

---

# Run statuses

A run can go through these statuses:

```text
queued
running
succeeded
failed
```

In the current implementation, a newly created run starts as `queued`.

Important: `status = succeeded` means that the technical execution of the run completed correctly. The actual analytical result of the hypothesis is expressed through:

* `verification_summary`
* `run_memory.verification_status`
* `episode.verification_status`
* `episode.success`
* `failure_modes`

It is perfectly valid for a run to end as `succeeded` while its main hypothesis ends up `refuted`.

---

# Endpoints

## 1) List agents

```http
GET /api/agents/agents/
```

### Response

```json
[
  {
    "id": 1,
    "name": "geo-agent",
    "system_prompt": "",
    "is_active": true,
    "tool_allowlist": [
      "spatial.query_layer",
      "spatial.intersects",
      "spatial.nearby",
      "spatial.context_pack",
      "spatial.network_trace"
    ],
    "profile": "investigate",
    "created_at": "2026-03-20T12:00:00+01:00"
  }
]
```

---

## 2) Get an agent

```http
GET /api/agents/agents/{id}/
```

### Response

```json
{
  "id": 1,
  "name": "geo-agent",
  "system_prompt": "",
  "is_active": true,
  "tool_allowlist": [
    "spatial.query_layer",
    "spatial.intersects",
    "spatial.nearby",
    "spatial.context_pack",
    "spatial.network_trace"
  ],
  "profile": "rich",
  "created_at": "2026-03-20T12:00:00+01:00"
}
```

---

## 3) Create a run

Creates the run record. It does not execute the agent yet.

```http
POST /api/runs/
```

### Request

```json
{
  "agent": 1,
  "session_id": "session-abc123",
  "input_json": {
    "goal": "Check whether a valid network route exists between two points",
    "map_context": {
      "bbox": {
        "west": -6.06,
        "south": 37.32,
        "east": -6.05,
        "north": 37.33
      },
      "zoom": 18
    },
    "trace_context": {
      "start_point": {
        "lon": -6.06,
        "lat": 37.3201
      },
      "end_point": {
        "lon": -6.051,
        "lat": 37.3299
      }
    }
  }
}
```

The `session_id` field is optional. If omitted, the run is independent (no session history). If included, the planner will receive a condensed summary of the latest runs in the same session as additional context.

`input_json.language` is optional too: a code (`"es"`, `"en"`) or a language name for the answer of this run. Without it the answer follows `AGENTS_RESPONSE_LANGUAGE`, which defaults to the language of the goal.

```json
{
  "agent": 1,
  "input_json": {
    "goal": "Check whether a valid network route exists between two points"
  }
}
```

### Response

```json
{
  "id": 42,
  "agent": 1,
  "agent_name": "geo-agent",
  "user": 7,
  "session_id": "session-abc123",
  "status": "queued",
  "input_json": {
    "goal": "Check whether a valid network route exists between two points",
    "map_context": {
      "bbox": {
        "west": -6.06,
        "south": 37.32,
        "east": -6.05,
        "north": 37.33
      },
      "zoom": 18
    },
    "trace_context": {
      "start_point": {
        "lon": -6.06,
        "lat": 37.3201
      },
      "end_point": {
        "lon": -6.051,
        "lat": 37.3299
      }
    }
  },
  "output_json": {},
  "final_text": "",
  "error": "",
  "verification_summary": {
    "verified": [],
    "refuted": [],
    "inconclusive": [],
    "not_evaluated": [],
    "counts": {
      "verified": 0,
      "refuted": 0,
      "inconclusive": 0,
      "not_evaluated": 0
    }
  },
  "replan_count": 0,
  "plan_history": [],
  "executed_outputs": [],
  "run_memory": null,
  "episode": null,
  "created_at": "2026-03-20T13:00:00+01:00",
  "started_at": null,
  "ended_at": null
}
```

---

## 4) List the authenticated user's runs

```http
GET /api/runs/
```

This endpoint returns only the runs of the authenticated user.

It also supports persisted-memory filters. The most useful ones are:

* `verification_status`
* `domain`
* `tool`
* `layer`
* `analysis_type`

Examples:

```http
GET /api/runs/?verification_status=refuted
GET /api/runs/?tool=spatial.network_trace
GET /api/runs/?domain=network
GET /api/runs/?analysis_type=network_trace
GET /api/runs/?layer=demo_lines
```

### Response

```json
[
  {
    "id": 42,
    "agent": 1,
    "agent_name": "geo-agent",
    "user": 7,
    "status": "succeeded",
    "input_json": {
      "goal": "Check whether a valid network route exists between two points"
    },
    "output_json": {
      "ok": true
    },
    "final_text": "A valid route was found.",
    "error": "",
    "verification_summary": {
      "verified": [
        {
          "id": "s1",
          "tool": "spatial.network_trace",
          "hypothesis": "A valid network route exists between both points",
          "target": "Check whether path_found is true",
          "reason": "Evaluated equals on path 'data.path_found'.",
          "observed": true,
          "criteria": {
            "path": "data.path_found",
            "equals": true
          },
          "ok": true,
          "error": ""
        }
      ],
      "refuted": [],
      "inconclusive": [],
      "not_evaluated": [],
      "counts": {
        "verified": 1,
        "refuted": 0,
        "inconclusive": 0,
        "not_evaluated": 0
      }
    },
    "replan_count": 0,
    "plan_history": [],
    "executed_outputs": [],
    "run_memory": {
      "normalized_goal": "check whether a valid network route exists between two points",
      "goal_signature": "check|valid|network|route|points",
      "domain": "network",
      "analysis_types": [
        "network_trace",
        "verification_driven"
      ],
      "layers": [
        "demo_lines"
      ],
      "tools_used": [
        "spatial.network_trace"
      ],
      "tool_sequence_signature": "spatial.network_trace",
      "verification_status": "verified",
      "failure_modes": []
    },
    "episode": {
      "domain": "network",
      "tools_used": [
        "spatial.network_trace"
      ],
      "tool_sequence": [
        "spatial.network_trace"
      ],
      "verification_status": "verified",
      "success": true,
      "failure_mode": "",
      "failure_modes": []
    },
    "created_at": "2026-03-20T13:00:00+01:00",
    "started_at": "2026-03-20T13:00:01+01:00",
    "ended_at": "2026-03-20T13:00:02+01:00"
  }
]
```

---

## 5) Get a run

```http
GET /api/runs/{id}/
```

Returns the serialized run with the final result, verifications, plans, executed outputs, persisted memory and derived episode.

### Response

```json
{
  "id": 42,
  "agent": 1,
  "agent_name": "geo-agent",
  "user": 7,
  "status": "succeeded",
  "input_json": {
    "goal": "Check whether a valid network route exists between two points"
  },
  "output_json": {
    "ok": true,
    "goal": "Check whether a valid network route exists between two points",
    "plan": {
      "steps": [
        {
          "id": "s1",
          "type": "tool",
          "name": "spatial.network_trace"
        },
        {
          "type": "final"
        }
      ]
    }
  },
  "final_text": "A valid route was found.",
  "error": "",
  "verification_summary": {
    "verified": [
      {
        "id": "s1",
        "tool": "spatial.network_trace",
        "hypothesis": "A valid network route exists between both points",
        "target": "Check whether path_found is true",
        "reason": "Evaluated equals on path 'data.path_found'.",
        "observed": true,
        "criteria": {
          "path": "data.path_found",
          "equals": true
        },
        "ok": true,
        "error": ""
      }
    ],
    "refuted": [],
    "inconclusive": [],
    "not_evaluated": [],
    "counts": {
      "verified": 1,
      "refuted": 0,
      "inconclusive": 0,
      "not_evaluated": 0
    }
  },
  "replan_count": 0,
  "plan_history": [
    {
      "label": "initial",
      "steps": [
        {
          "id": "s1",
          "type": "tool",
          "name": "spatial.network_trace"
        },
        {
          "type": "final"
        }
      ]
    }
  ],
  "executed_outputs": [
    {
      "id": "s1",
      "type": "tool",
      "name": "spatial.network_trace",
      "ok": true,
      "error": "",
      "attempt_count": 1,
      "latency_ms": 10,
      "latency_ms_total": 10,
      "verification": {
        "status": "verified",
        "observed": true,
        "reason": "Evaluated equals on path 'data.path_found'."
      }
    }
  ],
  "run_memory": {
    "normalized_goal": "check whether a valid network route exists between two points",
    "goal_signature": "check|valid|network|route|points",
    "domain": "network",
    "analysis_types": [
      "network_trace",
      "verification_driven"
    ],
    "layers": [
      "demo_lines"
    ],
    "tools_used": [
      "spatial.network_trace"
    ],
    "tool_sequence_signature": "spatial.network_trace",
    "final_plan": {
      "steps": [
        {
          "id": "s1",
          "type": "tool",
          "name": "spatial.network_trace"
        },
        {
          "type": "final"
        }
      ]
    },
    "plan_history": [
      {
        "label": "initial",
        "steps": [
          {
            "id": "s1",
            "type": "tool",
            "name": "spatial.network_trace"
          },
          {
            "type": "final"
          }
        ]
      }
    ],
    "structured_results": {
      "tool_count": 1,
      "successful_tools": 1,
      "failed_tools": 0
    },
    "verification_summary": {
      "counts": {
        "verified": 1,
        "refuted": 0,
        "inconclusive": 0,
        "not_evaluated": 0
      }
    },
    "verification_status": "verified",
    "outcome": {
      "status": "succeeded",
      "ok": true,
      "replan_count": 0,
      "tool_steps_executed": 1
    },
    "errors": [],
    "failure_modes": [],
    "replans": []
  },
  "episode": {
    "normalized_goal": "check whether a valid network route exists between two points",
    "goal_signature": "check|valid|network|route|points",
    "domain": "network",
    "analysis_types": [
      "network_trace",
      "verification_driven"
    ],
    "tools_used": [
      "spatial.network_trace"
    ],
    "tool_sequence": [
      "spatial.network_trace"
    ],
    "tool_sequence_signature": "spatial.network_trace",
    "outcome_status": "succeeded",
    "verification_status": "verified",
    "success": true,
    "failure_mode": "",
    "failure_modes": [],
    "recommended_strategy": "Effective sequence detected: spatial.network_trace. Recommended next start: spatial.network_trace."
  },
  "created_at": "2026-03-20T13:00:00+01:00",
  "started_at": "2026-03-20T13:00:01+01:00",
  "ended_at": "2026-03-20T13:00:02+01:00"
}
```

---

## 6) Execute a run

Starts the execution of an already created run.

```http
POST /api/runs/{id}/execute/
```

If the run is already executing, it responds with `409`. A run that has been in `running` for more than `AGENTS_RUN_STALE_AFTER_S` seconds (900) is considered hung and can be launched again.

### In the background

```http
POST /api/runs/{id}/execute/?async=true
```

Responds with `202` immediately and executes the run in the background. `{"async": true}` in the body also works.

With `AGENTS_RUN_EXECUTOR=thread` (default) the run starts in a thread of the web process and the response shows it as `running`; with `AGENTS_ASYNC_MAX_RUNS` (4) runs already in progress, it responds with `429`. With `AGENTS_RUN_EXECUTOR=worker` the run is queued in the database (`status` `queued`, `enqueued_at` set) and executed by `python manage.py run_worker`; there is no `429` in this mode.

Progress is polled with:

```http
GET /api/runs/{id}/progress/?after=<idx>
```

```json
{
  "id": 42,
  "status": "running",
  "done": false,
  "error": "",
  "final_text": "",
  "last_idx": 3,
  "steps": [
    {"idx": 2, "kind": "llm", "name": "llm.plan", "ok": true, "reused": false, "latency_ms": 1840, "error": "", "created_at": "..."},
    {"idx": 3, "kind": "tool", "name": "spatial.nearby", "ok": true, "reused": false, "latency_ms": 35, "error": "", "created_at": "..."}
  ]
}
```

- `steps` holds only the steps with an `idx` greater than `after`, without inputs or outputs (that is what `/steps/` is for). Pass the received `last_idx` as `after` in the next call.
- Steps are recorded as each one finishes. With `done: true` the run has finished: `final_text` is filled in and the full result is in `GET /api/runs/{id}/`.
- Threads die with the process: after a restart the run stays in `running` until it expires and is relaunched. Long workloads or multiple workers require an external queue.

### Response

Without `async`, it returns the same enriched run serializer, already updated after the execution.

Summarized example of a verified case:

```json
{
  "id": 42,
  "agent": 1,
  "agent_name": "geo-agent",
  "user": 7,
  "status": "succeeded",
  "output_json": {
    "ok": true,
    "goal": "Check whether a valid network route exists between two points",
    "plan": {
      "steps": [
        {
          "id": "s1",
          "type": "tool",
          "name": "spatial.network_trace",
          "args": {
            "layer": "demo_lines",
            "start_point": {
              "lon": -6.055,
              "lat": 37.325
            },
            "end_point": {
              "lon": -6.056,
              "lat": 37.326
            }
          },
          "required": true,
          "success_criteria": {
            "path": "data.path_found",
            "equals": true
          }
        },
        {
          "type": "final"
        }
      ]
    },
    "final_text": "A valid route was found.",
    "plan_history": [
      {
        "label": "initial",
        "steps": [
          {
            "id": "s1",
            "type": "tool",
            "name": "spatial.network_trace"
          },
          {
            "type": "final"
          }
        ]
      }
    ],
    "replan_count": 0,
    "executed_outputs": [
      {
        "id": "s1",
        "type": "tool",
        "name": "spatial.network_trace",
        "ok": true,
        "data": {
          "path_found": true
        },
        "error": "",
        "required": true,
        "depends_on": [],
        "attempt_count": 1,
        "latency_ms": 10,
        "latency_ms_total": 10,
        "resolved_args": {
          "layer": "demo_lines",
          "start_point": {
            "lon": -6.055,
            "lat": 37.325
          },
          "end_point": {
            "lon": -6.056,
            "lat": 37.326
          }
        },
        "success_criteria": {
          "path": "data.path_found",
          "equals": true
        },
        "verification": {
          "status": "verified",
          "target": "Check whether path_found is true",
          "criteria": {
            "path": "data.path_found",
            "equals": true
          },
          "observed": true,
          "reason": "Evaluated equals on path 'data.path_found'."
        }
      }
    ],
    "verification_summary": {
      "verified": [
        {
          "id": "s1",
          "tool": "spatial.network_trace",
          "observed": true
        }
      ],
      "refuted": [],
      "inconclusive": [],
      "not_evaluated": [],
      "counts": {
        "verified": 1,
        "refuted": 0,
        "inconclusive": 0,
        "not_evaluated": 0
      }
    }
  },
  "final_text": "A valid route was found.",
  "verification_summary": {
    "verified": [
      {
        "id": "s1",
        "tool": "spatial.network_trace",
        "observed": true
      }
    ],
    "refuted": [],
    "inconclusive": [],
    "not_evaluated": [],
    "counts": {
      "verified": 1,
      "refuted": 0,
      "inconclusive": 0,
      "not_evaluated": 0
    }
  },
  "replan_count": 0,
  "run_memory": {
    "verification_status": "verified",
    "tools_used": [
      "spatial.network_trace"
    ]
  },
  "episode": {
    "verification_status": "verified",
    "success": true
  }
}
```

Summarized example of a refuted case with a recorded replan:

```json
{
  "id": 99,
  "agent": 1,
  "agent_name": "geo-agent",
  "user": 7,
  "status": "succeeded",
  "output_json": {
    "ok": true,
    "goal": "Trace a network route between two disconnected points",
    "replan_count": 1,
    "executed_outputs": [
      {
        "id": "s1",
        "type": "tool",
        "name": "spatial.network_trace",
        "ok": true,
        "data": {
          "path_found": false,
          "reason": "snap_distance_exceeded",
          "start_snap_m": 109.40,
          "end_snap_m": 417.54
        },
        "verification": {
          "status": "refuted",
          "target": "Check whether path_found is true",
          "criteria": {
            "path": "data.path_found",
            "equals": true
          },
          "observed": false,
          "reason": "Evaluated equals on path 'data.path_found'."
        }
      }
    ],
    "verification_summary": {
      "verified": [],
      "refuted": [
        {
          "id": "s1",
          "tool": "spatial.network_trace",
          "observed": false
        }
      ],
      "inconclusive": [],
      "not_evaluated": [],
      "counts": {
        "verified": 0,
        "refuted": 1,
        "inconclusive": 0,
        "not_evaluated": 0
      }
    }
  },
  "run_memory": {
    "verification_status": "refuted",
    "failure_modes": [
      "verification_refuted"
    ],
    "replans": [
      {
        "label": "replan_1"
      }
    ]
  },
  "episode": {
    "verification_status": "refuted",
    "success": false,
    "failure_mode": "verification_refuted",
    "failure_modes": [
      "verification_refuted"
    ],
    "replan_count": 1
  }
}
```

---

## 7) Get the persisted steps of a run

```http
GET /api/runs/{id}/steps/
```

Returns the `RunStep` records stored in the database.

### Response

```json
[
  {
    "id": 1,
    "run": 42,
    "idx": 1,
    "kind": "system",
    "name": "run.start",
    "input_json": {
      "agent_id": 1,
      "user_id": 7
    },
    "output_json": {
      "status": "running"
    },
    "latency_ms": 0,
    "error": "",
    "created_at": "2026-03-20T13:00:01+01:00"
  },
  {
    "id": 2,
    "run": 42,
    "idx": 2,
    "kind": "llm",
    "name": "llm.plan",
    "input_json": {
      "goal": "Check whether a valid network route exists between two points",
      "execution_context": {}
    },
    "output_json": {
      "steps": [
        {
          "id": "s1",
          "type": "tool",
          "name": "spatial.network_trace"
        },
        {
          "type": "final"
        }
      ]
    },
    "latency_ms": 0,
    "error": "",
    "created_at": "2026-03-20T13:00:01+01:00"
  }
]
```

---

## 8) Get the full trace of a run

```http
GET /api/runs/{id}/trace/
```

This endpoint is the most useful one for debugging, observability and advanced integration.

It includes:

* run metadata
* persisted steps
* aggregated trace
* final plan
* replan history
* executed outputs
* verification summary
* aggregated metrics
* persisted run memory
* derived episode

### Response

```json
{
  "id": 42,
  "agent": 1,
  "agent_name": "geo-agent",
  "user": 7,
  "status": "succeeded",
  "input_json": {
    "goal": "full API execution"
  },
  "output_json": {
    "ok": true
  },
  "final_text": "synthesis from API",
  "error": "",
  "created_at": "2026-03-20T13:48:27.355458+01:00",
  "started_at": "2026-03-20T13:48:27.358430+01:00",
  "ended_at": "2026-03-20T13:48:27.364528+01:00",
  "steps": [
    {
      "id": 1,
      "run": 42,
      "idx": 1,
      "kind": "system",
      "name": "run.start",
      "input_json": {
        "agent_id": 1,
        "user_id": 7
      },
      "output_json": {
        "status": "running"
      },
      "latency_ms": 0,
      "error": "",
      "created_at": "2026-03-20T13:48:27.360085+01:00"
    }
  ],
  "trace": {
    "goal": "full API execution",
    "plan": {
      "steps": [
        {
          "id": "s1",
          "type": "tool",
          "name": "spatial.network_trace"
        },
        {
          "type": "final"
        }
      ]
    },
    "plan_history": [
      {
        "label": "initial",
        "steps": [
          {
            "id": "s1",
            "type": "tool",
            "name": "spatial.network_trace"
          },
          {
            "type": "final"
          }
        ]
      }
    ],
    "replan_count": 0,
    "executed_outputs": [
      {
        "id": "s1",
        "type": "tool",
        "name": "spatial.network_trace",
        "ok": true,
        "error": "",
        "attempt_count": 1,
        "latency_ms": 10,
        "latency_ms_total": 10,
        "verification": {
          "status": "verified",
          "observed": true,
          "reason": "Evaluated equals on path 'data.path_found'."
        }
      }
    ],
    "verification_summary": {
      "verified": [
        {
          "id": "s1",
          "tool": "spatial.network_trace",
          "ok": true,
          "hypothesis": "A valid network route exists between both points",
          "target": "Check whether path_found is true",
          "criteria": {
            "path": "data.path_found",
            "equals": true
          },
          "observed": true,
          "reason": "Evaluated equals on path 'data.path_found'.",
          "depends_on": [],
          "resolved_args": {
            "layer": "demo_lines",
            "start_point": {
              "lon": -6.055,
              "lat": 37.325
            },
            "end_point": {
              "lon": -6.056,
              "lat": 37.326
            }
          },
          "attempt_count": 1,
          "error": ""
        }
      ],
      "refuted": [],
      "inconclusive": [],
      "not_evaluated": [],
      "counts": {
        "verified": 1,
        "refuted": 0,
        "inconclusive": 0,
        "not_evaluated": 0
      }
    },
    "stats": {
      "tool_steps_executed": 1,
      "total_attempts": 1,
      "total_latency_ms": 10,
      "persisted_steps": 5
    }
  },
  "run_memory": {
    "verification_status": "verified",
    "tools_used": [
      "spatial.network_trace"
    ]
  },
  "episode": {
    "verification_status": "verified",
    "success": true
  }
}
```

---

# Multi-turn sessions

GeoAgents supports multi-turn conversations through the `session_id` field on the Run. When several runs share the same `session_id`, the planner automatically receives a condensed summary of the latest turns of the session as additional context.

## How it works

1. The client generates or reuses a `session_id` (any string up to 64 characters).
2. Each run is created with that `session_id`.
3. When planning, the runner retrieves the latest `succeeded` runs with that `session_id` (up to 5, the most recent ones) and summarizes them in a `session_context`.
4. The planner can reference the previous context to avoid repeating analyses, refine earlier results or put the new query in context.

## Example: two-turn conversation

**Turn 1** — general exploration:

```json
POST /api/runs/
{
  "agent": 1,
  "session_id": "conv-user-42",
  "input_json": {
    "goal": "What features are in this area?",
    "map_context": {
      "bbox": {"west": -6.06, "south": 37.32, "east": -6.05, "north": 37.33},
      "zoom": 18
    }
  }
}
```

After execution, `final_text` returns something like:
> "3 type A points and 1 type B polygon were detected in the area."

**Turn 2** — follow-up question in the same session:

```json
POST /api/runs/
{
  "agent": 1,
  "session_id": "conv-user-42",
  "input_json": {
    "goal": "Do the type A points intersect the polygon detected earlier?",
    "map_context": {
      "bbox": {"west": -6.06, "south": 37.32, "east": -6.05, "north": 37.33},
      "zoom": 18
    }
  }
}
```

The planner receives the condensed history of turn 1 in its prompt:

```json
"session_context": [
  {
    "run_id": 10,
    "goal": "What features are in this area?",
    "final_text": "3 type A points and 1 type B polygon were detected in the area.",
    "tools_used": ["spatial.query_layer", "spatial.context_pack"]
  }
]
```

With that information, the planner can interpret "the type A points" and "the polygon detected earlier" without needing additional context from the client.

## Notes

* A run without a `session_id` is treated as an independent query.
* The history is limited to the latest 5 runs with `status = succeeded` for the same agent and the same session.
* The `final_text` summary is truncated to 500 characters per turn to avoid saturating the prompt.
* The `session_id` has no internal semantics for the server: it is an opaque identifier defined by the client.

---

# Usual input model

The API does not impose a single shape beyond `input_json`, but the typical case is:

```json
{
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
}
```

For network trace, the recommended shape is:

```json
{
  "agent": 1,
  "input_json": {
    "goal": "Trace a network route between two points",
    "map_context": {
      "bbox": {
        "west": -6.06,
        "south": 37.32,
        "east": -6.05,
        "north": 37.33
      },
      "zoom": 18
    },
    "trace_context": {
      "start_point": {
        "lon": -6.06,
        "lat": 37.3201
      },
      "end_point": {
        "lon": -6.051,
        "lat": 37.3299
      }
    }
  }
}
```

A direct `tool_call` can also be used inside `input_json` if the runner supports it for direct execution of a tool:

```json
{
  "agent": 1,
  "input_json": {
    "goal": "force refuted trace",
    "tool_call": {
      "name": "spatial.network_trace",
      "args": {
        "layer": "demo_lines",
        "start_point": {
          "lon": -6.06,
          "lat": 37.3201
        },
        "end_point": {
          "lon": -6.051,
          "lat": 37.3299
        },
        "bbox": {
          "west": -6.06,
          "south": 37.32,
          "east": -6.05,
          "north": 37.33
        },
        "include_geom": true,
        "max_snap_distance_m": 20
      }
    }
  }
}
```

---

# Trace semantics

## plan

Contains the plan that was finally executed.

## plan_history

Stores the plan history, including the initial plan and any replans.

## executed_outputs

List of executed tool steps with:

* `id`
* `name`
* `resolved_args`
* `ok`
* `data`
* `error`
* `attempts`
* `attempt_count`
* `latency_ms`
* `latency_ms_total`
* `verification`

## verification_summary

Groups the results by status:

* `verified`
* `refuted`
* `inconclusive`
* `not_evaluated`

and includes a `counts` block.

## run_memory

Persisted operational memory of the run. It summarizes the execution in a structure that is useful for filtering, retrieval and analytics.

Common fields:

* `normalized_goal`
* `goal_signature`
* `domain`
* `analysis_types`
* `layers`
* `tools_used`
* `tool_sequence_signature`
* `final_plan`
* `plan_history`
* `structured_results`
* `verification_summary`
* `verification_status`
* `outcome`
* `errors`
* `failure_modes`
* `replans`

## episode

Episodic memory derived from the execution. It summarizes the agent's resolution pattern and the final result of the hypothesis.

Common fields:

* `normalized_goal`
* `goal_signature`
* `domain`
* `analysis_types`
* `tools_used`
* `tool_sequence`
* `tool_sequence_signature`
* `outcome_status`
* `verification_status`
* `success`
* `failure_mode`
* `failure_modes`
* `recommended_strategy`
* `verification_summary`
* `evidence`
* `replan_count`

## stats

Aggregated metrics of the run:

* `tool_steps_executed`
* `total_attempts`
* `total_latency_ms`
* `persisted_steps`

---

# Per-user isolation

The `runs` resource is filtered by authenticated user, so each user can only list and access their own runs.

Operations on other users' runs must respond with `404`.

---

# JavaScript integration example

```javascript
const createRes = await fetch("/api/runs/", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "Authorization": "Token YOUR_TOKEN"
  },
  body: JSON.stringify({
    agent: 1,
    session_id: "conv-user-42",   // optional, for multi-turn conversations
    input_json: {
      goal: "Trace a route through the network",
      map_context: {
        bbox: {
          west: -6.06,
          south: 37.32,
          east: -6.05,
          north: 37.33
        },
        zoom: 18
      }
    }
  })
});

const run = await createRes.json();

await fetch(`/api/runs/${run.id}/execute/`, {
  method: "POST",
  headers: {
    "Authorization": "Token YOUR_TOKEN"
  }
});

const traceRes = await fetch(`/api/runs/${run.id}/trace/`, {
  headers: {
    "Authorization": "Token YOUR_TOKEN"
  }
});

const trace = await traceRes.json();
console.log(trace);
```

---

# Python integration example

```python
import requests

BASE = "http://localhost:8000/api"
TOKEN = "YOUR_TOKEN"

headers = {
    "Authorization": f"Token {TOKEN}",
    "Content-Type": "application/json",
}

create_resp = requests.post(
    f"{BASE}/runs/",
    headers=headers,
    json={
        "agent": 1,
        "session_id": "conv-user-42",   # optional, for multi-turn conversations
        "input_json": {
            "goal": "Trace a route through the network",
            "map_context": {
                "bbox": {
                    "west": -6.06,
                    "south": 37.32,
                    "east": -6.05,
                    "north": 37.33,
                },
                "zoom": 18,
            },
        },
    },
)
create_resp.raise_for_status()
run = create_resp.json()

execute_resp = requests.post(
    f"{BASE}/runs/{run['id']}/execute/",
    headers={"Authorization": f"Token {TOKEN}"},
)
execute_resp.raise_for_status()

trace_resp = requests.get(
    f"{BASE}/runs/{run['id']}/trace/",
    headers={"Authorization": f"Token {TOKEN}"},
)
trace_resp.raise_for_status()

print(trace_resp.json())
```

---

# Best practices

* send `map_context.bbox` when the analysis is spatial
* send `zoom` if it is available
* for network traces, also send `trace_context.start_point` and `trace_context.end_point`
* use `session_id` to group related runs into a multi-turn conversation; the planner will receive the history automatically
* do not assume that creating a run implies executing it
* use `trace` for debugging and observability
* use `steps` when you want to inspect the persisted log
* rely on `verification_summary` to assess whether a hypothesis was confirmed or refuted
* rely on `run_memory` and `episode` for retrieval, analytics and strategy ranking
* treat `final_text` as the final synthesis, not as a substitute for the technical detail of the trace

---

# Expected errors

## 400 Bad Request

Invalid payload or insufficient data.

## 401 Unauthorized / 403 Forbidden

Missing or invalid authentication.

## 404 Not Found

The run does not exist or belongs to another user.

## 500 / failed run

Internal error during planning, tool execution or synthesis. In those cases, the run may end up with:

```json
{
  "status": "failed",
  "error": "error message"
}
```

---

# Summary

The GeoAgents API exposes not only agents and runs, but also persistent memory of the agent's behavior. This makes it possible to:

* execute and audit runs
* inspect plans and replans
* verify hypotheses with traceability
* retrieve past runs by semantic criteria
* analyze successful and failed strategies
* hold multi-turn conversations with accumulated context through `session_id`
* build real observability over GIS and non-GIS agents

---

# Security and access

## Agent ownership

- `Agent.owner` is the user who created the agent through the API. Agents without an owner are shared.
- **Use** an agent (view it, launch runs, render its layers): its owner, staff and, if it has no owner, any authenticated user.
- **Modify / delete / inspect**: only the owner or staff. An agent without an owner can only be modified by staff.
- The response includes `owner` and `can_manage`.

## GIS credentials

- `gis_db_connections[].password` is stored encrypted and is **never** returned. `has_password: true|false` is sent instead.
- Users who cannot manage the agent only see `alias`, `schema`, `schemas` and `is_default` for each connection.
- On update, a connection without `password` keeps the stored one **only if** `host`, `port`, `db_name` and `user` do not change. If the target changes, the password must be sent again.

## Choosing schemas and layers of a connection

Each item of `gis_db_connections` may carry, besides the connection data:

- `schemas`: the schemas whose geometry tables become layers. Without it, the single `schema` (default `public`).
- `tables`: an optional list of `"schema.table"`. With it only those tables enter the catalog; empty or absent means every geometry table of the chosen schemas, including the ones created later.

Every catalog entry carries its `schema`. A layer is named after its table; when two chosen tables share a name, the second one is named `<schema>_<table>`.

### POST /api/gis/connections/test/

Tests a connection before saving it and returns what it holds. The viewer uses it to offer the schemas and layers to choose from.

```json
{"connection": {"alias": "main", "host": "db.example.com", "port": 5432, "db_name": "gis",
                "user": "reader", "password": "...", "sslmode": "require"},
 "agent_id": 3}
```

`agent_id` is optional: with it and an empty `password`, the password stored in that agent is used, if you can manage the agent and the connection still points to the same host, port, database and user.

```json
{"ok": true, "server_version": "18.1", "postgis_version": "3.6.1", "database": "gis", "table_count": 2,
 "schemas": [{"name": "network", "tables": [
   {"name": "cables", "geom_col": "geom", "geom_type": "LINESTRING", "geometry_kind": "line",
    "srid": 25830, "estimated_rows": 10422, "is_view": false}]}]}
```

A connection that fails answers `200` with `{"ok": false, "error": "..."}`. Without PostGIS in the database, `postgis_version` is `null` and `schemas` is empty.

## LLM settings

The provider, key and model can be set from the environment (see the README) or saved in the database through these endpoints, which is what the **LLM model** page of the viewer does. Saved settings take precedence and apply to the next LLM call. Any authenticated user can read them; changing them, listing models and running the test require a staff user.

### GET /api/llm/settings/

```json
{"provider": "openai", "model": "", "effective_model": "gpt-4o-mini", "base_url": "", "effort": "",
 "has_api_key": false, "configured": true, "source": "environment", "can_manage": true,
 "providers": [{"id": "openai", "label": "OpenAI", "default_model": "gpt-4o-mini", "default_base_url": "",
                "needs_base_url": false, "supports_effort": false, "key_setting": "OPENAI_API_KEY",
                "has_env_key": true}]}
```

- `source`: `environment` or `database`. `has_api_key`: a key is saved in the database. `configured`: some key is usable (saved or from the environment). The key itself is never returned.

### PUT /api/llm/settings/

Body: `provider`, `api_key`, `base_url`, `model`, `effort`. An empty `api_key` keeps the saved one when the provider and `base_url` do not change; otherwise the key of that provider in the environment is used. An empty `model` means the provider's default. `DELETE` removes the saved settings and goes back to the environment.

### POST /api/llm/models/

Same body. Returns `{"ok": true, "models": ["..."]}` with the models the provider offers for that key, or `{"ok": false, "error": "..."}`.

### POST /api/llm/test/

Same body. Makes one real call with that configuration, through the same path the planner and the synthesizer use (a JSON answer with a schema), without saving anything.

```json
{"ok": true, "provider": "openai", "model": "gpt-4o-mini", "reply": {"ok": true, "model": "..."},
 "latency_ms": 1092, "prompt_tokens": 75, "completion_tokens": 17}
```

On failure: `{"ok": false, "error": "<message of the provider>", "latency_ms": 194}`.

### POST /api/llm/evals/

Same body. Runs the planner evaluation suite (`evals/planner_cases.json`) with that configuration: one LLM call per case, in parallel, nothing is executed or saved. Staff only.

```json
{"ok": true, "provider": "openai", "model": "gpt-4o-mini", "duration_ms": 12918,
 "summary": {"cases": 16, "passed": 16, "failed": 0, "pass_rate": 1.0, "latency_ms_avg": 2572,
             "latency_ms_max": 10968, "prompt_tokens": 116105, "completion_tokens": 2597, "cached_tokens": 84444},
 "results": [{"id": "nearby-portales", "goal": "...", "passed": true, "failures": [],
              "tools": ["spatial.nearby"], "latency_ms": 1744}]}
```

### Model of an agent

`llm_model` on an agent (empty by default) names the model its runs use, with the global provider and key.

## Result on the map (`map_selection`)

The LLM does not write SQL. When a run finishes, the runner stores in `output_json.map_selection` what to highlight, taken from the tool results:

```json
{
  "layers": [
    {"layer": "manholes", "role": "source", "ids": ["7"]},
    {"layer": "entrances", "role": "result", "ids": ["12", "15"]}
  ],
  "features": [],
  "truncated": false
}
```

- `role`: `result` (what answers the question), `source` (the starting point), `neighbor` (the other side of a relationship). A step whose result feeds another step changes from `result` to `source`.
- `features`: supporting geometries computed by the tools (`connection` lines between nearest neighbors, start and end points of a route).
- Maximum of 500 ids per layer and role; if it is cut, `truncated: true`.
- `GET /api/runs/{id}/geojson/` returns the `FeatureCollection`: it looks up each layer in the agent's **current** catalog and reads its geometries by id, with the ids as parameters, in a `READ ONLY` transaction with `statement_timeout`. Each feature carries `fid`, `layer` and `_feature_type` (the role). Total limit: `AGENTS_FINAL_GEOJSON_LIMIT` (500).
- With nothing to highlight, it returns an empty collection. For runs created before this change, the selection is computed from their steps; the same happens for runs that call one tool directly (`tool_call`).
- Agent GIS connections open the session in read-only mode and with `statement_timeout` (`AGENTS_GIS_STATEMENT_TIMEOUT_MS`, `AGENTS_GIS_SESSION_GUARDS`).

---

# Viewer: vector tiles (MVT)

The viewer renders the layers with vector tiles, following the aGIS model: the server decides what is rendered and how, and the frontend only adds to MapLibre what it receives.

## GET /api/gis/mvt/bridge/?agent_id=<id>

Render contract for the agent's catalog (`agent_id=0` or absent: global catalog from settings).

```json
{
  "min_zoom": 13,
  "max_zoom": 18,
  "layers": [
    {
      "name": "parcels",
      "geometry_kind": "polygon",
      "color": "#6366f1",
      "source_layer": "parcels",
      "tile_url_template": "/api/gis/tiles/3/parcels/{z}/{x}/{y}.mvt",
      "style_layers": [
        {"id": "ui-mvt-parcels-fill", "type": "fill", "source-layer": "parcels", "minzoom": 13, "paint": {"...": "..."}},
        {"id": "ui-mvt-parcels-outline", "type": "line", "source-layer": "parcels", "minzoom": 13, "paint": {"...": "..."}}
      ]
    }
  ]
}
```

The layers arrive in render order (polygons, lines, points). Each `style_layers[]` entry is a complete MapLibre layer except for `source`, which the client sets.

## GET /api/gis/tiles/<agent_id>/<layer>/<z>/<x>/<y>.mvt

Tile of a layer (`application/vnd.mapbox-vector-tile`). It requires the same authentication as the rest of the API (the viewer adds `Authorization: Token …` with `transformRequest`).

- `204` if the tile is empty or `z` is lower than `GIS_MVT_MIN_ZOOM`.
- Each feature carries `fid` (id as text) and up to `GIS_MVT_MAX_FIELDS` attributes from `fields`, as text of at most 200 characters.
- Maximum of `GIS_MVT_TILE_MAX_FEATURES` features per tile and layer (0 = no limit).
- The geometry is reprojected to 3857 from the layer's SRID; the spatial filter uses the native SRID to take advantage of its GiST index.

`GET /api/gis/features/` (GeoJSON by bbox) is still available, but the viewer no longer uses it.

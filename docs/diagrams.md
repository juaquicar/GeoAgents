# GeoAgents Framework Diagrams

This document describes the architecture of **GeoAgents** visually.

The diagrams are written in **Mermaid**, which allows automatic rendering on GitHub and in documentation systems.

---

# Full framework architecture

This diagram shows the main components of the framework in its current state.

```mermaid
flowchart TD

A[User / Client] --> B[GeoAgents API]

B --> C[Run]

C --> D[Runner]

D --> E[Planner LLM]
E --> F[Plan Validation]
F --> G[Plan Postprocessing / Normalization]

G --> H[Tool Execution]
H --> I[GIS Tools]
I --> J[Tool Outputs]

J --> K[Verification]
K --> L{Replan needed?}

L -->|Yes| E
L -->|No| M[Synthesizer LLM]

M --> N[Final Response]

D --> O[(Run Database)]
D --> P[(RunStep Database)]
```

---

# Actual pipeline of a run

This diagram shows the current internal pipeline.

```mermaid
sequenceDiagram

participant User
participant API
participant Run
participant Runner
participant Planner
participant Validator
participant Postprocessor
participant Tools
participant Verify
participant Synthesizer

User->>API: POST /api/runs/
API-->>User: Run queued

User->>API: POST /api/runs/{id}/execute/
API->>Runner: execute_run(run)

Runner->>Planner: plan_run(goal, map_context)
Planner-->>Runner: raw_plan

Runner->>Validator: validate_plan(raw_plan)
Validator-->>Runner: validated_plan

Runner->>Postprocessor: normalize_plan(validated_plan)
Postprocessor-->>Runner: normalized_plan

Runner->>Tools: execute tool steps
Tools-->>Runner: structured outputs

Runner->>Verify: evaluate success_criteria
Verify-->>Runner: verified / refuted / inconclusive

alt Replan needed
    Runner->>Planner: replan with execution_context
    Planner-->>Runner: repaired_plan
end

Runner->>Synthesizer: synthesize_run(...)
Synthesizer-->>Runner: final_text

Runner-->>API: updated run
API-->>User: run completed
```

---

# Logical agent cycle

```mermaid
flowchart LR

A[Goal] --> B[Plan]
B --> C[Execute]
C --> D[Verify]
D --> E{Need replan?}
E -->|Yes| B
E -->|No| F[Synthesize]
```

---

# Planner -> Tools interaction

This diagram explains how the planner decides which tools to use depending on the goal.

```mermaid
flowchart TD

A[User Goal] --> B[Planner LLM]
B --> C{Which spatial task?}

C -->|Intersection| D[spatial.intersects]
C -->|Nearby search| E[spatial.nearby]
C -->|Layer exploration| F[spatial.query_layer]
C -->|General context| G[spatial.context_pack]
C -->|Network trace| H[spatial.network_trace]

D --> I[Runner]
E --> I
F --> I
G --> I
H --> I
```

---

# Internal architecture of the Agent

This diagram shows the components of an agent.

```mermaid
flowchart TD

Agent[Agent]

Agent --> Prompt[System Prompt]
Agent --> Profile[Agent Profile]
Agent --> Tools[Tool Allowlist]

Profile --> Compact
Profile --> Rich
Profile --> Investigate
```

Profiles change the depth of the plan and how aggressive the analysis is.

---

# Postprocessor logic

The postprocessor remains one of the key pieces of the framework.

```mermaid
flowchart TD

RawPlan[Planner Output]
RawPlan --> Validate[Plan Validation]
Validate --> InjectContext[Inject Map Context]
InjectContext --> InferLayers[Infer GIS Layers]
InferLayers --> NormalizeArgs[Normalize Tool Args]
NormalizeArgs --> DropInvalid[Drop Repeated or Impossible Steps]
DropInvalid --> Usable{Any step that can run?}
Usable -->|yes| RemoveRedundancy[Remove Redundant Steps]
Usable -->|no| Fallback[Default Step from Goal Keywords]
Fallback --> RemoveRedundancy
RemoveRedundancy --> FinalPlan[Normalized Plan]
```

---

# GIS Layer Inference

The system can infer layers automatically.

```mermaid
flowchart TD

Goal[User Goal]

Goal --> DetectKeywords

DetectKeywords -->|points| PointLayer
DetectKeywords -->|zones| PolygonLayer
DetectKeywords -->|lines| LineLayer

PointLayer --> LayerCatalog
PolygonLayer --> LayerCatalog
LineLayer --> LayerCatalog

LayerCatalog --> SelectedLayer
```

This means the agent does not need to know the exact layer names.

---

# References between steps

GeoAgents supports references between earlier outputs and later args.

```mermaid
flowchart TD

S1[Step s1: spatial.query_layer]
S1 --> O1[data.features.0.centroid]

O1 --> R[$step:s1.data.features.0.centroid]

R --> S2[Step s2: spatial.nearby]
```

This enables a real, traceable multi-tool pipeline.

---

# Per-step verification

```mermaid
flowchart TD

A[Tool step] --> B[Tool output]
B --> C[success_criteria]
C --> D{Evaluation}

D -->|Pass| E[verified]
D -->|Fail| F[refuted]
D -->|Cannot decide| G[inconclusive]
D -->|No criteria| H[not_evaluated]
```

---

# Basic replan

```mermaid
flowchart TD

A[Step executed] --> B{Failed or refuted?}
B -->|No| C[Continue]
B -->|Yes| D{can_replan and budget available?}
D -->|No| E[Abort or continue by policy]
D -->|Yes| F[Build execution_context]
F --> G[Ask planner for new plan]
G --> H[Resume execution]
```

---

# Tool execution trace

```mermaid
flowchart TD

Plan[Normalized Plan]
Plan --> Step1[Tool Step]
Step1 --> Args[Resolve args and references]
Args --> Exec[Invoke tool]
Exec --> Out[Tool output]
Out --> Verify[Verification]
Verify --> Persist[Persist RunStep / output_json]
Persist --> Next[Next step or replan]
```

---

# Trace API view

```mermaid
flowchart TD

Run[(Run)]
RunSteps[(RunStep)]
TraceSerializer[RunTraceSerializer]

Run --> TraceSerializer
RunSteps --> TraceSerializer

TraceSerializer --> TraceOutput[trace payload]

TraceOutput --> Plan[plan]
TraceOutput --> History[plan_history]
TraceOutput --> Outputs[executed_outputs]
TraceOutput --> Verification[verification_summary]
TraceOutput --> Stats[stats]
```

---

# Synthesizer Architecture

The synthesizer turns the results into text.

```mermaid
flowchart TD

ToolResults --> Facts
Facts --> StructuredFacts
StructuredFacts --> VerificationSummary
VerificationSummary --> Context
Context --> LLM
LLM --> Response
Response --> FinalText
```

The synthesizer uses:

* structured facts
* tool results
* verification summary
* the original goal

---

# Component map

This diagram shows the architecture of the framework as a modular system.

```mermaid
flowchart LR

subgraph Client
A[Web App]
B[GIS Viewer]
C[API Client]
end

subgraph GeoAgents
D[API Layer]
E[Runner]
F[Planner]
G[Validation]
H[Postprocessor]
I[Verification]
J[Synthesizer]
K[Trace API]
end

subgraph GIS
L[Layer Catalog]
M[GIS Tools]
N[PostGIS]
end

A --> D
B --> D
C --> D

D --> E
E --> F
E --> G
E --> H
E --> I
E --> J
E --> K

H --> L
E --> M
M --> N
```

---

# Conceptual positioning

Conceptually, GeoAgents sits in the following category.

```mermaid
flowchart LR

LangChain --> Agents
LlamaIndex --> RetrievalAgents
Haystack --> NLPipelines

GeoAgents --> SpatialAgents

SpatialAgents --> GISAnalysis
SpatialAgents --> SpatialTools
SpatialAgents --> GeospatialReasoning
SpatialAgents --> VerifiableSpatialWorkflows
```

GeoAgents introduces structured geospatial reasoning with verification and traceability.

---

# Conceptual summary

```mermaid
flowchart TD

Goal[User Goal]
Goal --> Reasoning[Planner Reasoning]
Reasoning --> Plan[Plan]
Plan --> Execution[Execution]
Execution --> Verification[Verification]
Verification --> Replan{Optional Replan}
Replan -->|Yes| Plan
Replan -->|No| Explanation[Explanation]
Explanation --> FinalAnswer[Final Answer]
```

---

# Conclusion

GeoAgents combines:

* AI agents
* GIS tools
* spatial inference
* hypothesis verification
* explanatory synthesis
* operational traceability

to create an **autonomous, traceable and extensible geospatial analysis engine**.

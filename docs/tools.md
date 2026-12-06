# GeoAgents Tools

Tools are the **actions the agent can execute**.

Each tool:

* receives parameters
* runs GIS logic
* returns structured results
* can feed verifications
* provides evidence for the final synthesis

In GeoAgents, tools are not invoked freely through text. They are invoked through:

* planner
* plan validation
* runner
* tool executor

---

# Conceptual contract of a tool

A tool should ideally meet these properties:

* clear, serializable input
* structured output
* reasonably deterministic behavior
* stable semantics
* understandable errors
* good integration with verification and synthesis

---

# Current tools

## spatial.intersects

Detects spatial intersections between layers.

### Usage

```text id="5sq9gf"
point vs polygon
line vs polygon
polygon vs polygon
```

### Input

```json id="6xx6mo"
{
  "source_layer": "demo_points",
  "target_layer": "demo_polygons",
  "bbox": {
    "west": -6.06,
    "south": 37.32,
    "east": -6.05,
    "north": 37.33
  },
  "limit": 20
}
```

### Conceptual output

```json id="d7fbas"
{
  "source_layer": "demo_points",
  "target_layer": "demo_polygons",
  "count_total": 1,
  "items": [
    {
      "source_name": "A",
      "target_name": "Zona 1",
      "intersection_geom_type": "POINT"
    }
  ]
}
```

### When to use it

* detecting crossings or overlaps between layers
* validating explicit spatial relationships
* checking whether intersections exist in an area

### Semantic note

`spatial.intersects` proves intersection, not necessarily containment.

---

## spatial.nearby

Finds elements near a point.

### Input

```json id="lglvrt"
{
  "layer": "demo_points",
  "point": {
    "lon": -6.05,
    "lat": 37.33
  },
  "radius_m": 250
}
```

### Conceptual output

```json id="d3jbdn"
{
  "layer": "demo_points",
  "point": {
    "lon": -6.05,
    "lat": 37.33
  },
  "count_total": 2,
  "features": [
    {
      "id": 1,
      "name": "P1",
      "distance_m": 34.5,
      "geometry_type": "Point"
    }
  ]
}
```

### When to use it

* proximity
* analysis of the immediate surroundings
* detecting assets near a position

---

## spatial.query_layer

Direct query of a layer.

### Input

```json id="6wwvwr"
{
  "layer": "demo_points",
  "bbox": {
    "west": -6.06,
    "south": 37.32,
    "east": -6.05,
    "north": 37.33
  },
  "limit": 50
}
```

### Conceptual output

```json id="v9r56h"
{
  "layer": "demo_points",
  "count_total": 3,
  "features": [
    {
      "id": 1,
      "name": "P1",
      "geometry_type": "Point",
      "centroid": {
        "lon": -6.055,
        "lat": 37.325
      }
    }
  ]
}
```

### When to use it

* basic exploration of a layer
* fetching features to feed other steps
* queries with a bbox
* multi-step workflows with references

---

## spatial.context_pack

Generates an aggregated spatial summary of the area.

It typically includes:

* layers present
* number of elements
* geometry types
* highlights
* executive summary

### When to use it

* general spatial context
* explanatory answers
* first step when the goal is very broad

### Note

It is useful for context, but it does not replace a specific topological tool.

---

## spatial.summary

Aggregated summary of layers within a bbox.

### Typical usage

* quick inspection of the spatial content of an area
* basic metrics per layer
* counts and geometry types

---

## spatial.network_trace

Traces a route or path over a network.

### Typical input

```json id="n4hl0g"
{
  "layer": "demo_lines",
  "start_point": {
    "lon": -6.055,
    "lat": 37.325
  },
  "end_point": {
    "lon": -6.056,
    "lat": 37.326
  }
}
```

### Conceptual output

```json id="l9tq13"
{
  "path_found": true,
  "segments": [
    {
      "name": "seg-1"
    }
  ],
  "node_count": 5,
  "total_length_m": 120.5
}
```

### When to use it

* tracing routes over a network
* validating connectivity
* technical analysis of paths

### Example of a useful verification

```json id="kyx3q4"
{
  "path": "data.path_found",
  "equals": true
}
```

---


## spatial.route_cost

Optimizes network routes with a configurable cost metric.

### Capabilities

* cost by length (`length_weight`)
* cost by segment type (`segment_type_costs` + `segment_type_field`)
* penalties per segment or per type (`segment_penalties`, `segment_type_penalties`)
* constraints (`forbidden_segment_ids`, `forbidden_segment_types`, `max_segment_length_m`)
* optimal route according to a metric (`metric = "length" | "cost"`)

### When to use it

* FTTH with route hierarchies
* utility networks with operational rules
* deployments with preferred/avoided segments
* technical routes with explicit constraints

---

## spatial.network_service_area

Computes the actual service reach over the network topology from an origin.

### Capabilities

* area reachable from an origin (`origin_point`)
* limits by cost or distance (`max_cost`, `max_distance_m`)
* coverage over the actual connected network (not a Euclidean buffer)
* service analysis over the network topology

### When to use it

* FTTH coverage
* utility networks
* deployment planning
* effective coverage analysis

---

## spatial.aggregate

Groups the elements of a layer by one or more fields and computes statistics per group.

### Capabilities

* count per group (`COUNT(*)`)
* optional statistics (`SUM`, `AVG`, `MIN`, `MAX`) on numeric fields
* attribute filters and spatial filter by `bbox`
* up to 4 fields in `group_by`
* ordering by count or by an aggregate

### When to use it

* "how many elements are there per type/category?"
* "which type predominates in this area?"
* "sum of field X per group"
* statistical distributions of a layer

### Input

```json
{
  "layer": "demo_lines",
  "group_by": ["category_n", "type_name"],
  "aggs": [
    {"field": "length_m", "func": "sum", "alias": "longitud_total"}
  ],
  "bbox": {"west": -6.06, "south": 37.32, "east": -6.05, "north": 37.33},
  "order_by": "count_desc",
  "limit": 50
}
```

### Output

```json
{
  "layer": "demo_lines",
  "group_by": ["category_n", "type_name"],
  "total_groups": 5,
  "groups": [
    {"category_n": "Fiber", "type_name": "buried", "count": 42, "longitud_total": 3820.5}
  ]
}
```

---

## spatial.buffer

Finds elements of a layer (`target_layer`) within a radius (`buffer_m`) around a source geometry.

Unlike `spatial.nearby` (point only), the source can be any layer geometry (line, polygon…).

### Capabilities

* search within an exact metric radius (`ST_DWithin` with geography)
* point source (`source_point`) or layer element (`source_layer + source_id`)
* results ordered by ascending `distance_m`
* optional attribute filters and `bbox`

### When to use it

* "elements within X meters of this segment/parcel/structure"
* the source is a non-point geometry (line, polygon)
* "spatial influence of a specific element"

### Input

```json
{
  "target_layer": "demo_points",
  "buffer_m": 100,
  "source_layer": "demo_lines",
  "source_id": 5,
  "bbox": {"west": -6.06, "south": 37.32, "east": -6.05, "north": 37.33}
}
```

It also accepts a point source:

```json
{
  "target_layer": "demo_points",
  "buffer_m": 50,
  "source_point": {"lon": -6.055, "lat": 37.325}
}
```

### Output

```json
{
  "target_layer": "demo_points",
  "source": {"type": "layer_element", "layer": "demo_lines", "id": 5},
  "buffer_m": 100,
  "count_total": 3,
  "items": [
    {"id": 1, "name": "A", "distance_m": 12.3, "lon": -6.054, "lat": 37.324}
  ]
}
```

---


# Tools and verification

Since Phase 1.5, a tool can be executed as part of a step with:

* `hypothesis`
* `verification_target`
* `success_criteria`

Example:

```json id="jep2h1"
{
  "id": "s1",
  "type": "tool",
  "name": "spatial.network_trace",
  "hypothesis": "A valid route exists between both points",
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

# Tools and references between steps

Tools can consume outputs from previous steps through references.

Example:

```json
{
  "id": "s2",
  "type": "tool",
  "name": "spatial.nearby",
  "depends_on": ["s1"],
  "args": {
    "layer": "demo_points",
    "point": {
      "lon": "$step:s1.data.items.0.lon",
      "lat": "$step:s1.data.items.0.lat"
    },
    "radius_m": 100
  }
}
```

Note: `spatial.query_layer` returns its results in `data.items` (not `data.features`).
Each item includes `lon` and `lat` as top-level fields (the element's centroid).
Always use `$step:s1.data.items.0.lon` / `.lat`, never `$step:s1.data.items.0.centroid`.

This makes real multi-tool reasoning possible.

---

# Best practices for tool design

* return stable JSON structures
* avoid ambiguous output
* include fields useful for synthesis and verification
* do not mix presentation with data
* expose layer names and counters where it makes sense
* keep behavior deterministic whenever possible
* use short, useful error messages

---

# Adding a new tool

Recommended steps:

1. create the implementation file
2. implement the main function
3. register the tool in the registry
4. expose it in introspection if applicable
5. add unit tests
6. add heuristics or planner/postprocessor support
7. add facts or synthesizer support if needed
8. document it in this document and in the usage examples

Usual implementation path:

```text id="8e6yqj"
agents_gis/
```

Depending on the type of tool, it can live in files such as:

```text id="rx6nrf"
tools_query.py
tools_nearby.py
tools_intersects.py
tools_context.py
tools_network_trace.py
```

---

# Tools roadmap

Planned natural evolutions:

* `spatial.cluster` — spatial clustering (DBSCAN, k-means)
* `spatial.visibility` — visibility / viewshed analysis
* `spatial.dissolve` — merging geometries by field

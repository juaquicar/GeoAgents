"""
Ejemplos de planes para el planner.

Enseñan el ESTILO de un plan: qué tool responde a cada tipo de pregunta, cómo
se encadenan pasos y qué campos se escriben. Un paso lleva solo lo que se sale
de lo habitual: `success_criteria` lo pone el sistema con el criterio de la
tool, `depends_on` sale de las referencias `$step:` y el resto de campos
tienen valor por defecto.

Los nombres de capa ("demo_points", "demo_lines", "demo_polygons") y de campo
son de relleno: el planner usa los de las capas reales del agente.
"""

BBOX = {"west": -6.06, "south": 37.32, "east": -6.05, "north": 37.33}
MAP_CONTEXT = {"bbox": BBOX, "zoom": 18}


def _example(name, description, goal, *steps):
    return {
        "name": name,
        "description": description,
        "input": {"goal": goal, "map_context": MAP_CONTEXT},
        "output": {"steps": [*steps, {"type": "final"}]},
    }


def _step(step_id, tool, args, **extra):
    return {"id": step_id, "type": "tool", "name": tool, "args": args, **extra}


CANONICAL_PLANNER_EXAMPLES = [
    _example(
        "canonical_true_generic_overview",
        "Truly generic overview, no layer or operation named: the only case for context_pack",
        "What is in this area?",
        _step("s1", "spatial.context_pack", {"bbox": BBOX, "zoom": 18, "profile": "compact"}),
    ),
    _example(
        "canonical_spatial_inventory",
        "Counts per layer: summary, not context_pack",
        "How many elements are there in this area? Show the split by layer",
        _step("s1", "spatial.summary", {"bbox": BBOX}),
    ),
    _example(
        "canonical_simple_layer_query",
        "Listing one kind of element: query_layer with the filter that selects it",
        "List the distribution lines in this area",
        _step("s1", "spatial.query_layer", {
            "layer": "demo_lines", "bbox": BBOX, "filters": {"category": "distribution"}, "limit": 50,
        }),
    ),
    _example(
        "canonical_nearby_point",
        "Elements around a point: nearby",
        "Which points are within 250 m of the centre of this area?",
        _step("s1", "spatial.nearby", {
            "layer": "demo_points", "point": {"lon": -6.055, "lat": 37.325}, "radius_m": 250, "limit": 50,
        }),
    ),
    _example(
        "canonical_multi_tool_with_references",
        "Two steps: look a feature up by name, then search around it with $step references",
        "Which points are within 100 m of the cabinet CAB-12?",
        _step("s1", "spatial.query_layer", {
            "layer": "demo_points", "filters": {"name": "CAB-12"}, "limit": 1,
        }),
        _step("s2", "spatial.nearby", {
            "layer": "demo_points",
            "point": {"lon": "$step:s1.data.items.0.lon", "lat": "$step:s1.data.items.0.lat"},
            "radius_m": 100, "limit": 50,
        }),
    ),
    _example(
        "canonical_buffer_from_element",
        "Elements around a feature known by id: buffer with source_layer + source_id",
        "Which points are within 100 m of feature 5 of the lines layer?",
        _step("s1", "spatial.buffer", {
            "target_layer": "demo_points", "buffer_m": 100, "source_layer": "demo_lines", "source_id": 5,
        }),
    ),
    _example(
        "canonical_intersects_with_filters",
        "Elements of one kind inside a named polygon: intersects with a filter on each side",
        "Which manholes are inside the zone Old Town?",
        _step("s1", "spatial.intersects", {
            "source_layer": "demo_points", "target_layer": "demo_polygons",
            "source_filters": {"category": "manhole"}, "target_filters": {"name": "Old Town"},
            "bbox": BBOX, "limit": 100,
        }),
    ),
    _example(
        "canonical_count_within",
        "How many of one kind per polygon: count_within with a filter on what is counted",
        "How many cabinets are there in each zone?",
        _step("s1", "spatial.count_within", {
            "source_layer": "demo_polygons", "target_layer": "demo_points",
            "target_filters": {"category": "cabinet"}, "bbox": BBOX,
        }),
    ),
    _example(
        "canonical_aggregate_count_by_field",
        "Counts by category: aggregate, not query_layer",
        "How many lines are there of each category? Which one predominates?",
        _step("s1", "spatial.aggregate", {
            "layer": "demo_lines", "group_by": ["category"], "bbox": BBOX, "order_by": "count_desc",
        }),
    ),
    _example(
        "canonical_aggregate_sum_field",
        "Sum or average of a numeric field by group: aggregate with aggs",
        "What is the total length per type of line in this area?",
        _step("s1", "spatial.aggregate", {
            "layer": "demo_lines", "group_by": ["category"],
            "aggs": [{"field": "length_m", "func": "sum", "alias": "total_length"}],
            "bbox": BBOX, "order_by": "count_desc",
        }),
    ),
    _example(
        "canonical_network_inventory_no_route",
        "A network question without origin and destination: summary plus an optional listing, no trace",
        "Give me an inventory of the network elements here",
        _step("s1", "spatial.summary", {"bbox": BBOX}),
        _step("s2", "spatial.query_layer", {"layer": "demo_lines", "bbox": BBOX, "limit": 50}, required=False),
    ),
    _example(
        "canonical_refuted_hypothesis_with_replan",
        "A step that tests a claim and asks for a new plan when it does not hold",
        "Check whether there is a network route between these two points; if not, look at the network around",
        _step(
            "s1", "spatial.network_trace",
            {"layer": "demo_lines", "start_point": {"lon": -6.055, "lat": 37.325},
             "end_point": {"lon": -6.056, "lat": 37.326}},
            hypothesis="A network route joins the two points",
            success_criteria={"path": "data.path_found", "equals": True},
            can_replan=True,
        ),
    ),
]

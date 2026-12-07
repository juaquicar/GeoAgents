"""
Datos de demostración más ricos: una red de fibra ficticia sobre una retícula
de calles, con sus cajas, clientes y zonas.

    python scripts/bootstrap_geoagents_db.py   # crea tablas y el agente demo
    python scripts/seed_demo_network.py        # sustituye los datos demo

Reemplaza el contenido de demo_points, demo_lines y demo_polygons. Los datos
son sintéticos y deterministas (misma semilla, mismo resultado).
"""
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "geoagents.settings")

import django  # noqa: E402

django.setup()

from django.db import connection, transaction  # noqa: E402

WEST, SOUTH = -6.0600, 37.3200
COLS, ROWS = 8, 9
DX, DY = 0.0010, 0.0011  # ~88 m x ~122 m por manzana
SPINE_COL = 3  # calle troncal norte-sur

ZONES = [
    # nombre, categoría, columnas [c0, c1] y filas [r0, r1] de nodos que abarca
    ("Old Town", "residential", (0, 2), (0, 2)),
    ("Riverside", "residential", (3, 7), (0, 2)),
    ("Market Quarter", "commercial", (0, 2), (3, 5)),
    ("Central Park", "park", (3, 4), (3, 5)),
    ("Tech Campus", "commercial", (5, 7), (3, 5)),
    ("North Works", "industrial", (0, 3), (6, 8)),
    ("Hillside", "residential", (4, 7), (6, 8)),
]

# Instrucciones del agente demo: el vocabulario de esta red, para que el
# planner sepa en qué capa y con qué filtro buscar cada cosa.
AGENT_INSTRUCTIONS = """
You are a demo GIS agent for a fictional fibre (FTTH) network. Analyse spatial
context, query layers and trace network routes using only the allowed tools.

Domain:
- demo_points holds the network equipment; `category` tells the kind:
  "olt" (the head-end, OLT-CENTRAL), "cto" (distribution boxes, named CTO-07),
  "ont" (customer terminals: a client, customer or subscriber is an ONT, named
  ONT-07-2 = second client of CTO-07) and "manhole" (named MH-34).
- demo_lines holds the cable routes along the streets (named "Street E3-2");
  `category` is "trunk" or "distribution". It is the network for route tools.
- demo_polygons holds the zones (Old Town, Riverside...); `category` is the
  land use: residential, commercial, industrial or park.
When a question is about one kind of equipment, filter demo_points by category.
""".strip()


def node(col, row):
    return round(WEST + col * DX, 6), round(SOUTH + row * DY, 6)


def build():
    rng = random.Random(42)
    lines, points = [], []

    for row in range(ROWS):
        for col in range(COLS):
            x, y = node(col, row)
            # Calles este-oeste: todas. Norte-sur: la troncal y dos de cada tres.
            if col + 1 < COLS:
                x2, y2 = node(col + 1, row)
                lines.append((f"Street E{row + 1}-{col + 1}", "distribution", x, y, x2, y2))
            if row + 1 < ROWS and (col == SPINE_COL or (col + row) % 3 != 0):
                x2, y2 = node(col, row + 1)
                category = "trunk" if col == SPINE_COL else "distribution"
                lines.append((f"Street N{col + 1}-{row + 1}", category, x, y, x2, y2))

    points.append(("OLT-CENTRAL", "olt", *node(SPINE_COL, 0)))
    cto = 0
    for row in range(ROWS):
        for col in range(COLS):
            x, y = node(col, row)
            if (col, row) == (SPINE_COL, 0):
                continue
            if (col + row) % 2 == 0:
                cto += 1
                points.append((f"CTO-{cto:02d}", "cto", x, y))
                # Clientes conectados a la caja, a pocos metros.
                for n in range(rng.randint(1, 4)):
                    points.append((
                        f"ONT-{cto:02d}-{n + 1}", "ont",
                        round(x + rng.uniform(-0.00035, 0.00035), 6),
                        round(y + rng.uniform(-0.00040, 0.00040), 6),
                    ))
            else:
                points.append((f"MH-{col + 1}{row + 1}", "manhole", x, y))

    polygons = []
    for name, category, (c0, c1), (r0, r1) in ZONES:
        # Media manzana de margen: los nodos quedan dentro de su zona, no en el borde.
        (x0, y0), (x1, y1) = node(c0 - 0.5, r0 - 0.5), node(c1 + 0.5, r1 + 0.5)
        polygons.append((name, category, x0, y0, x1, y1))
    return points, lines, polygons


def main():
    points, lines, polygons = build()
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            "TRUNCATE TABLE demo_points, demo_lines, demo_polygons RESTART IDENTITY"
        )
        cur.executemany(
            "INSERT INTO demo_points (name, category, the_geom) "
            "VALUES (%s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326))",
            points,
        )
        cur.executemany(
            "INSERT INTO demo_lines (name, category, the_geom) VALUES (%s, %s, "
            "ST_SetSRID(ST_MakeLine(ST_MakePoint(%s, %s), ST_MakePoint(%s, %s)), 4326))",
            lines,
        )
        cur.executemany(
            "INSERT INTO demo_polygons (name, category, the_geom) "
            "VALUES (%s, %s, ST_MakeEnvelope(%s, %s, %s, %s, 4326))",
            polygons,
        )
    print(f"Demo network: {len(points)} points, {len(lines)} lines, {len(polygons)} zones.")

    # El catálogo del agente demo lleva los valores de `category`: se refresca,
    # junto con las instrucciones que describen esta red.
    from agents_core.models import Agent
    from scripts.bootstrap_geoagents_db import AGENT_NAME, demo_layers_catalog

    updated = Agent.objects.filter(name=AGENT_NAME).update(
        gis_layers_catalog=demo_layers_catalog(),
        system_prompt=AGENT_INSTRUCTIONS,
    )
    if updated:
        print(f"Layer catalog and instructions of '{AGENT_NAME}' refreshed.")


if __name__ == "__main__":
    main()

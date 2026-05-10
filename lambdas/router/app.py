"""
DroneWaste — Lambda dronewaste-router

Resuelve un Capacitated VRP dinámico (D-VRP) sobre los contenedores
que el último estado en DynamoDB reporta como "candidatos a recolectar"
(estado >= 3, es decir Alto o Desbordado).

Estrategia (sección 3.2 del paper, objetivo 3):
- PATH_CHEAPEST_ARC como heurística inicial
- GUIDED_LOCAL_SEARCH como metaheurística (equivalente práctico a ALNS
  sin escribir un solver custom; el paper menciona ALNS como referencia)
- Time limit de 30s

Variables de entorno requeridas:
- STATE_TABLE
- ROUTES_TABLE

Se invoca:
  - Asincrónicamente desde la Lambda de ingesta cuando hay desbordamiento
  - Manualmente desde el dashboard ("Recalcular rutas")
  - Programada vía EventBridge cada 30 min (opcional)
"""
import json
import logging
import math
import os
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr
from ortools.constraint_solver import pywrapcp, routing_enums_pb2

logger = logging.getLogger()
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

_dynamodb = boto3.resource("dynamodb")
STATE_TABLE = os.environ["STATE_TABLE"]
ROUTES_TABLE = os.environ["ROUTES_TABLE"]
_state = _dynamodb.Table(STATE_TABLE)
_routes = _dynamodb.Table(ROUTES_TABLE)

# Configuración del problema
DEPOT_LAT = float(os.environ.get("DEPOT_LAT", "4.6720"))
DEPOT_LON = float(os.environ.get("DEPOT_LON", "-74.0660"))
NUM_VEHICLES = int(os.environ.get("NUM_VEHICLES", "12"))
VEHICLE_CAPACITY_L = int(os.environ.get("VEHICLE_CAPACITY_L", "12000"))  # 12 m³
PRIORITY_STATES = {3, 4}  # Alto y Desbordado
SOLVER_TIME_LIMIT_S = int(os.environ.get("SOLVER_TIME_LIMIT_S", "30"))


def haversine_m(lat1, lon1, lat2, lon2):
    """Distancia haversine en metros."""
    R = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def fetch_candidates() -> list[dict]:
    """Lee de DynamoDB todos los contenedores con estado >= 3."""
    items = []
    last_key = None
    while True:
        kwargs = {
            "FilterExpression": Attr("state").gte(3),
        }
        if last_key:
            kwargs["ExclusiveStartKey"] = last_key
        resp = _state.scan(**kwargs)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break

    parsed = []
    for it in items:
        try:
            parsed.append({
                "container_id": it["container_id"],
                "lat": float(it["lat"]),
                "lon": float(it["lon"]),
                "state": int(it["state"]),
                "demand_l": _state_to_demand(int(it["state"])),
            })
        except (KeyError, TypeError, ValueError) as e:
            logger.warning("Item inválido en estado: %s — err=%s", it.get("container_id"), e)
    return parsed


def _state_to_demand(state: int) -> int:
    """Aproxima demanda en litros desde el estado discreto."""
    return {0: 0, 1: 80, 2: 160, 3: 240, 4: 360}.get(state, 240)


def build_distance_matrix(nodes: list[tuple[float, float]]) -> list[list[int]]:
    """Matriz de distancias en metros (entero, requerido por OR-Tools)."""
    n = len(nodes)
    matrix = [[0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            d = int(haversine_m(*nodes[i], *nodes[j]))
            matrix[i][j] = d
            matrix[j][i] = d
    return matrix


def solve_vrp(candidates: list[dict]) -> dict:
    """Resuelve el CVRP. Nodo 0 es el depot."""
    if not candidates:
        return {"routes": [], "total_distance_m": 0, "total_load_l": 0,
                "containers_visited": 0, "vehicles_used": 0}

    # Nodo 0 = depot, 1..N = contenedores
    nodes = [(DEPOT_LAT, DEPOT_LON)] + [(c["lat"], c["lon"]) for c in candidates]
    demands = [0] + [c["demand_l"] for c in candidates]

    matrix = build_distance_matrix(nodes)
    manager = pywrapcp.RoutingIndexManager(len(nodes), NUM_VEHICLES, 0)
    routing = pywrapcp.RoutingModel(manager)

    def dist_cb(from_idx, to_idx):
        i = manager.IndexToNode(from_idx)
        j = manager.IndexToNode(to_idx)
        return matrix[i][j]

    transit_cb_idx = routing.RegisterTransitCallback(dist_cb)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_cb_idx)

    def demand_cb(from_idx):
        i = manager.IndexToNode(from_idx)
        return demands[i]

    demand_cb_idx = routing.RegisterUnaryTransitCallback(demand_cb)
    routing.AddDimensionWithVehicleCapacity(
        demand_cb_idx,
        0,
        [VEHICLE_CAPACITY_L] * NUM_VEHICLES,
        True,
        "Capacity",
    )

    # Penalización por dejar fuera contenedores en estado 4 (alto costo)
    # y costo menor para estado 3 (puede esperar)
    for i, c in enumerate(candidates, start=1):
        node_idx = manager.NodeToIndex(i)
        penalty = 1_000_000 if c["state"] == 4 else 300_000
        routing.AddDisjunction([node_idx], penalty)

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.seconds = SOLVER_TIME_LIMIT_S
    params.log_search = False

    t0 = time.time()
    solution = routing.SolveWithParameters(params)
    solve_secs = time.time() - t0

    if not solution:
        logger.error("Solver no encontró solución")
        return {"routes": [], "total_distance_m": 0, "total_load_l": 0,
                "containers_visited": 0, "vehicles_used": 0,
                "solve_seconds": solve_secs}

    routes = []
    total_dist = 0
    total_load = 0
    used = 0

    for v in range(NUM_VEHICLES):
        index = routing.Start(v)
        route_nodes = []
        route_dist = 0
        route_load = 0
        while not routing.IsEnd(index):
            node = manager.IndexToNode(index)
            if node == 0:
                route_nodes.append({"container_id": "DEPOT", "lat": DEPOT_LAT, "lon": DEPOT_LON})
            else:
                c = candidates[node - 1]
                route_nodes.append({
                    "container_id": c["container_id"],
                    "lat": c["lat"],
                    "lon": c["lon"],
                    "state": c["state"],
                    "demand_l": c["demand_l"],
                })
                route_load += c["demand_l"]
            prev = index
            index = solution.Value(routing.NextVar(index))
            route_dist += routing.GetArcCostForVehicle(prev, index, v)

        # Cierre en depot
        route_nodes.append({"container_id": "DEPOT", "lat": DEPOT_LAT, "lon": DEPOT_LON})

        if len(route_nodes) > 2:  # Al menos un cliente (no solo depot->depot)
            used += 1
            total_dist += route_dist
            total_load += route_load
            routes.append({
                "vehicle_id": v,
                "stops": route_nodes,
                "distance_m": route_dist,
                "load_l": route_load,
            })

    return {
        "routes": routes,
        "total_distance_m": total_dist,
        "total_load_l": total_load,
        "containers_visited": sum(len(r["stops"]) - 2 for r in routes),
        "vehicles_used": used,
        "solve_seconds": round(solve_secs, 2),
    }


def persist_routes(plan: dict, trigger: str):
    """Guarda el plan en DynamoDB para que el dashboard lo lea."""
    route_id = f"plan-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
    created_at = datetime.now(timezone.utc).isoformat()

    item = {
        "route_id": route_id,
        "created_at": created_at,
        "trigger": trigger,
        "vehicles_used": plan["vehicles_used"],
        "containers_visited": plan["containers_visited"],
        "total_distance_m": plan["total_distance_m"],
        "total_load_l": plan["total_load_l"],
        "solve_seconds": Decimal(str(plan.get("solve_seconds", 0))),
        "routes": json.loads(json.dumps(plan["routes"]), parse_float=Decimal),
    }
    _routes.put_item(Item=item)
    logger.info("Plan persistido: %s", route_id)
    return route_id


def mark_collected(plan: dict) -> int:
    """
    Simula que los camiones del plan recogen los contenedores: pone state=0
    a cada contenedor visitado en DynamoDB. Cierra el ciclo end-to-end:
    dron detecta → router optimiza → camiones recolectan → reset.

    DynamoDB no tiene UPDATE batch, así que iteramos. Para 50-100 contenedores
    por plan es ~5s. Aceptable porque corre asíncrono.
    """
    visited = [
        s["container_id"]
        for r in plan.get("routes", [])
        for s in r["stops"]
        if s["container_id"] != "DEPOT"
    ]
    if not visited:
        return 0
    for cid in visited:
        try:
            _state.update_item(
                Key={"container_id": cid},
                UpdateExpression="SET #s = :z, state_label = :v",
                ExpressionAttributeNames={"#s": "state"},
                ExpressionAttributeValues={":z": 0, ":v": "VACIO"},
            )
        except ClientError as e:
            logger.warning("No se pudo resetear %s: %s", cid, e)
    return len(visited)


def handler(event, context):
    trigger = event.get("trigger", "manual") if isinstance(event, dict) else "manual"
    logger.info("Router invoked: trigger=%s", trigger)

    candidates = fetch_candidates()
    logger.info("Candidatos a recolectar: %d", len(candidates))

    if not candidates:
        return {"status": "no_candidates", "candidates": 0}

    plan = solve_vrp(candidates)
    route_id = persist_routes(plan, trigger)
    collected = mark_collected(plan)

    logger.info(
        "Plan: vehicles=%d containers=%d distance_km=%.1f load_l=%d solve_s=%.2f collected=%d",
        plan["vehicles_used"], plan["containers_visited"],
        plan["total_distance_m"] / 1000.0, plan["total_load_l"],
        plan.get("solve_seconds", 0), collected,
    )

    return {
        "status": "ok",
        "route_id": route_id,
        "vehicles_used": plan["vehicles_used"],
        "containers_visited": plan["containers_visited"],
        "total_distance_km": round(plan["total_distance_m"] / 1000.0, 2),
        "containers_collected": collected,
    }

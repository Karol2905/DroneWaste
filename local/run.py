"""
Orchestrator local de DroneWaste.

Reemplaza las dos Lambdas (`dronewaste-ingest` y `dronewaste-router`)
por dos hilos Python que comparten una instancia SQLite:

  Hilo A — ingest worker:
    Subscribe MQTT a 'dronewaste/+/observations'
    -> valida payload
    -> upsert en container_state
    -> insert en events
    -> si state==4: encola trigger para el router

  Hilo B — router worker:
    Bloquea en una Queue esperando triggers
    -> resuelve CVRP con OR-Tools
    -> persiste el plan en routes

Uso:
    python local/run.py
"""
import json
import logging
import math
import os
import queue
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt
from ortools.constraint_solver import pywrapcp, routing_enums_pb2

# Permitir importar local.db sin instalar el paquete
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from local.db import get_default as get_default_db  # noqa: E402

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("dw.local")

# ===== Configuración =====
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
TOPIC = "dronewaste/+/observations"

DEPOT_LAT = float(os.environ.get("DEPOT_LAT", "4.6720"))
DEPOT_LON = float(os.environ.get("DEPOT_LON", "-74.0660"))
# Paper sec. 6.1 + 9.1 menciona flota completa Bogotá ~900 vehículos.
# Para Chapinero (5% de la ciudad) escalamos proporcionalmente.
NUM_VEHICLES = int(os.environ.get("NUM_VEHICLES", "12"))
VEHICLE_CAPACITY_L = int(os.environ.get("VEHICLE_CAPACITY_L", "12000"))
# Paper sec. 3.2 obj. 3: rutas óptimas en menos de 60 segundos.
# Default 30s deja margen sin ser excesivo para la demo.
SOLVER_TIME_LIMIT_S = int(os.environ.get("SOLVER_TIME_LIMIT_S", "30"))

REQUIRED_FIELDS = {"container_id", "timestamp", "state", "lat", "lon", "drone_id"}


# ===== Utilidades VRP (idénticas a la Lambda router) =====

def haversine_m(lat1, lon1, lat2, lon2):
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def state_to_demand(state: int) -> int:
    return {0: 0, 1: 80, 2: 160, 3: 240, 4: 360}.get(state, 240)


def solve_vrp(candidates: list[dict]) -> dict:
    if not candidates:
        return {"routes": [], "total_distance_m": 0, "total_load_l": 0,
                "containers_visited": 0, "vehicles_used": 0, "solve_seconds": 0}

    nodes = [(DEPOT_LAT, DEPOT_LON)] + [(c["lat"], c["lon"]) for c in candidates]
    demands = [0] + [state_to_demand(c["state"]) for c in candidates]
    n = len(nodes)
    matrix = [[0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            d = int(haversine_m(*nodes[i], *nodes[j]))
            matrix[i][j] = matrix[j][i] = d

    manager = pywrapcp.RoutingIndexManager(n, NUM_VEHICLES, 0)
    routing = pywrapcp.RoutingModel(manager)

    def dist_cb(i, j):
        return matrix[manager.IndexToNode(i)][manager.IndexToNode(j)]

    transit_idx = routing.RegisterTransitCallback(dist_cb)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_idx)

    def demand_cb(i):
        return demands[manager.IndexToNode(i)]

    demand_idx = routing.RegisterUnaryTransitCallback(demand_cb)
    routing.AddDimensionWithVehicleCapacity(
        demand_idx, 0, [VEHICLE_CAPACITY_L] * NUM_VEHICLES, True, "Capacity"
    )

    for i, c in enumerate(candidates, start=1):
        node_idx = manager.NodeToIndex(i)
        penalty = 1_000_000 if c["state"] == 4 else 300_000
        routing.AddDisjunction([node_idx], penalty)

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.seconds = SOLVER_TIME_LIMIT_S

    t0 = time.time()
    solution = routing.SolveWithParameters(params)
    secs = time.time() - t0
    if not solution:
        return {"routes": [], "total_distance_m": 0, "total_load_l": 0,
                "containers_visited": 0, "vehicles_used": 0, "solve_seconds": secs}

    routes, total_d, total_l, used = [], 0, 0, 0
    for v in range(NUM_VEHICLES):
        idx = routing.Start(v)
        stops, rd, rl = [], 0, 0
        while not routing.IsEnd(idx):
            node = manager.IndexToNode(idx)
            if node == 0:
                stops.append({"container_id": "DEPOT", "lat": DEPOT_LAT, "lon": DEPOT_LON})
            else:
                c = candidates[node - 1]
                stops.append({"container_id": c["container_id"], "lat": c["lat"], "lon": c["lon"],
                              "state": c["state"], "demand_l": state_to_demand(c["state"])})
                rl += state_to_demand(c["state"])
            prev = idx
            idx = solution.Value(routing.NextVar(idx))
            rd += routing.GetArcCostForVehicle(prev, idx, v)
        stops.append({"container_id": "DEPOT", "lat": DEPOT_LAT, "lon": DEPOT_LON})
        if len(stops) > 2:
            used += 1
            total_d += rd
            total_l += rl
            routes.append({"vehicle_id": v, "stops": stops, "distance_m": rd, "load_l": rl})

    return {
        "routes": routes,
        "total_distance_m": total_d,
        "total_load_l": total_l,
        "containers_visited": sum(len(r["stops"]) - 2 for r in routes),
        "vehicles_used": used,
        "solve_seconds": round(secs, 2),
    }


# ===== Estado compartido =====
db = get_default_db()
trigger_q: "queue.Queue[dict]" = queue.Queue(maxsize=100)
stop_event = threading.Event()
# Lock para counters compartidos entre hilos. Sin esto, las operaciones
# read-modify-write de Python (e.g. `metrics["received"] += 1`) NO son
# atómicas y se pueden perder cuentas bajo carga alta.
metrics_lock = threading.Lock()
metrics = {"received": 0, "valid": 0, "errors": 0, "overflow_triggers": 0}


def bump(key: str, delta: int = 1):
    with metrics_lock:
        metrics[key] += delta


# ===== Ingest worker (subscriber MQTT) =====

def validate(payload: dict) -> dict:
    missing = REQUIRED_FIELDS - set(payload.keys())
    if missing:
        raise ValueError(f"Faltan campos: {missing}")
    state = int(payload["state"])
    if state not in {0, 1, 2, 3, 4}:
        raise ValueError(f"Estado inválido: {state}")
    lat, lon = float(payload["lat"]), float(payload["lon"])
    return {
        "container_id": str(payload["container_id"]),
        "drone_id": str(payload["drone_id"]),
        "timestamp": str(payload["timestamp"]),
        "state": state,
        "state_label": payload.get("state_label", ""),
        "lat": lat, "lon": lon,
        "confidence": float(payload.get("confidence", 0.0)),
    }


def on_message(client, userdata, msg):
    bump("received")
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
        rec = validate(payload)
        db.upsert_state(rec)
        db.insert_event(payload)
        bump("valid")
        if rec["state"] == 4:
            try:
                trigger_q.put_nowait({"trigger": "overflow",
                                       "container_id": rec["container_id"]})
                bump("overflow_triggers")
                log.info("Overflow detectado en %s — reruteo encolado", rec["container_id"])
            except queue.Full:
                pass  # Ya hay un trigger pendiente, suficiente
    except Exception as e:
        bump("errors")
        log.warning("Mensaje inválido: %s", e)


def ingest_worker():
    log.info("[ingest] arrancando, conectando a %s:%d", MQTT_HOST, MQTT_PORT)
    client = mqtt.Client(client_id=f"dw-ingest-{os.getpid()}", protocol=mqtt.MQTTv311)
    client.on_connect = lambda c, u, f, rc: (
        log.info("[ingest] conectado rc=%s, suscribiendo a %s", rc, TOPIC),
        c.subscribe(TOPIC, qos=1),
    )
    client.on_message = on_message

    while not stop_event.is_set():
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            client.loop_forever(retry_first_connection=False)
        except (ConnectionRefusedError, OSError) as e:
            log.warning("[ingest] sin broker (%s) — reintentando en 5s", e)
            stop_event.wait(5)
        except Exception as e:
            log.error("[ingest] error: %s — reintentando en 5s", e)
            stop_event.wait(5)


# ===== Router worker (consumer de triggers) =====

def run_router(trigger: str = "manual"):
    candidates = db.get_critical_candidates(min_state=3)
    log.info("[router] %s — candidatos=%d", trigger, len(candidates))
    if not candidates:
        return None
    plan = solve_vrp(candidates)
    plan["route_id"] = f"plan-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
    plan["created_at"] = datetime.now(timezone.utc).isoformat()
    plan["trigger"] = trigger
    db.save_route(plan)

    # Simular recolección: los camiones del plan recogen los contenedores
    # visitados, que vuelven a estado 0. Cierra el ciclo dron→ruta→camión→reset.
    visited_ids = [
        s["container_id"]
        for r in plan["routes"]
        for s in r["stops"]
        if s["container_id"] != "DEPOT"
    ]
    collected = db.mark_collected(visited_ids)

    log.info("[router] OK %s · vehículos=%d · contenedores=%d · %.1fkm · %.2fs · recolectados=%d",
             plan["route_id"], plan["vehicles_used"], plan["containers_visited"],
             plan["total_distance_m"] / 1000.0, plan.get("solve_seconds", 0), collected)
    return plan


def router_worker():
    log.info("[router] arrancando")
    last_periodic = time.time()
    DEBOUNCE_S = 5.0  # Coalescer triggers que lleguen en esta ventana
    while not stop_event.is_set():
        try:
            # Espera el primer trigger
            first = trigger_q.get(timeout=2.0)
            # Drena triggers adicionales en la ventana de debounce: si llegan
            # 50 overflows en 5s, corremos el solver una sola vez con el estado
            # consolidado de la BD, no 50 veces.
            extra = 0
            deadline = time.time() + DEBOUNCE_S
            while time.time() < deadline:
                try:
                    trigger_q.get(timeout=max(0.1, deadline - time.time()))
                    extra += 1
                except queue.Empty:
                    break
            if extra:
                log.info("[router] coalescidos %d triggers extra (debounce)", extra)
            run_router(first.get("trigger", "manual"))
        except queue.Empty:
            # Cada 5 minutos, ruteo periódico (aunque no haya overflow)
            if time.time() - last_periodic > 300:
                run_router("periodic")
                last_periodic = time.time()


# ===== Métricas (cada 30s) =====

def metrics_worker():
    while not stop_event.is_set():
        if stop_event.wait(30):
            break
        log.info("[stats] received=%d valid=%d errors=%d overflows=%d events_db=%d",
                 metrics["received"], metrics["valid"], metrics["errors"],
                 metrics["overflow_triggers"], db.count_events())


# ===== Main =====

def main():
    db.init()
    log.info("DB lista en %s", db.path)

    threads = [
        threading.Thread(target=ingest_worker, name="ingest", daemon=True),
        threading.Thread(target=router_worker, name="router", daemon=True),
        threading.Thread(target=metrics_worker, name="metrics", daemon=True),
    ]
    for t in threads:
        t.start()

    def shutdown(*_):
        log.info("=== Shutdown solicitado ===")
        stop_event.set()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    log.info("=" * 60)
    log.info("DroneWaste local arrancado")
    log.info("  MQTT broker:  %s:%d", MQTT_HOST, MQTT_PORT)
    log.info("  Topic:        %s", TOPIC)
    log.info("  SQLite:       %s", db.path)
    log.info("Lanza en otra terminal:")
    log.info("  python simulator/drone_sim_local.py --rate 30 --duration 1800")
    log.info("Y el dashboard:")
    log.info("  streamlit run local/dashboard.py")
    log.info("Ctrl+C para detener.")
    log.info("=" * 60)

    while not stop_event.is_set():
        time.sleep(1)
    log.info("Bye.")


if __name__ == "__main__":
    main()

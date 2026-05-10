"""
Capa de persistencia SQLite para el modo local.

Reemplaza:
  - DynamoDB tabla `state`  → tabla container_state
  - DynamoDB tabla `routes` → tabla routes
  - S3 events bucket        → tabla events (JSON-Lines como filas)

Uso:
    from local.db import DB
    db = DB("local/dronewaste.sqlite")
    db.init()
    db.upsert_state(record)
"""
import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

log = logging.getLogger("dw.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS container_state (
    container_id TEXT PRIMARY KEY,
    state INTEGER NOT NULL,
    state_label TEXT,
    last_seen TEXT,
    last_drone TEXT,
    lat REAL,
    lon REAL,
    confidence REAL,
    updates INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_state_state ON container_state(state);
CREATE INDEX IF NOT EXISTS idx_state_lastseen ON container_state(last_seen);

CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    container_id TEXT NOT NULL,
    drone_id TEXT,
    timestamp TEXT,
    state INTEGER,
    payload TEXT,                  -- JSON crudo
    ingested_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_events_container ON events(container_id);
CREATE INDEX IF NOT EXISTS idx_events_ingested ON events(ingested_at);

CREATE TABLE IF NOT EXISTS routes (
    route_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    trigger TEXT,
    vehicles_used INTEGER,
    containers_visited INTEGER,
    total_distance_m REAL,
    total_load_l INTEGER,
    solve_seconds REAL,
    routes_json TEXT               -- JSON serializado
);
CREATE INDEX IF NOT EXISTS idx_routes_created ON routes(created_at DESC);
"""


class DB:
    """Wrapper thread-safe sobre SQLite con WAL mode."""

    def __init__(self, path: str):
        self.path = str(Path(path).resolve())
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    @contextmanager
    def _conn(self):
        # check_same_thread=False + lock manual permite usar la misma instancia
        # entre el hilo del subscriber MQTT y el del router.
        conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        try:
            yield conn
        finally:
            conn.close()

    def init(self):
        log.info("Inicializando schema en %s", self.path)
        with self._lock, self._conn() as c:
            c.executescript(SCHEMA)
            c.commit()

    # ---- Estado de contenedores (reemplaza DynamoDB state) ----

    def upsert_state(self, rec: dict):
        with self._lock, self._conn() as c:
            c.execute(
                """
                INSERT INTO container_state
                    (container_id, state, state_label, last_seen, last_drone,
                     lat, lon, confidence, updates)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(container_id) DO UPDATE SET
                    state = excluded.state,
                    state_label = excluded.state_label,
                    last_seen = excluded.last_seen,
                    last_drone = excluded.last_drone,
                    lat = excluded.lat,
                    lon = excluded.lon,
                    confidence = excluded.confidence,
                    updates = container_state.updates + 1
                """,
                (
                    rec["container_id"], rec["state"], rec.get("state_label"),
                    rec["timestamp"], rec.get("drone_id"),
                    rec["lat"], rec["lon"], rec.get("confidence", 0.0),
                ),
            )
            c.commit()

    def get_all_states(self) -> list[dict]:
        with self._lock, self._conn() as c:
            rows = c.execute("SELECT * FROM container_state").fetchall()
            return [dict(r) for r in rows]

    def get_critical_candidates(self, min_state: int = 3) -> list[dict]:
        with self._lock, self._conn() as c:
            rows = c.execute(
                "SELECT container_id, lat, lon, state FROM container_state WHERE state >= ?",
                (min_state,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_collected(self, container_ids: list[str]) -> int:
        """
        Marca contenedores como recolectados (state=0).

        Simula que los camiones del plan generado por el router llegaron
        y vaciaron los contenedores. Esto cierra el ciclo del modelo:
        dron detecta llenado → router optimiza ruta → camiones recolectan
        → contenedores se vacían → simulador los vuelve a llenar.
        """
        if not container_ids:
            return 0
        placeholders = ",".join("?" * len(container_ids))
        with self._lock, self._conn() as c:
            cur = c.execute(
                f"""
                UPDATE container_state
                SET state = 0, state_label = 'VACIO'
                WHERE container_id IN ({placeholders})
                """,
                container_ids,
            )
            c.commit()
            return cur.rowcount

    # ---- Eventos crudos (reemplaza S3) ----

    def insert_event(self, payload: dict):
        with self._lock, self._conn() as c:
            c.execute(
                """
                INSERT INTO events (container_id, drone_id, timestamp, state, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    payload["container_id"], payload.get("drone_id"),
                    payload.get("timestamp"), payload.get("state"),
                    json.dumps(payload),
                ),
            )
            c.commit()

    def count_events(self) -> int:
        with self._lock, self._conn() as c:
            row = c.execute("SELECT COUNT(*) AS n FROM events").fetchone()
            return int(row["n"])

    # ---- Rutas (reemplaza DynamoDB routes) ----

    def save_route(self, plan: dict):
        with self._lock, self._conn() as c:
            c.execute(
                """
                INSERT INTO routes (route_id, created_at, trigger,
                                    vehicles_used, containers_visited,
                                    total_distance_m, total_load_l, solve_seconds,
                                    routes_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan["route_id"], plan["created_at"], plan.get("trigger", "manual"),
                    plan.get("vehicles_used", 0), plan.get("containers_visited", 0),
                    plan.get("total_distance_m", 0), plan.get("total_load_l", 0),
                    plan.get("solve_seconds", 0),
                    json.dumps(plan.get("routes", [])),
                ),
            )
            c.commit()

    def get_latest_route(self) -> dict | None:
        with self._lock, self._conn() as c:
            row = c.execute(
                "SELECT * FROM routes ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["routes"] = json.loads(d.pop("routes_json") or "[]")
            return d


def get_default() -> "DB":
    """Instancia por defecto, usando la ruta canónica del proyecto."""
    import os
    # Permitir override via env var
    path = os.environ.get("DRONEWASTE_DB_PATH")
    if not path:
        # Resolver relativo a la raíz del proyecto
        root = Path(__file__).resolve().parent.parent
        path = str(root / "local" / "dronewaste.sqlite")
    return DB(path)

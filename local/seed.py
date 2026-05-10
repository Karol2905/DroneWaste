"""
Pre-carga estado inicial en la SQLite local, para que el dashboard
se vea poblado al arrancar (no esperar a que el simulador llene).

Uso:
    python local/seed.py
"""
import json
import random
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from local.db import get_default as get_default_db

INITIAL_DIST = [0.30, 0.25, 0.20, 0.15, 0.10]
LABELS = {0: "VACIO", 1: "BAJO", 2: "MEDIO", 3: "ALTO", 4: "DESBORDADO"}


def main():
    random.seed(42)
    geojson_path = Path("data/chapinero_containers.geojson")
    if not geojson_path.exists():
        print(f"ERROR: {geojson_path} no existe.")
        print("Corre primero: python simulator/generate_containers.py")
        sys.exit(1)

    fc = json.loads(geojson_path.read_text())
    db = get_default_db()
    db.init()

    now = datetime.now(timezone.utc)
    inserted = 0
    for feat in fc["features"]:
        props = feat["properties"]
        if props.get("is_depot"):
            continue
        lon, lat = feat["geometry"]["coordinates"]
        state = random.choices(range(5), weights=INITIAL_DIST)[0]
        rec = {
            "container_id": props["container_id"],
            "drone_id": "dw-drone-01",
            "timestamp": (now - timedelta(minutes=random.randint(1, 240))).isoformat(),
            "state": state,
            "state_label": LABELS[state],
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "confidence": round(random.uniform(0.85, 0.98), 4),
        }
        db.upsert_state(rec)
        inserted += 1

    from collections import Counter
    rows = db.get_all_states()
    dist = Counter(r["state"] for r in rows)
    print(f"OK: {inserted} contenedores cargados en {db.path}")
    for s in sorted(dist):
        print(f"  Estado {s} ({LABELS[s]}): {dist[s]} ({dist[s]/len(rows)*100:.1f}%)")


if __name__ == "__main__":
    main()

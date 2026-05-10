"""
Pre-carga estado inicial de los 2.000 contenedores en DynamoDB con
distribución realista, para que el dashboard se vea poblado desde el
arranque (no esperar a que el simulador llene la tabla).

Uso:
    python scripts/seed_history.py --table dronewaste-demo-state
"""
import argparse
import json
import os
import random
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path

import boto3

INITIAL_DIST = [0.30, 0.25, 0.20, 0.15, 0.10]  # Vacío → Desbordado
STATE_LABELS = {0: "VACIO", 1: "BAJO", 2: "MEDIO", 3: "ALTO", 4: "DESBORDADO"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--table", default="dronewaste-demo-state")
    p.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    p.add_argument("--containers", default="data/chapinero_containers.geojson")
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    random.seed(args.seed)

    fc = json.loads(Path(args.containers).read_text())
    items = []

    now = datetime.now(timezone.utc)
    for feat in fc["features"]:
        props = feat["properties"]
        if props.get("is_depot"):
            continue
        lon, lat = feat["geometry"]["coordinates"]
        state = random.choices(range(5), weights=INITIAL_DIST)[0]
        # Variar last_seen para simular drone barriendo zonas
        minutes_ago = random.randint(1, 240)
        last_seen = (now - timedelta(minutes=minutes_ago)).isoformat()

        items.append({
            "container_id": props["container_id"],
            "state": state,
            "state_label": STATE_LABELS[state],
            "last_seen": last_seen,
            "last_drone": "dw-drone-01",
            "lat": Decimal(str(round(lat, 6))),
            "lon": Decimal(str(round(lon, 6))),
            "confidence": Decimal(str(round(random.uniform(0.85, 0.98), 4))),
            "updates": random.randint(1, 15),
        })

    print(f"Insertando {len(items)} ítems en {args.table}...")
    dynamodb = boto3.resource("dynamodb", region_name=args.region)
    table = dynamodb.Table(args.table)

    with table.batch_writer() as batch:
        for it in items:
            batch.put_item(Item=it)

    # Resumen
    from collections import Counter
    dist = Counter(it["state"] for it in items)
    print(f"OK: {len(items)} contenedores cargados.")
    for s in sorted(dist):
        print(f"  Estado {s} ({STATE_LABELS[s]}): {dist[s]} ({dist[s]/len(items)*100:.1f}%)")


if __name__ == "__main__":
    main()

"""
Genera ~2.000 contenedores sintéticos distribuidos dentro del polígono
aproximado de la localidad de Chapinero, Bogotá.

Para una demo no necesitamos el polígono catastral exacto: usamos un
bounding box realista + jitter para que los puntos queden distribuidos
sobre las calles principales.

Salida: data/chapinero_containers.geojson (FeatureCollection de Points)
"""

import json
import random
import math
from pathlib import Path
from datetime import datetime, timezone

# Bounding box aproximado de Chapinero (lat, lon)
# Norte: Calle 100 ~ 4.6850
# Sur:   Calle 39 ~ 4.6280
# Oeste: Av. Caracas ~ -74.0700
# Este:  Cerros Orientales ~ -74.0380
LAT_MIN, LAT_MAX = 4.6280, 4.6850
LON_MIN, LON_MAX = -74.0700, -74.0380

# Centros de actividad (zonas comerciales con más contenedores)
HOTSPOTS = [
    (4.6680, -74.0570, 0.012, 0.4),  # Zona T / Zona Rosa
    (4.6480, -74.0620, 0.010, 0.3),  # Chapinero Central
    (4.6580, -74.0500, 0.008, 0.3),  # Quinta Camacho
]

CAPACITIES_L = [120, 240, 360, 660, 1100]  # litros, contenedores estándar
CAPACITY_WEIGHTS = [0.10, 0.45, 0.25, 0.15, 0.05]

# Depósito de la flota (patio de camiones, ej: cerca a la 80)
DEPOT = {
    "container_id": "DEPOT-CHAPINERO",
    "lat": 4.6720,
    "lon": -74.0660,
    "is_depot": True,
}


def sample_point():
    """Mezcla puntos uniformes con clusters alrededor de hotspots."""
    if random.random() < 0.55:
        # Cluster cerca de un hotspot
        weights = [w for _, _, _, w in HOTSPOTS]
        idx = random.choices(range(len(HOTSPOTS)), weights=weights)[0]
        cy, cx, sigma, _ = HOTSPOTS[idx]
        # Distribución gaussiana truncada al bbox
        for _ in range(10):
            lat = random.gauss(cy, sigma)
            lon = random.gauss(cx, sigma)
            if LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX:
                return lat, lon
    # Fallback: uniforme
    return random.uniform(LAT_MIN, LAT_MAX), random.uniform(LON_MIN, LON_MAX)


def main(n: int = 2000, seed: int = 42, out_path: str = "data/chapinero_containers.geojson"):
    random.seed(seed)

    features = []

    # Depot primero
    features.append({
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [DEPOT["lon"], DEPOT["lat"]]},
        "properties": {
            "container_id": DEPOT["container_id"],
            "is_depot": True,
            "capacity_l": 0,
            "neighborhood": "Depot",
        },
    })

    neighborhoods = ["Zona Rosa", "Chicó", "Chapinero Central", "Quinta Camacho",
                     "Lago", "El Refugio", "Rosales", "Pardo Rubio", "San Isidro"]

    for i in range(n):
        lat, lon = sample_point()
        capacity = random.choices(CAPACITIES_L, weights=CAPACITY_WEIGHTS)[0]
        # Probabilidad de ser de "alta demanda" cerca de hotspots
        d_min = min(math.hypot(lat - hy, lon - hx) for hy, hx, _, _ in HOTSPOTS)
        high_demand = d_min < 0.012

        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "container_id": f"CHAP-{i+1:05d}",
                "is_depot": False,
                "capacity_l": capacity,
                "high_demand": high_demand,
                "neighborhood": random.choice(neighborhoods),
                # Estado inicial vacío; el simulador lo modifica
                "initial_state": 0,
            },
        })

    fc = {
        "type": "FeatureCollection",
        "metadata": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "count": len(features),
            "bbox": [LON_MIN, LAT_MIN, LON_MAX, LAT_MAX],
            "seed": seed,
        },
        "features": features,
    }

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(fc))
    print(f"OK: {len(features)} features escritas en {out}")
    print(f"  - 1 depot, {len(features) - 1} contenedores")
    print(f"  - Hotspots: {len(HOTSPOTS)}")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--count", type=int, default=2000)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", type=str, default="data/chapinero_containers.geojson")
    args = p.parse_args()
    main(args.count, args.seed, args.out)

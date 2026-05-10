"""
Test rápido del solver localmente, sin necesidad de DynamoDB.
Mockea boto3 y prueba que solve_vrp() retorna rutas razonables.
"""
import sys
import os
import random
from unittest.mock import MagicMock

# Mock boto3 antes de importar app
sys.modules["boto3"] = MagicMock()
sys.modules["boto3.dynamodb"] = MagicMock()
sys.modules["boto3.dynamodb.conditions"] = MagicMock()

os.environ["STATE_TABLE"] = "test"
os.environ["ROUTES_TABLE"] = "test"

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambdas", "router"))
from app import solve_vrp

random.seed(7)

# 50 contenedores random alrededor de Chapinero, mezcla de estados 3 y 4
candidates = []
for i in range(50):
    candidates.append({
        "container_id": f"CHAP-{i:05d}",
        "lat": random.uniform(4.628, 4.685),
        "lon": random.uniform(-74.07, -74.038),
        "state": random.choice([3, 3, 3, 4]),
        "demand_l": random.choice([240, 360]),
    })

print(f"Resolviendo CVRP con {len(candidates)} contenedores...")
plan = solve_vrp(candidates)

print(f"\n=== Plan generado ===")
print(f"Vehículos usados: {plan['vehicles_used']}")
print(f"Contenedores visitados: {plan['containers_visited']}")
print(f"Distancia total: {plan['total_distance_m']/1000:.2f} km")
print(f"Carga total: {plan['total_load_l']} L")
print(f"Tiempo de resolución: {plan['solve_seconds']}s")
print()
for r in plan["routes"]:
    print(f"  Vehículo {r['vehicle_id']}: {len(r['stops'])-2} stops, "
          f"{r['distance_m']/1000:.2f} km, {r['load_l']} L")

assert plan["vehicles_used"] >= 1, "Debe usar al menos 1 vehículo"
assert plan["containers_visited"] > 0, "Debe visitar al menos 1 contenedor"
print("\n✓ Test del solver: OK")

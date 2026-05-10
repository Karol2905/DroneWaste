"""
DroneWaste — Dashboard de monitoreo y visualización de rutas

Lee en vivo el estado de los contenedores desde DynamoDB y muestra:
- Mapa con contenedores codificados por color según estado de llenado
- Rutas optimizadas del último plan
- KPIs operacionales (km, contenedores críticos, cobertura, etc.)
- Distribución de estados
- Botón para forzar reoptimización

Uso:
    streamlit run dashboard/app.py
"""
import json
import os
from datetime import datetime, timezone, timedelta

import boto3
import folium
import pandas as pd
import streamlit as st
from boto3.dynamodb.conditions import Attr
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

# ===== Configuración =====
STATE_TABLE = os.environ.get("STATE_TABLE", "dronewaste-demo-state")
ROUTES_TABLE = os.environ.get("ROUTES_TABLE", "dronewaste-demo-routes")
ROUTER_FUNCTION = os.environ.get("ROUTER_FUNCTION", "dronewaste-demo-router")
REGION = os.environ.get("AWS_REGION", "us-east-1")

STATE_COLORS = {
    0: "#9CA3AF",  # gris  - Vacío
    1: "#10B981",  # verde - Bajo
    2: "#FBBF24",  # ámbar - Medio
    3: "#F97316",  # naranja - Alto
    4: "#DC2626",  # rojo  - Desbordado
}
STATE_LABELS = {0: "Vacío", 1: "Bajo", 2: "Medio", 3: "Alto", 4: "Desbordado"}

st.set_page_config(
    page_title="DroneWaste — Monitoreo en Tiempo Real",
    page_icon="🚁",
    layout="wide",
)

# ===== Boto3 con cache =====
@st.cache_resource
def get_clients():
    dynamodb = boto3.resource("dynamodb", region_name=REGION)
    lambda_client = boto3.client("lambda", region_name=REGION)
    return dynamodb, lambda_client


@st.cache_data(ttl=10)
def fetch_states():
    dynamodb, _ = get_clients()
    table = dynamodb.Table(STATE_TABLE)
    items = []
    last_key = None
    while True:
        kwargs = {}
        if last_key:
            kwargs["ExclusiveStartKey"] = last_key
        resp = table.scan(**kwargs)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
    if not items:
        return pd.DataFrame(columns=["container_id", "lat", "lon", "state", "last_seen"])
    df = pd.DataFrame(items)
    for col in ("lat", "lon", "state", "confidence", "updates"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


@st.cache_data(ttl=15)
def fetch_latest_plan():
    dynamodb, _ = get_clients()
    table = dynamodb.Table(ROUTES_TABLE)
    resp = table.scan()
    items = resp.get("Items", [])
    if not items:
        return None
    items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    plan = items[0]
    if isinstance(plan.get("routes"), str):
        plan["routes"] = json.loads(plan["routes"])
    return plan


def trigger_router():
    _, lambda_client = get_clients()
    lambda_client.invoke(
        FunctionName=ROUTER_FUNCTION,
        InvocationType="RequestResponse",
        Payload=json.dumps({"trigger": "manual_dashboard"}).encode(),
    )


# ===== UI =====
st.title("🚁 DroneWaste — Monitoreo Inteligente de Residuos")
st.caption("Demo MVP · Localidad de Chapinero, Bogotá · TDSE ECI 2026")

# Sidebar
with st.sidebar:
    st.header("Controles")
    auto_refresh = st.checkbox("Auto-refresh (60s)", value=True)
    if st.button("🔄 Recalcular rutas ahora", type="primary"):
        with st.spinner("Resolviendo D-VRP..."):
            try:
                trigger_router()
                st.success("Plan recalculado")
                st.cache_data.clear()
            except Exception as e:
                st.error(f"Error: {e}")
    st.divider()
    st.markdown("### Leyenda de estados")
    for state, label in STATE_LABELS.items():
        st.markdown(
            f"<span style='display:inline-block;width:14px;height:14px;"
            f"background:{STATE_COLORS[state]};border-radius:50%;"
            f"margin-right:8px;vertical-align:middle'></span> "
            f"<b>{state}</b> — {label}",
            unsafe_allow_html=True,
        )
    st.divider()
    st.caption(f"Tabla: `{STATE_TABLE}`")
    st.caption(f"Región: `{REGION}`")

# Datos
df = fetch_states()
plan = fetch_latest_plan()

if df.empty:
    st.warning(
        "No hay observaciones en DynamoDB todavía. "
        "Asegúrate de que el simulador esté corriendo y publicando a IoT Core."
    )
    st.stop()

# ===== KPIs =====
total = len(df)
critical = int((df["state"] >= 3).sum())
overflow = int((df["state"] == 4).sum())
last_update = df["last_seen"].max() if "last_seen" in df.columns else "N/A"

# Métricas del paper
KM_BASELINE_PER_DAY = 38000  # Cuadro 6
projected_reduction = 0.34  # 34% paper

col1, col2, col3, col4, col5 = st.columns(5)
col1.metric("Contenedores", f"{total:,}")
col2.metric("Críticos (≥3)", critical, delta=f"{critical/total*100:.1f}%")
col3.metric("Desbordados", overflow,
            delta=f"-{(1 - overflow/max(1,total))*100:.1f}% objetivo")
if plan:
    col4.metric("Plan vigente",
                f"{plan.get('vehicles_used', 0)} veh.",
                delta=f"{float(plan.get('total_distance_m', 0))/1000:.1f} km")
else:
    col4.metric("Plan vigente", "—")
col5.metric("Reducción proy.", f"{projected_reduction*100:.0f}%",
            delta="paper §9.1", delta_color="off")

# ===== Tabs =====
tab_map, tab_routes, tab_analytics = st.tabs(["🗺️ Mapa", "🚛 Rutas", "📊 Analítica"])

# --- Mapa ---
with tab_map:
    st.subheader("Estado de contenedores")
    center_lat = df["lat"].mean()
    center_lon = df["lon"].mean()

    fmap = folium.Map(location=[center_lat, center_lon], zoom_start=14, tiles="cartodbpositron")

    cluster = MarkerCluster(disable_clustering_at_zoom=15).add_to(fmap)

    for _, row in df.iterrows():
        state = int(row["state"])
        color = STATE_COLORS.get(state, "#000")
        folium.CircleMarker(
            location=[row["lat"], row["lon"]],
            radius=5 if state < 3 else 7,
            color=color,
            fill=True,
            fillColor=color,
            fillOpacity=0.8,
            popup=folium.Popup(
                f"<b>{row['container_id']}</b><br>"
                f"Estado: {state} ({STATE_LABELS[state]})<br>"
                f"Última obs: {row.get('last_seen', 'N/A')}<br>"
                f"Confianza: {float(row.get('confidence', 0)):.2f}",
                max_width=250,
            ),
        ).add_to(cluster)

    # Si hay plan, añadir las rutas
    if plan and plan.get("routes"):
        ROUTE_COLORS = ["#1F77B4", "#FF7F0E", "#2CA02C", "#D62728",
                         "#9467BD", "#8C564B", "#E377C2", "#17BECF"]
        for i, route in enumerate(plan["routes"]):
            stops = route["stops"]
            coords = [[float(s["lat"]), float(s["lon"])] for s in stops]
            folium.PolyLine(
                coords,
                color=ROUTE_COLORS[i % len(ROUTE_COLORS)],
                weight=4,
                opacity=0.7,
                tooltip=f"Vehículo {route['vehicle_id']} — "
                        f"{float(route['distance_m'])/1000:.1f} km, "
                        f"{int(route['load_l'])} L"
            ).add_to(fmap)

    st_folium(fmap, width=None, height=600, returned_objects=[])

# --- Rutas ---
with tab_routes:
    if not plan:
        st.info("No hay plan de rutas todavía. Presiona 'Recalcular rutas ahora' en la barra lateral.")
    else:
        st.subheader(f"Plan {plan.get('route_id', '?')}")
        st.caption(f"Generado: {plan.get('created_at', '')} · "
                   f"Trigger: `{plan.get('trigger', 'manual')}` · "
                   f"Tiempo de resolución: {plan.get('solve_seconds', '?')}s")

        rcol1, rcol2, rcol3, rcol4 = st.columns(4)
        rcol1.metric("Vehículos usados", plan.get("vehicles_used", 0))
        rcol2.metric("Contenedores visitados", plan.get("containers_visited", 0))
        rcol3.metric("Distancia total", f"{float(plan.get('total_distance_m', 0))/1000:.1f} km")
        rcol4.metric("Carga total", f"{int(plan.get('total_load_l', 0)):,} L")

        for route in plan.get("routes", []):
            with st.expander(
                f"Vehículo {route['vehicle_id']} — "
                f"{len(route['stops'])-2} paradas, "
                f"{float(route['distance_m'])/1000:.2f} km, "
                f"{int(route['load_l'])} L"
            ):
                stops_df = pd.DataFrame(route["stops"])
                st.dataframe(stops_df, use_container_width=True, hide_index=True)

# --- Analítica ---
with tab_analytics:
    st.subheader("Distribución de estados")
    state_counts = df["state"].value_counts().sort_index()
    chart_data = pd.DataFrame({
        "Estado": [STATE_LABELS.get(int(s), str(s)) for s in state_counts.index],
        "Cantidad": state_counts.values,
    })
    st.bar_chart(chart_data, x="Estado", y="Cantidad", height=320)

    st.subheader("Top 20 contenedores con más actualizaciones")
    if "updates" in df.columns:
        top = df.nlargest(20, "updates")[
            ["container_id", "state", "updates", "last_seen"]
        ]
        st.dataframe(top, use_container_width=True, hide_index=True)

    st.subheader("Datos crudos (primeras 100 filas)")
    st.dataframe(df.head(100), use_container_width=True, hide_index=True)

# Auto-refresh
if auto_refresh:
    import time
    time.sleep(60)
    st.rerun()

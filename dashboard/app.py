"""
DroneWaste — Dashboard de monitoreo y visualizacion de rutas
UI premium dark — sidebar limpia, expander nativo para diagnostico
"""
import json
import os
from datetime import datetime, timezone, timedelta

import boto3
import folium
import pandas as pd
import streamlit as st
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

# ===== Config =====
STATE_TABLE     = os.environ.get("STATE_TABLE",     "dronewaste-demo-state")
ROUTES_TABLE    = os.environ.get("ROUTES_TABLE",    "dronewaste-demo-routes")
ROUTER_FUNCTION = os.environ.get("ROUTER_FUNCTION", "dronewaste-demo-router")
REGION          = os.environ.get("AWS_REGION",      "us-east-1")

STATE_COLORS = {0:"#4B5563", 1:"#10B981", 2:"#F59E0B", 3:"#F97316", 4:"#EF4444"}
PLOT_COLORS  = STATE_COLORS
STATE_LABELS = {0:"Vacio",   1:"Bajo",    2:"Medio",   3:"Alto",    4:"Desbordado"}

st.set_page_config(
    page_title="DroneWaste · Monitoreo",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Space+Mono:wght@400;700&family=DM+Sans:wght@300;400;500;600&display=swap');

:root {
    --bg:      #080D1A;
    --surface: #0F1623;
    --card:    #141C2E;
    --border:  #1E2D45;
    --accent:  #635BFF;
    --cyan:    #00D4FF;
    --green:   #10B981;
    --amber:   #F59E0B;
    --red:     #EF4444;
    --orange:  #F97316;
    --text:    #CBD5E1;
    --muted:   #4B5563;
    --white:   #F1F5F9;
}

html, body { background: var(--bg) !important; }

[data-testid="stAppViewContainer"],
[data-testid="stAppViewBlockContainer"],
[data-testid="block-container"],
[data-testid="stMainBlockContainer"],
.main, .block-container {
    background: var(--bg) !important;
    padding-top: 0 !important;
}

/* Eliminar franja blanca y header */
[data-testid="stHeader"], header[data-testid="stHeader"] {
    background: var(--bg) !important;
    height: 0 !important;
    min-height: 0 !important;
    border: none !important;
}
[data-testid="stToolbar"]    { display: none !important; }
[data-testid="stDecoration"] { display: none !important; }

/* Sidebar */
[data-testid="stSidebar"] {
    background: var(--surface) !important;
    border-right: 1px solid var(--border) !important;
}
[data-testid="stSidebar"] * { color: var(--text) !important; }
[data-testid="stSidebarContent"] { padding: 0 8px !important; }

/* Ocultar solo el header de navegacion (keyboard_d) sin tocar el contenido */
[data-testid="stSidebarHeader"] { display: none !important; }
[data-testid="stSidebarNav"]    { display: none !important; }
[data-testid="collapsedControl"]{ display: none !important; }

/* Tipografia global */
*, p, div, span, label {
    font-family: 'DM Sans', sans-serif !important;
    color: var(--text);
}

/* ---- Topbar ---- */
.dw-topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 24px 0 20px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 24px;
}
.dw-brand { display: flex; align-items: center; gap: 14px; }
.dw-icon {
    width: 42px; height: 42px;
    background: linear-gradient(135deg, var(--accent), var(--cyan));
    border-radius: 10px;
    display: flex; align-items: center; justify-content: center;
    box-shadow: 0 0 20px rgba(99,91,255,0.35);
    flex-shrink: 0;
}
.dw-wordmark {
    font-family: 'Space Mono', monospace !important;
    font-size: 18px; font-weight: 700; letter-spacing: 2px;
    color: var(--white) !important;
}
.dw-tagline { font-size: 11px; color: var(--muted); margin-top: 3px; }
.dw-badge {
    display: flex; align-items: center; gap: 8px;
    font-family: 'Space Mono', monospace;
    font-size: 10px; letter-spacing: 1.5px;
    color: var(--green);
    background: rgba(16,185,129,0.08);
    border: 1px solid rgba(16,185,129,0.22);
    border-radius: 20px; padding: 6px 16px;
}
.dw-dot {
    width: 7px; height: 7px; border-radius: 50%;
    background: var(--green);
    animation: blink 1.8s ease-in-out infinite;
}
@keyframes blink { 0%,100%{opacity:1} 50%{opacity:.3} }

/* ---- KPI cards ---- */
.kpi-row {
    display: grid;
    grid-template-columns: repeat(5,1fr);
    gap: 12px;
    margin-bottom: 24px;
}
.kpi {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px 16px 14px;
    position: relative; overflow: hidden;
}
.kpi-bar {
    position: absolute; top:0; left:0; right:0;
    height: 3px;
    background: var(--bar-color, var(--accent));
}
.kpi-lbl {
    font-size: 10px; font-weight: 600;
    letter-spacing: 1.5px; text-transform: uppercase;
    color: var(--muted); margin-bottom: 12px;
}
.kpi-val {
    font-family: 'Space Mono', monospace !important;
    font-size: 30px; font-weight: 700;
    color: var(--white) !important; line-height: 1;
}
.kpi-val sub {
    font-size: 16px; color: var(--muted) !important;
    margin-left: 2px; vertical-align: baseline;
}
.kpi-hint { font-size: 11px; color: var(--muted); margin-top: 8px; }
.kpi-hint.ok  { color: var(--green) !important; }
.kpi-hint.bad { color: var(--red)   !important; }

/* ---- Sidebar custom HTML ---- */
.sb-live {
    margin: 14px 16px 12px;
    display: flex; align-items: center; gap: 8px;
}
.sb-live-dot {
    width: 7px; height: 7px; border-radius: 50%;
    background: var(--green);
    animation: blink 1.8s infinite; flex-shrink: 0;
}
.sb-live-txt  { font-size: 11px; color: var(--green) !important; font-weight: 600; letter-spacing: 0.5px; }
.sb-live-time { font-size: 10px; color: #374151 !important; margin-left: auto; }

.sb-divider { height: 1px; background: var(--border); margin: 0 16px; }

.sb-sec-lbl {
    font-size: 9px; font-weight: 700;
    letter-spacing: 2px; text-transform: uppercase;
    color: #374151 !important;
    padding: 14px 16px 8px;
    display: block;
}

/* Leyenda */
.leg-list { padding: 0 16px; display: flex; flex-direction: column; gap: 1px; }
.leg-item { display: flex; align-items: center; gap: 10px; padding: 5px 6px; border-radius: 5px; }
.leg-pip  { width: 24px; height: 4px; border-radius: 2px; flex-shrink: 0; }
.leg-name { font-size: 12px; color: #64748B !important; }

/* Modelo ML */
.model-block {
    margin: 0 16px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 8px; padding: 10px 12px;
}
.model-row { display: flex; justify-content: space-between; margin-bottom: 5px; }
.model-row:last-child { margin-bottom: 0; }
.mk { font-size: 10px; color: #374151 !important; }
.mv { font-family: 'Space Mono', monospace !important; font-size: 11px; color: #94A3B8 !important; }
.mv.a { color: var(--accent) !important; }

/* Diagnostico rows dentro del expander */
.diag-row {
    display: flex; align-items: center;
    justify-content: space-between;
    padding: 6px 0; gap: 6px;
    border-bottom: 1px solid var(--border);
}
.diag-row:last-child { border-bottom: none; }
.diag-name-wrap { display: flex; align-items: center; gap: 6px; flex: 1; min-width: 0; }
.diag-dot  { width: 6px; height: 6px; border-radius: 50%; flex-shrink: 0; }
.diag-name { font-size: 11px; color: #64748B !important; }
.diag-right { text-align: right; flex-shrink: 0; }
.diag-val  { font-family: 'Space Mono', monospace !important; font-size: 13px; font-weight: 700; line-height: 1; }
.diag-sub  { font-size: 9px; color: #374151 !important; margin-top: 2px; }

/* Metrics dentro del sidebar — compactos */
[data-testid="stSidebar"] [data-testid="metric-container"] {
    background: var(--card) !important;
    border: 1px solid var(--border) !important;
    border-radius: 8px !important;
    padding: 10px 10px 8px !important;
}
[data-testid="stSidebar"] [data-testid="stMetricValue"] {
    font-family: 'Space Mono', monospace !important;
    font-size: 20px !important;
    color: var(--white) !important;
}
[data-testid="stSidebar"] [data-testid="stMetricLabel"] {
    font-size: 9px !important;
    letter-spacing: 1px !important;
    text-transform: uppercase !important;
    color: var(--muted) !important;
}

/* Expander nativo — estilo sidebar */
[data-testid="stSidebar"] [data-testid="stExpander"] {
    background: transparent !important;
    border: 1px solid var(--border) !important;
    border-radius: 8px !important;
    margin: 0 16px !important;
}
[data-testid="stSidebar"] [data-testid="stExpander"]:hover {
    border-color: var(--accent) !important;
}
[data-testid="stSidebar"] [data-testid="stExpanderToggleIcon"] { color: var(--muted) !important; }
[data-testid="stSidebar"] summary {
    font-size: 11px !important;
    color: #64748B !important;
    letter-spacing: 0.3px !important;
    padding: 9px 12px !important;
}
[data-testid="stSidebar"] [data-testid="stExpanderDetails"] {
    padding: 0 12px 10px !important;
    background: var(--card) !important;
    border-radius: 0 0 8px 8px !important;
}

/* Footer sidebar */
.sb-footer {
    padding: 12px 16px;
    border-top: 1px solid var(--border);
    margin-top: 16px;
}
.sb-footer-row { display: flex; justify-content: space-between; margin-bottom: 3px; }
.fk { font-size: 9px; color: #374151 !important; letter-spacing: 0.8px; text-transform: uppercase; }
.fv { font-family: 'Space Mono', monospace !important; font-size: 9px; color: #374151 !important; }

/* ---- Tabs ---- */
[data-testid="stTabs"] [role="tablist"] {
    border-bottom: 1px solid var(--border) !important; gap: 0 !important;
}
[data-testid="stTabs"] button {
    font-family: 'Space Mono', monospace !important;
    font-size: 11px !important; letter-spacing: 1.5px !important;
    text-transform: uppercase !important;
    color: var(--muted) !important;
    padding: 12px 24px !important;
    border-radius: 0 !important;
    background: transparent !important; border: none !important;
}
[data-testid="stTabs"] button[aria-selected="true"] {
    color: var(--cyan) !important;
    border-bottom: 2px solid var(--cyan) !important;
}
[data-testid="stTabsContent"] { background: transparent !important; padding-top: 20px !important; }

/* ---- Botones ---- */
[data-testid="stButton"] > button {
    background: linear-gradient(135deg, var(--accent), #4F46E5) !important;
    color: #fff !important; border: none !important;
    border-radius: 8px !important;
    font-family: 'Space Mono', monospace !important;
    font-size: 11px !important; letter-spacing: 1px !important;
    padding: 10px 18px !important; width: 100% !important;
    box-shadow: 0 4px 18px rgba(99,91,255,0.3) !important;
    transition: all .2s !important;
}
[data-testid="stButton"] > button:hover {
    transform: translateY(-1px) !important;
    box-shadow: 0 6px 26px rgba(99,91,255,0.5) !important;
}

/* Checkbox */
[data-testid="stCheckbox"] label { font-size: 12px !important; color: #64748B !important; }

/* Metrics */
[data-testid="metric-container"] {
    background: var(--card) !important;
    border: 1px solid var(--border) !important;
    border-radius: 10px !important; padding: 16px !important;
}
[data-testid="stMetricValue"] { font-family: 'Space Mono', monospace !important; color: var(--white) !important; }
[data-testid="stMetricLabel"] { font-size: 10px !important; letter-spacing: 1px !important; text-transform: uppercase !important; color: var(--muted) !important; }

/* Dataframe / expander main */
[data-testid="stExpander"] {
    background: var(--card) !important;
    border: 1px solid var(--border) !important;
    border-radius: 10px !important;
}
[data-testid="stDataFrame"] {
    border: 1px solid var(--border) !important;
    border-radius: 8px !important; overflow: hidden !important;
}
[data-testid="stAlert"] {
    background: var(--card) !important;
    border: 1px solid var(--border) !important;
    border-radius: 10px !important;
}

/* Footer pagina */
.dw-footer {
    text-align: center;
    font-family: 'Space Mono', monospace; font-size: 10px;
    letter-spacing: 1px; color: var(--muted);
    padding: 28px 0 10px;
    border-top: 1px solid var(--border);
    margin-top: 40px;
}

hr { border-color: var(--border) !important; margin: 14px 0 !important; }
::-webkit-scrollbar { width: 5px; height: 5px; }
::-webkit-scrollbar-track { background: var(--bg); }
::-webkit-scrollbar-thumb { background: var(--border); border-radius: 3px; }
</style>
""", unsafe_allow_html=True)

# ===== Boto3 =====
@st.cache_resource
def get_clients():
    dynamodb      = boto3.resource("dynamodb", region_name=REGION)
    lambda_client = boto3.client("lambda",    region_name=REGION)
    return dynamodb, lambda_client

@st.cache_data(ttl=10)
def fetch_states():
    dynamodb, _ = get_clients()
    table = dynamodb.Table(STATE_TABLE)
    items, last_key = [], None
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
        return pd.DataFrame(columns=["container_id","lat","lon","state","last_seen"])
    df = pd.DataFrame(items)
    for col in ("lat","lon","state","confidence","updates"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df

@st.cache_data(ttl=15)
def fetch_latest_plan():
    dynamodb, _ = get_clients()
    table = dynamodb.Table(ROUTES_TABLE)
    resp  = table.scan()
    items = resp.get("Items", [])
    if not items:
        return None
    items.sort(key=lambda x: x.get("created_at",""), reverse=True)
    plan = items[0]
    if isinstance(plan.get("routes"), str):
        plan["routes"] = json.loads(plan["routes"])
    return plan

def trigger_router():
    _, lambda_client = get_clients()
    lambda_client.invoke(
        FunctionName=ROUTER_FUNCTION,
        InvocationType="RequestResponse",
        Payload=json.dumps({"trigger":"manual_dashboard"}).encode(),
    )

# ===== DATOS =====
df   = fetch_states()
plan = fetch_latest_plan()

total    = len(df) if not df.empty else 0
critical = int((df["state"] >= 3).sum()) if not df.empty else 0
overflow = int((df["state"] == 4).sum()) if not df.empty else 0
medium   = int((df["state"] == 2).sum()) if not df.empty else 0
normal   = int((df["state"] <= 1).sum()) if not df.empty else 0
pct_crit = critical / max(1, total) * 100
plan_km  = f"{float(plan.get('total_distance_m',0))/1000:.1f}" if plan else "—"
plan_veh = str(plan.get("vehicles_used","—")) if plan else "—"
now_str  = datetime.now(timezone(timedelta(hours=-5))).strftime("%d %b %Y  %H:%M COT")

# ===== SIDEBAR =====
with st.sidebar:
    # EN VIVO pill
    st.markdown(f"""
    <div class="sb-live">
      <div class="sb-live-dot"></div>
      <span class="sb-live-txt">EN VIVO</span>
      <span class="sb-live-time">{total:,} contenedores</span>
    </div>
    <div class="sb-divider"></div>
    <span class="sb-sec-lbl">Acciones</span>
    """, unsafe_allow_html=True)

    # Boton recalcular
    if st.button("Recalcular rutas"):
        with st.spinner("Resolviendo D-VRP..."):
            try:
                trigger_router()
                st.success("Plan recalculado")
                st.cache_data.clear()
            except Exception as e:
                st.error(f"Error: {e}")

    auto_refresh = st.checkbox("Auto-refresh (60s)", value=True)

    # Diagnostico — 2 columnas nativas de Streamlit, sin expander
    st.markdown("""
    <div style="height:10px"></div>
    <div style="font-size:9px;font-weight:700;letter-spacing:2px;text-transform:uppercase;
                color:#374151;padding:0 0 8px 0">Diagnostico</div>
    """, unsafe_allow_html=True)

    ca, cb = st.columns(2)
    ca.metric("Desbordados", overflow)
    cb.metric("Criticos",    critical)
    cc, cd = st.columns(2)
    cc.metric("Medios",    medium)
    cd.metric("Normales",  normal)

    # Leyenda
    st.markdown("""
    <div class="sb-divider" style="margin-top:14px"></div>
    <span class="sb-sec-lbl">Estados</span>
    <div class="leg-list">
      <div class="leg-item"><div class="leg-pip" style="background:#4B5563"></div><span class="leg-name">0 &mdash; Vacio</span></div>
      <div class="leg-item"><div class="leg-pip" style="background:#10B981"></div><span class="leg-name">1 &mdash; Bajo</span></div>
      <div class="leg-item"><div class="leg-pip" style="background:#F59E0B"></div><span class="leg-name">2 &mdash; Medio</span></div>
      <div class="leg-item"><div class="leg-pip" style="background:#F97316"></div><span class="leg-name">3 &mdash; Alto</span></div>
      <div class="leg-item"><div class="leg-pip" style="background:#EF4444"></div><span class="leg-name">4 &mdash; Desbordado</span></div>
    </div>

    <div class="sb-divider" style="margin-top:14px"></div>
    <span class="sb-sec-lbl">Modelo ML</span>
    <div class="model-block">
      <div class="model-row"><span class="mk">Precision</span><span class="mv a">89.5%</span></div>
      <div class="model-row"><span class="mk">Latencia</span><span class="mv">46 ms</span></div>
      <div class="model-row"><span class="mk">Arquitectura</span><span class="mv">MobileNetV3</span></div>
    </div>

    <div class="sb-footer">
      <div class="sb-footer-row"><span class="fk">Tabla</span><span class="fv">demo-state</span></div>
      <div class="sb-footer-row"><span class="fk">Region</span><span class="fv">us-east-2</span></div>
    </div>
    """, unsafe_allow_html=True)

# ===== TOPBAR =====
st.markdown(f"""
<div class="dw-topbar">
  <div class="dw-brand">
    <div class="dw-icon">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none"
           stroke="#fff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 2L2 7l10 5 10-5-10-5z"/>
        <path d="M2 17l10 5 10-5"/>
        <path d="M2 12l10 5 10-5"/>
      </svg>
    </div>
    <div>
      <div class="dw-wordmark">DRONEWASTE</div>
      <div class="dw-tagline">Chapinero, Bogota &nbsp;&middot;&nbsp; TDSE ECI 2026 &nbsp;&middot;&nbsp; {now_str}</div>
    </div>
  </div>
  <div class="dw-badge"><div class="dw-dot"></div>EN VIVO</div>
</div>
""", unsafe_allow_html=True)

if df.empty:
    st.warning("Sin observaciones en DynamoDB. Verifica que el simulador este activo.")
    st.stop()

# ===== KPIs =====
st.markdown(f"""
<div class="kpi-row">
  <div class="kpi">
    <div class="kpi-bar" style="--bar-color:#00D4FF"></div>
    <div class="kpi-lbl">Contenedores</div>
    <div class="kpi-val">{total:,}</div>
    <div class="kpi-hint">monitoreados en tiempo real</div>
  </div>
  <div class="kpi">
    <div class="kpi-bar" style="--bar-color:#F97316"></div>
    <div class="kpi-lbl">Criticos &ge; 3</div>
    <div class="kpi-val">{critical}</div>
    <div class="kpi-hint {'bad' if pct_crit>15 else 'ok'}">{pct_crit:.1f}% del total</div>
  </div>
  <div class="kpi">
    <div class="kpi-bar" style="--bar-color:#EF4444"></div>
    <div class="kpi-lbl">Desbordados</div>
    <div class="kpi-val">{overflow}</div>
    <div class="kpi-hint {'bad' if overflow>10 else 'ok'}">estado 4 — prioridad maxima</div>
  </div>
  <div class="kpi">
    <div class="kpi-bar" style="--bar-color:#635BFF"></div>
    <div class="kpi-lbl">Plan Vigente</div>
    <div class="kpi-val">{plan_veh}<sub>veh</sub></div>
    <div class="kpi-hint">{plan_km} km recorrido</div>
  </div>
  <div class="kpi">
    <div class="kpi-bar" style="--bar-color:#10B981"></div>
    <div class="kpi-lbl">Reduccion Proy.</div>
    <div class="kpi-val">34<sub>%</sub></div>
    <div class="kpi-hint ok">vs. ruta tradicional</div>
  </div>
</div>
""", unsafe_allow_html=True)

# ===== TABS =====
tab_map, tab_routes, tab_analytics = st.tabs(["MAPA", "RUTAS", "ANALITICA"])

# --- MAPA ---
with tab_map:
    clat = df["lat"].mean()
    clon = df["lon"].mean()

    fmap = folium.Map(location=[clat, clon], zoom_start=14, tiles="CartoDB.DarkMatter")
    cluster = MarkerCluster(disable_clustering_at_zoom=15).add_to(fmap)

    for _, row in df.iterrows():
        s     = int(row["state"])
        color = STATE_COLORS.get(s, "#fff")
        folium.CircleMarker(
            location=[row["lat"], row["lon"]],
            radius=5 if s < 3 else 8,
            color=color, fill=True, fillColor=color,
            fillOpacity=0.85, weight=1.5,
            popup=folium.Popup(
                f"<div style='font-family:monospace;font-size:12px;"
                f"background:#0F1623;color:#CBD5E1;padding:8px;border-radius:6px'>"
                f"<b>{row['container_id']}</b><br>"
                f"Estado: <b style='color:{color}'>{s} — {STATE_LABELS[s]}</b><br>"
                f"Ultima obs: {row.get('last_seen','N/A')}<br>"
                f"Confianza: {float(row.get('confidence',0)):.2%}</div>",
                max_width=240,
            ),
        ).add_to(cluster)

    if plan and plan.get("routes"):
        RCOLS = ["#635BFF","#00D4FF","#10B981","#F59E0B",
                 "#EF4444","#EC4899","#3B82F6","#F97316"]
        for i, route in enumerate(plan["routes"]):
            coords = [[float(s["lat"]), float(s["lon"])] for s in route["stops"]]
            folium.PolyLine(
                coords, color=RCOLS[i % len(RCOLS)],
                weight=3, opacity=0.85,
                tooltip=f"Vehiculo {route['vehicle_id']} · "
                        f"{float(route['distance_m'])/1000:.1f} km · {int(route['load_l'])} L"
            ).add_to(fmap)

    st_folium(fmap, width=None, height=560, returned_objects=[])

# --- RUTAS ---
with tab_routes:
    if not plan:
        st.info("Sin plan de rutas. Presiona Recalcular rutas en la barra lateral.")
    else:
        pid     = plan.get("route_id","—")
        created = plan.get("created_at","—")
        solve_s = plan.get("solve_seconds","—")

        st.markdown(f"""
        <div style="background:var(--card);border:1px solid var(--border);
                    border-radius:12px;padding:18px 22px;margin-bottom:20px">
          <div style="font-family:'Space Mono',monospace;font-size:10px;
                      color:#4B5563;letter-spacing:1.5px;text-transform:uppercase;margin-bottom:6px">
            Plan activo
          </div>
          <div style="font-size:15px;color:#F1F5F9;font-weight:600">{pid}</div>
          <div style="font-size:12px;color:#4B5563;margin-top:4px">
            Generado: {created} &nbsp;&middot;&nbsp; Solucion: {solve_s}s
          </div>
        </div>
        """, unsafe_allow_html=True)

        r1, r2, r3, r4 = st.columns(4)
        r1.metric("Vehiculos",    plan.get("vehicles_used", 0))
        r2.metric("Contenedores", plan.get("containers_visited", 0))
        r3.metric("Distancia",    f"{float(plan.get('total_distance_m',0))/1000:.1f} km")
        r4.metric("Carga",        f"{int(plan.get('total_load_l',0)):,} L")

        for route in plan.get("routes", []):
            n_stops = len(route["stops"]) - 2
            dist_km = float(route["distance_m"]) / 1000
            load_l  = int(route["load_l"])
            vid     = route["vehicle_id"]
            stops_df = pd.DataFrame(route["stops"])

            st.markdown(f"""
            <div style="background:#141C2E;border:1px solid #1E2D45;border-radius:10px;
                        padding:12px 16px;margin-bottom:10px">
              <div style="display:flex;justify-content:space-between;align-items:center">
                <div>
                  <span style="font-family:'Space Mono',monospace;font-size:12px;
                               font-weight:700;color:#F1F5F9">Vehiculo {vid}</span>
                  <span style="font-size:11px;color:#4B5563;margin-left:12px">
                    {n_stops} paradas &nbsp;&middot;&nbsp; {dist_km:.2f} km &nbsp;&middot;&nbsp; {load_l:,} L
                  </span>
                </div>
              </div>
            </div>
            """, unsafe_allow_html=True)
            # Tabla de paradas en HTML oscuro
            cols_show = [c for c in ["container_id","lat","lon","state","demand_l"] if c in stops_df.columns]
            stops_df = stops_df[cols_show]

            header_cells = "".join(
                f"<th style='padding:8px 12px;font-size:9px;letter-spacing:1px;text-transform:uppercase;"
                f"color:#374151;font-weight:600;text-align:left;border-bottom:1px solid #1E2D45'>{c}</th>"
                for c in cols_show
            )

            rows_html = ""
            for _, r in stops_df.iterrows():
                cells = ""
                for c in cols_show:
                    val = r[c]
                    color = "#94A3B8"
                    if c == "container_id":
                        color = "#F1F5F9"
                        style = f"font-family:monospace;font-size:11px;font-weight:600;color:{color}"
                    elif c == "state" and val not in (None, "None") and str(val) != "nan":
                        sc = int(float(val))
                        dot_c = PLOT_COLORS.get(sc, "#635BFF")
                        cells += (f"<td style='padding:7px 12px'>"
                                  f"<span style='display:inline-flex;align-items:center;gap:6px;"
                                  f"font-size:11px;color:#64748B'>"
                                  f"<span style='width:7px;height:7px;border-radius:50%;"
                                  f"background:{dot_c};flex-shrink:0;display:inline-block'></span>"
                                  f"{STATE_LABELS.get(sc, str(sc))}</span></td>")
                        continue
                    elif c in ("lat","lon"):
                        style = "font-family:monospace;font-size:11px;color:#4B5563"
                        val = f"{float(val):.4f}" if str(val) not in ("None","nan") else "—"
                    elif c == "demand_l":
                        style = "font-family:monospace;font-size:11px;color:#94A3B8;text-align:right"
                        val = f"{int(float(val))} L" if str(val) not in ("None","nan") else "—"
                    else:
                        style = f"font-size:11px;color:{color}"
                    disp = str(val) if str(val) not in ("None","nan","<NA>") else "—"
                    cells += f"<td style='padding:7px 12px;{style}'>{disp}</td>"
                rows_html += f"<tr style='border-bottom:1px solid #1E2D45'>{cells}</tr>"

            st.markdown(f"""
            <div style="background:#141C2E;border:1px solid #1E2D45;border-radius:10px;
                        overflow:hidden;margin-bottom:14px">
              <table style="width:100%;border-collapse:collapse">
                <thead><tr>{header_cells}</tr></thead>
                <tbody>{rows_html}</tbody>
              </table>
            </div>
            """, unsafe_allow_html=True)

# --- ANALITICA ---
with tab_analytics:
    import plotly.graph_objects as go

    BG      = "#0F1623"
    CARD    = "#141C2E"
    BORDER  = "#1E2D45"
    MUTED   = "#4B5563"
    TEXT    = "#CBD5E1"
    PLOT_COLORS = {0:"#4B5563", 1:"#10B981", 2:"#F59E0B", 3:"#F97316", 4:"#EF4444"}

    def dark_layout(fig, title=""):
        fig.update_layout(
            title=dict(text=title, font=dict(family="Space Mono", size=13, color=TEXT), x=0),
            paper_bgcolor=CARD, plot_bgcolor=CARD,
            font=dict(family="DM Sans", color=TEXT, size=11),
            margin=dict(l=16, r=16, t=40, b=16),
            legend=dict(bgcolor=CARD, bordercolor=BORDER, borderwidth=1, font=dict(size=11, color=TEXT)),
            xaxis=dict(gridcolor=BORDER, zerolinecolor=BORDER, tickfont=dict(color=MUTED)),
            yaxis=dict(gridcolor=BORDER, zerolinecolor=BORDER, tickfont=dict(color=MUTED)),
        )
        return fig

    col_a, col_b = st.columns(2)
    sc = df["state"].value_counts().sort_index()

    with col_a:
        labels = [STATE_LABELS.get(int(s), str(s)) for s in sc.index]
        colors = [PLOT_COLORS.get(int(s), "#635BFF") for s in sc.index]
        fig_dona = go.Figure(go.Pie(
            labels=labels, values=sc.values, hole=0.62,
            marker=dict(colors=colors, line=dict(color=CARD, width=2)),
            textinfo="percent", textfont=dict(size=11, color=TEXT),
            hovertemplate="<b>%{label}</b><br>%{value} contenedores<extra></extra>",
        ))
        fig_dona.add_annotation(
            text=f"<b>{total:,}</b><br>total",
            x=0.5, y=0.5, showarrow=False,
            font=dict(size=16, color=TEXT, family="Space Mono"), align="center",
        )
        dark_layout(fig_dona, "Distribucion de estados")
        fig_dona.update_layout(showlegend=True, height=320,
                               legend=dict(orientation="v", x=1, y=0.5))
        st.plotly_chart(fig_dona, use_container_width=True)

    with col_b:
        fig_bar = go.Figure()
        for s in sorted(sc.index):
            lbl = STATE_LABELS.get(int(s), str(s))
            fig_bar.add_trace(go.Bar(
                y=[lbl], x=[sc[s]], orientation="h", name=lbl,
                marker=dict(color=PLOT_COLORS.get(int(s), "#635BFF"), line=dict(width=0)),
                hovertemplate=f"<b>{lbl}</b>: %{{x}}<extra></extra>",
            ))
        dark_layout(fig_bar, "Contenedores por estado")
        fig_bar.update_layout(height=320, showlegend=False,
                              yaxis=dict(gridcolor="rgba(0,0,0,0)"))
        st.plotly_chart(fig_bar, use_container_width=True)

    col_c, col_d = st.columns([1.2, 0.8])

    with col_c:
        if "updates" in df.columns:
            top20 = df.nlargest(20, "updates").sort_values("updates")
            colors_top = [PLOT_COLORS.get(int(s), "#635BFF") for s in top20["state"]]
            fig_top = go.Figure(go.Bar(
                x=top20["updates"], y=top20["container_id"], orientation="h",
                marker=dict(color=colors_top, line=dict(width=0)),
                hovertemplate="<b>%{y}</b><br>%{x} actualizaciones<extra></extra>",
            ))
            dark_layout(fig_top, "Top 20 contenedores activos")
            fig_top.update_layout(height=360, showlegend=False,
                                  yaxis=dict(tickfont=dict(size=9, color=MUTED)))
            st.plotly_chart(fig_top, use_container_width=True)

    with col_d:
        if "updates" in df.columns:
            top10 = df.nlargest(10, "updates")[["container_id","state","updates"]].copy()
            top10["estado"] = top10["state"].map(STATE_LABELS)
            top10 = top10[["container_id","estado","updates","state"]].reset_index(drop=True)

            rows_html = ""
            for _, r in top10.iterrows():
                dot_color = PLOT_COLORS.get(int(r["state"]), "#635BFF")
                rows_html += f"""
                <tr>
                  <td style="padding:7px 10px;font-size:11px;color:#94A3B8;font-family:monospace">{r["container_id"]}</td>
                  <td style="padding:7px 10px">
                    <span style="display:inline-flex;align-items:center;gap:6px;font-size:11px;color:#64748B">
                      <span style="width:7px;height:7px;border-radius:50%;background:{dot_color};flex-shrink:0;display:inline-block"></span>
                      {r["estado"]}
                    </span>
                  </td>
                  <td style="padding:7px 10px;font-family:monospace;font-size:12px;font-weight:700;color:#F1F5F9;text-align:right">{int(r["updates"])}</td>
                </tr>"""

            st.markdown(f"""
            <div style="background:#141C2E;border:1px solid #1E2D45;border-radius:10px;overflow:hidden">
              <div style="padding:12px 14px 10px;border-bottom:1px solid #1E2D45">
                <span style="font-family:'Space Mono',monospace;font-size:10px;
                             letter-spacing:1.5px;text-transform:uppercase;color:#4B5563">
                  Top 10 activos
                </span>
              </div>
              <table style="width:100%;border-collapse:collapse">
                <thead>
                  <tr style="border-bottom:1px solid #1E2D45">
                    <th style="padding:8px 10px;font-size:9px;letter-spacing:1px;text-transform:uppercase;color:#374151;font-weight:600;text-align:left">ID</th>
                    <th style="padding:8px 10px;font-size:9px;letter-spacing:1px;text-transform:uppercase;color:#374151;font-weight:600;text-align:left">Estado</th>
                    <th style="padding:8px 10px;font-size:9px;letter-spacing:1px;text-transform:uppercase;color:#374151;font-weight:600;text-align:right">Updates</th>
                  </tr>
                </thead>
                <tbody>{rows_html}</tbody>
              </table>
            </div>
            """, unsafe_allow_html=True)

# ===== FOOTER =====
st.markdown("""
<div class="dw-footer">
    DRONEWASTE MVP &nbsp;&middot;&nbsp; ECI TDSE 2026 &nbsp;&middot;&nbsp;
    AWS us-east-2 &nbsp;&middot;&nbsp; IoT Core — Lambda — DynamoDB
</div>
""", unsafe_allow_html=True)

if auto_refresh:
    import time
    time.sleep(60)
    st.rerun()

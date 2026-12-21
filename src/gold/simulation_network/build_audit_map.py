"""Crée une carte Folium locale des parcours, arrêts et projections de l'étape 3B."""
from pathlib import Path
import math
import pandas as pd
import folium
from shapely import from_wkt
from shapely.geometry import LineString

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'data/gold/simulation_network'
REPORT=ROOT/'reports/simulation_network/simulation_network_map.html'
COLORS={'T1':'#d83136','T2':'#e4a325','T3':'#2088c9','T4':'#7c4db5'}


def generate():
    paths=pd.read_parquet(OUT/'direction_paths.parquet').to_dict('records')
    stops=pd.read_parquet(OUT/'projected_stops.parquet').to_dict('records')
    if not paths: raise ValueError('Aucun parcours')
    m=folium.Map(location=[33.57,-7.62],zoom_start=12,tiles='OpenStreetMap',control_scale=True)
    groups={}
    for row in paths:
        rid=str(row['osm_relation_id']);line=row['line_id']
        layer=folium.FeatureGroup(name=f"{line} / {row['direction']} / {rid}",show=(line=='T2'))
        groups[rid]=layer
        geom=from_wkt(row['geometry_wkt'])
        pieces=[geom] if isinstance(geom,LineString) else list(geom.geoms)
        for piece in pieces:
            folium.PolyLine([(lat,lon) for lon,lat in piece.coords],color=COLORS.get(line,'#444'),weight=4,
                            tooltip=f"{line} relation {rid} statut={row['geometry_status']}").add_to(layer)
        layer.add_to(m)
    for stop in stops:
        rid=str(stop['osm_relation_id']);layer=groups.get(rid)
        if layer is None:continue
        try:
            lat=float(stop['latitude']);lon=float(stop['longitude'])
            plat=float(stop['projected_latitude']);plon=float(stop['projected_longitude'])
        except (TypeError,ValueError):continue
        if not all(math.isfinite(v) for v in (lat,lon,plat,plon)):continue
        valid=stop['validation_status']=='VALID'
        label=f"{stop.get('osm_station_name','')} | seq {stop['direction_sequence']} | chaînage {stop['projected_distance_m']} m | écart {stop['offset_from_route_m']} m | {stop['validation_status']}"
        folium.CircleMarker([lat,lon],radius=3,color='#888',fill=True,tooltip=f"OSM original : {label}").add_to(layer)
        folium.CircleMarker([plat,plon],radius=5,color='#258e68' if valid else '#e05b39',fill=True,
                            tooltip=f"Projection : {label}").add_to(layer)
        folium.PolyLine([[lat,lon],[plat,plon]],weight=1,color='#999',dash_array='3,3').add_to(layer)
    folium.LayerControl(collapsed=False).add_to(m)
    REPORT.parent.mkdir(parents=True,exist_ok=True)
    m.save(str(REPORT))
    print(REPORT)

if __name__=='__main__':generate()

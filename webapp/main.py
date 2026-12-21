"""CasaTram AI : API REST et carte légère, lecture seule sur PostGIS."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .utils import feature_collection, station_feature, vehicle_feature
from .station_names import load_station_names, display_station

STATIC_DIR = Path(__file__).resolve().parent / 'static'


@asynccontextmanager
async def lifespan(app: FastAPI):
    conninfo = make_conninfo(
        '', host=os.environ['DB_HOST'],
        port=os.getenv('DB_PORT', '5432'),
        dbname=os.environ['DB_NAME'], user=os.environ['DB_USER'],
        password=os.environ['DB_PASSWORD'],
    )
    pool = ConnectionPool(
        conninfo=conninfo, min_size=1, max_size=4,
        kwargs={'row_factory': dict_row}, open=False,
    )
    pool.open(wait=True)
    app.state.pool = pool
    app.state.station_names = load_station_names(
        os.getenv('STATION_NAMES_CSV', '/app/webapp/data/reference_stations.csv'))
    try:
        yield
    finally:
        pool.close()


app = FastAPI(title='CasaTram AI — API Live', version='0.1.0', lifespan=lifespan)
app.mount('/static', StaticFiles(directory=STATIC_DIR), name='static')


@app.get('/', include_in_schema=False)
def home():
    return FileResponse(STATIC_DIR / 'index.html')


@app.get('/health')
def health(request: Request):
    try:
        with request.app.state.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT 1 AS ok')
                cur.fetchone()
        return {'service': 'casatram-web', 'database': 'ok'}
    except Exception as exc:
        raise HTTPException(503, detail='PostGIS indisponible') from exc


def selected_network(cur) -> str | None:
    """Choisit la version Gold qui correspond le mieux aux relations du flux live."""
    cur.execute('''
        SELECT r.network_sha256
        FROM tram.routes AS r
        LEFT JOIN (SELECT DISTINCT osm_relation_id FROM gps_live.latest_positions) p
          ON p.osm_relation_id = r.osm_relation_id
        LEFT JOIN (
            SELECT network_sha256, MAX(completed_at) AS last_completed
            FROM tram.simulation_runs
            WHERE status='COMPLETE'
            GROUP BY network_sha256
        ) s ON s.network_sha256 = r.network_sha256
        GROUP BY r.network_sha256, s.last_completed
        ORDER BY COUNT(p.osm_relation_id) DESC,
                 s.last_completed DESC NULLS LAST,
                 COUNT(*) DESC, r.network_sha256
        LIMIT 1
    ''')
    row = cur.fetchone()
    return row['network_sha256'] if row else None


@app.get('/api/vehicles')
def vehicles(request: Request):
    # Utilise le chainage de la simulation et la direction active, pas un GPS devine.
    try:
        with request.app.state.pool.connection() as conn:
            with conn.cursor() as cur:
                network = selected_network(cur)
                if not network:
                    return feature_collection([])
                cur.execute('''
                    SELECT p.vehicle_id, p.session_id, p.trip_id, p.line_id,
                           p.osm_relation_id, p.observed_at, p.observed_longitude,
                           p.observed_latitude, p.speed_kmh, p.status,
                           p.distance_along_m, p.next_direction_sequence,
                           nextst.osm_node_id AS next_station_node_id,
                           nextst.direction_sequence AS next_station_sequence,
                           prevst.osm_node_id AS previous_station_node_id,
                           prevst.direction_sequence AS previous_station_sequence,
                           curst.osm_node_id AS osm_node_id,
                           curst.direction_sequence AS direction_sequence,
                           CASE WHEN p.status IN ('DWELLING', 'TURNAROUND')
                                        AND p.distance_along_m IS NOT NULL
                                        AND ABS(curst.projected_distance_m - p.distance_along_m) <= 2
                                THEN 0.0::float8 ELSE NULL::float8 END AS distance_station_m,
                           CASE WHEN p.distance_along_m IS NOT NULL
                                  AND nextst.projected_distance_m >= p.distance_along_m - 2
                                THEN GREATEST(0, nextst.projected_distance_m - p.distance_along_m)
                                ELSE NULL END AS distance_to_next_m
                    FROM gps_live.latest_positions p
                    LEFT JOIN tram.stations nextst
                      ON nextst.network_sha256=%s
                     AND nextst.osm_relation_id=p.osm_relation_id
                     AND nextst.direction_sequence=p.next_direction_sequence
                     AND nextst.osm_node_id=p.next_osm_node_id
                    LEFT JOIN LATERAL (
                      SELECT s.osm_node_id, s.direction_sequence
                      FROM tram.stations s
                      WHERE s.network_sha256=%s
                        AND s.osm_relation_id=p.osm_relation_id
                        AND p.distance_along_m IS NOT NULL
                        AND s.projected_distance_m < p.distance_along_m - 0.5
                      ORDER BY s.projected_distance_m DESC LIMIT 1
                    ) prevst ON TRUE
                    LEFT JOIN LATERAL (
                      SELECT s.osm_node_id, s.direction_sequence, s.projected_distance_m
                      FROM tram.stations s
                      WHERE s.network_sha256=%s
                        AND s.osm_relation_id=p.osm_relation_id
                        AND p.distance_along_m IS NOT NULL
                      ORDER BY ABS(s.projected_distance_m - p.distance_along_m) ASC LIMIT 1
                    ) curst ON TRUE
                    ORDER BY p.vehicle_id
                ''', (network, network, network))
                rows = cur.fetchall()
        names = request.app.state.station_names
        for r in rows:
            line, relation = r['line_id'], r['osm_relation_id']
            r['next_station_display'] = display_station(
                names, line, relation, r.get('next_station_node_id'),
                r.get('next_station_sequence'))
            r['previous_station_display'] = display_station(
                names, line, relation, r.get('previous_station_node_id'),
                r.get('previous_station_sequence'))
            r['current_station_display'] = display_station(
                names, line, relation, r.get('osm_node_id'),
                r.get('direction_sequence'))
        now = datetime.now(timezone.utc)
        stale_seconds = max(5, int(os.getenv('GPS_STALE_SECONDS', '20')))
        return feature_collection([
            vehicle_feature(r, now=now, stale_seconds=stale_seconds) for r in rows
        ])
    except Exception as exc:
        raise HTTPException(503, detail='Lecture de progression impossible') from exc


@app.get('/api/station-events')
def station_events(request: Request, vehicle_id: str, limit: int = Query(default=30, ge=1, le=100)):
    # Derniers passages simules, pour debug et futur etiquetage ETA.
    try:
        with request.app.state.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute('''
                    SELECT event_id, session_id, trip_id, vehicle_id, line_id,
                           osm_relation_id, direction_sequence, osm_node_id,
                           event_type, occurred_at, distance_along_m
                    FROM gps_live.station_events
                    WHERE vehicle_id=%s
                    ORDER BY occurred_at DESC, event_id DESC
                    LIMIT %s
                ''', (vehicle_id, limit))
                rows = cur.fetchall()
        names = request.app.state.station_names
        return [{
            **{k: str(v) if k in ('event_id', 'session_id') else v
               for k, v in r.items() if k != 'occurred_at'},
            'occurred_at': r['occurred_at'].isoformat(),
            'station_display': display_station(names, r['line_id'], r['osm_relation_id'],
                                               r['osm_node_id'], r['direction_sequence']),
            'source': 'simulated',
        } for r in rows]
    except Exception as exc:
        raise HTTPException(503, detail='Lecture des passages impossible') from exc


@app.get('/api/routes')
def routes(request: Request):
    try:
        with request.app.state.pool.connection() as conn:
            with conn.cursor() as cur:
                network = selected_network(cur)
                if not network:
                    return feature_collection([])
                cur.execute('''
                    SELECT osm_relation_id, line_id, ST_AsGeoJSON(geom) AS geojson
                    FROM tram.routes
                    WHERE network_sha256=%s
                    ORDER BY line_id, osm_relation_id
                ''', (network,))
                rows = cur.fetchall()
        return feature_collection([
            {'type': 'Feature', 'geometry': json.loads(r['geojson']),
             'properties': {'line_id': r['line_id'], 'osm_relation_id': r['osm_relation_id']}}
            for r in rows
        ])
    except Exception as exc:
        raise HTTPException(503, detail='Lecture des parcours impossible') from exc


@app.get('/api/stations')
def stations(request: Request):
    try:
        with request.app.state.pool.connection() as conn:
            with conn.cursor() as cur:
                network = selected_network(cur)
                if not network:
                    return feature_collection([])
                cur.execute('''
                    SELECT s.osm_relation_id, s.osm_node_id, s.direction_sequence,
                           s.longitude, s.latitude, r.line_id
                    FROM tram.stations s JOIN tram.routes r
                      ON s.network_sha256=r.network_sha256
                     AND s.osm_relation_id=r.osm_relation_id
                    WHERE s.network_sha256=%s
                    ORDER BY r.line_id, s.osm_relation_id, s.direction_sequence
                ''', (network,))
                rows = cur.fetchall()
        names = request.app.state.station_names
        for r in rows:
            r['station_display'] = display_station(names, r['line_id'], r['osm_relation_id'],
                                                    r['osm_node_id'], r['direction_sequence'])
        return feature_collection([station_feature(r) for r in rows])
    except Exception as exc:
        raise HTTPException(503, detail='Lecture des stations impossible') from exc

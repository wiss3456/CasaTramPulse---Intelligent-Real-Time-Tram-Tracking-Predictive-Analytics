
"""Contrôle qualité approfondi des données OSM de CasaTram AI.

Les Parquet Silver et les sources Bronze sont lus sans modification.
DuckDB conserve les tables analytiques, les anomalies et l'historique.
Pandas profile les données ; DuckDB contrôle les relations ; GeoPandas,
Shapely et PyProj réalisent les contrôles spatiaux.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

try:
    import geopandas as gpd
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union
    GEO_AVAILABLE = True
    GEO_IMPORT_ERROR = ""
except ImportError as exc:
    GEO_AVAILABLE = False
    GEO_IMPORT_ERROR = str(exc)


# ================================================================
# 1. CONFIGURATION
# ================================================================

ROOT = Path(__file__).resolve().parents[2]

SILVER_DIR = ROOT / "data" / "silver" / "osm"
BRONZE_DIR = ROOT / "data" / "bronze"

DB_FILE = ROOT / "data" / "quality" / "osm_quality.duckdb"

REPORT_DIR = ROOT / "reports" / "quality"
ISSUES_CSV = REPORT_DIR / "osm_quality_issues.csv"
REPORT_MD = REPORT_DIR / "osm_quality_report.md"

SOURCE_TABLES = {
    "osm_nodes_quality": "osm_nodes.parquet",
    "osm_routes_quality": "osm_routes.parquet",
    "osm_line_stops_quality": "osm_line_stops.parquet",
    "osm_route_geometry_quality": "osm_route_geometry.parquet",
}

EXPECTED_LINES = ("T1", "T2", "T3", "T4")

# Casablanca : projection métrique UTM 29 Nord.
METRIC_CRS = "EPSG:32629"

# Seuils de dépistage : ils ne constituent pas des vérités métier.
MAX_CONSECUTIVE_GEOMETRY_JUMP_M = 500.0
MAX_STOP_TO_ROUTE_DISTANCE_M = 100.0
MAX_CONSECUTIVE_STOPS_DISTANCE_M = 1500.0

CASABLANCA_BBOX = {
    "min_lon": -8.0,
    "max_lon": -7.0,
    "min_lat": 33.0,
    "max_lat": 34.0,
}

REQUIRED_COLUMNS = {
    "osm_nodes_quality": {
        "osm_node_id", "latitude", "longitude"
    },
    "osm_routes_quality": {
        "osm_relation_id", "line_id"
    },
    "osm_line_stops_quality": {
        "osm_relation_id", "line_id", "osm_member_sequence",
        "stop_sequence_extracted", "osm_node_id",
        "station_name_osm", "latitude", "longitude"
    },
    "osm_route_geometry_quality": {
        "osm_relation_id", "line_id", "osm_member_sequence",
        "osm_way_id", "point_sequence", "latitude", "longitude"
    },
}

ISSUE_COLUMNS = [
    "issue_id", "run_id", "detected_at_utc", "severity",
    "category", "issue_type", "source_table", "line_id",
    "osm_element_id", "station_name", "issue_description",
    "current_value", "status", "detection_tool", "dedupe_key",
]


# ================================================================
# 2. UTILITAIRES
# ================================================================

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def json_value(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()

    return json.dumps(
        value,
        ensure_ascii=False,
        default=str,
        sort_keys=True,
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()

    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def normalize_id(value: Any) -> str | None:
    """Normalise les identifiants OSM pour les jointures."""

    if pd.isna(value):
        return None

    try:
        numeric = float(value)

        if math.isfinite(numeric) and numeric.is_integer():
            return str(int(numeric))

    except (TypeError, ValueError):
        pass

    return str(value).strip()


def make_issue(
    run_id: str,
    *,
    severity: str,
    category: str,
    issue_type: str,
    source_table: str,
    description: str,
    line_id: Any = "",
    element_id: Any = "",
    station_name: Any = "",
    current_value: Any = "",
    tool: str = "Python",
) -> dict[str, Any]:

    issue = {
        "issue_id": "",
        "run_id": run_id,
        "detected_at_utc": utc_now(),
        "severity": severity,
        "category": category,
        "issue_type": issue_type,
        "source_table": source_table,
        "line_id": "" if line_id is None else str(line_id),
        "osm_element_id": "" if element_id is None else str(element_id),
        "station_name": "" if station_name is None else str(station_name),
        "issue_description": description,
        "current_value": "" if current_value is None else json_value(current_value),
        "status": (
            "pending_manual_review"
            if severity in ("Low", "Medium")
            else "detected"
        ),
        "detection_tool": tool,
    }

    key_fields = (
        "category",
        "issue_type",
        "source_table",
        "line_id",
        "osm_element_id",
        "station_name",
        "current_value",
    )

    raw_key = "|".join(
        str(issue.get(key) or "") for key in key_fields
    )

    issue["dedupe_key"] = hashlib.sha256(
        raw_key.encode("utf-8")
    ).hexdigest()

    issue["issue_id"] = hashlib.sha256(
        f"{run_id}|{issue['dedupe_key']}".encode("utf-8")
    ).hexdigest()

    return issue


# ================================================================
# 3. REGISTRE DUCKDB
# ================================================================

def create_registry_tables(con: duckdb.DuckDBPyConnection) -> None:

    con.execute("""
        CREATE TABLE IF NOT EXISTS osm_quality_runs (
            run_id VARCHAR PRIMARY KEY,
            started_at_utc TIMESTAMPTZ NOT NULL,
            finished_at_utc TIMESTAMPTZ NOT NULL,
            run_status VARCHAR NOT NULL,
            nodes_rows BIGINT NOT NULL,
            routes_rows BIGINT NOT NULL,
            line_stops_rows BIGINT NOT NULL,
            route_geometry_rows BIGINT NOT NULL,
            issues_total BIGINT NOT NULL,
            critical_count BIGINT NOT NULL,
            high_count BIGINT NOT NULL,
            medium_count BIGINT NOT NULL,
            low_count BIGINT NOT NULL,
            sql_queries_executed BIGINT NOT NULL,
            summary_json JSON NOT NULL
        )
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS osm_quality_issues (
            issue_id VARCHAR PRIMARY KEY,
            run_id VARCHAR NOT NULL,
            detected_at_utc TIMESTAMPTZ NOT NULL,
            severity VARCHAR NOT NULL,
            category VARCHAR NOT NULL,
            issue_type VARCHAR NOT NULL,
            source_table VARCHAR NOT NULL,
            line_id VARCHAR,
            osm_element_id VARCHAR,
            station_name VARCHAR,
            issue_description VARCHAR NOT NULL,
            current_value VARCHAR,
            status VARCHAR NOT NULL,
            detection_tool VARCHAR NOT NULL,
            dedupe_key VARCHAR NOT NULL,
            UNIQUE(run_id, dedupe_key)
        )
    """)


# ================================================================
# 4. CHARGEMENT DES PARQUET SILVER
# ================================================================

def load_parquet_tables(
    con: duckdb.DuckDBPyConnection,
) -> tuple[dict[str, dict[str, Any]], dict[str, pd.DataFrame]]:

    observed = {}
    frames = {}

    for table, filename in SOURCE_TABLES.items():

        path = SILVER_DIR / filename

        if not path.is_file():
            raise FileNotFoundError(
                f"Parquet Silver absent : {path}"
            )

        frame = pd.read_parquet(path)

        frames[table] = frame

        con.register("_incoming_parquet_frame", frame)

        con.execute(
            f'CREATE OR REPLACE TABLE "{table}" '
            "AS SELECT * FROM _incoming_parquet_frame"
        )

        con.unregister("_incoming_parquet_frame")

        schema = {
            str(row[0]): str(row[1])
            for row in con.execute(
                f'DESCRIBE "{table}"'
            ).fetchall()
        }

        observed[table] = {
            "filename": filename,
            "columns": schema,
            "row_count": int(len(frame)),
            "dtypes": {
                str(k): str(v)
                for k, v in frame.dtypes.items()
            },
        }

    return observed, frames


# ================================================================
# 5. CONTROLES SQL
# ================================================================

def run_sql_checks(
    con: duckdb.DuckDBPyConnection,
    observed: dict[str, dict[str, Any]],
    run_id: str,
) -> tuple[list[dict[str, Any]], int]:

    issues = []
    query_count = 0

    def check(
        table: str,
        sql: str,
        severity: str,
        category: str,
        issue_type: str,
        description: str,
    ) -> None:

        nonlocal query_count
        query_count += 1

        try:
            rows = con.execute(sql).fetchall()

        except Exception as exc:

            issues.append(make_issue(
                run_id,
                severity="Critical",
                category="sql_execution",
                issue_type=f"sql_check_failed_{issue_type}",
                source_table=table,
                description=f"Échec de la requête SQL : {exc}",
                tool="DuckDB SQL",
            ))

            return

        for row in rows:

            line, element, name, value = (
                list(row) + ["", "", "", ""]
            )[:4]

            issues.append(make_issue(
                run_id,
                severity=severity,
                category=category,
                issue_type=issue_type,
                source_table=table,
                description=description,
                line_id=line,
                element_id=element,
                station_name=name,
                current_value=value,
                tool="DuckDB SQL",
            ))

    # Vérification des schémas et tables vides.
    for table, required in REQUIRED_COLUMNS.items():

        missing = required - set(observed[table]["columns"])

        for column in sorted(missing):

            issues.append(make_issue(
                run_id,
                severity="Critical",
                category="structure",
                issue_type="required_column_missing",
                source_table=table,
                description=f"Colonne obligatoire absente : {column}.",
                current_value=column,
                tool="Pandas schema inspection",
            ))

        check(
            table,
            f"SELECT '', '', '', COUNT(*) FROM {table} HAVING COUNT(*)=0",
            "Critical",
            "completeness",
            "empty_table",
            f"La table {table} est vide.",
        )

    checks = [

        ("osm_nodes_quality", """
            SELECT '', CAST(osm_node_id AS VARCHAR), '', COUNT(*)
            FROM osm_nodes_quality
            GROUP BY osm_node_id
            HAVING osm_node_id IS NULL OR COUNT(*)>1
        """, "High", "identifiers", "invalid_or_duplicate_node_id",
         "Identifiant de nœud nul ou dupliqué."),

        ("osm_routes_quality", """
            SELECT '', CAST(osm_relation_id AS VARCHAR), '', COUNT(*)
            FROM osm_routes_quality
            GROUP BY osm_relation_id
            HAVING osm_relation_id IS NULL OR COUNT(*)>1
        """, "High", "identifiers", "invalid_or_duplicate_relation_id",
         "Identifiant de relation nul ou dupliqué."),

        ("osm_routes_quality", """
            SELECT line_id, CAST(osm_relation_id AS VARCHAR), '',
                   route_name_osm
            FROM osm_routes_quality
            WHERE line_id IS NULL
               OR line_id NOT IN ('T1','T2','T3','T4')
        """, "Medium", "line_ids", "unexpected_line_id",
         "Valeur line_id absente ou inattendue."),

        ("osm_routes_quality", """
            WITH e(line_id) AS (
                VALUES ('T1'),('T2'),('T3'),('T4')
            )
            SELECT e.line_id, '', '', 'route_count=0'
            FROM e
            LEFT JOIN osm_routes_quality r USING(line_id)
            GROUP BY e.line_id
            HAVING COUNT(r.osm_relation_id)=0
        """, "High", "line_coverage", "expected_line_without_route",
         "Aucune relation extraite pour cette ligne."),

        ("osm_line_stops_quality", """
            SELECT line_id, CAST(osm_node_id AS VARCHAR),
                   station_name_osm, osm_relation_id
            FROM osm_line_stops_quality
            WHERE osm_relation_id IS NULL OR osm_node_id IS NULL
        """, "High", "identifiers", "null_stop_identifiers",
         "Arrêt avec identifiant relation ou nœud manquant."),

        ("osm_line_stops_quality", """
            SELECT line_id, CAST(osm_relation_id AS VARCHAR), '',
                   COUNT(*)
            FROM osm_line_stops_quality
            GROUP BY line_id, osm_relation_id, osm_member_sequence
            HAVING COUNT(*)>1
        """, "High", "duplicates", "duplicate_stop_member_sequence",
         "Séquence de membre répétée dans une relation."),

        ("osm_line_stops_quality", """
            SELECT s.line_id, CAST(s.osm_node_id AS VARCHAR),
                   s.station_name_osm, s.osm_relation_id
            FROM osm_line_stops_quality s
            LEFT JOIN osm_routes_quality r USING(osm_relation_id)
            WHERE r.osm_relation_id IS NULL
        """, "High", "relationships", "stop_relation_orphan",
         "Arrêt associé à une relation absente."),

        ("osm_line_stops_quality", """
            SELECT s.line_id, CAST(s.osm_node_id AS VARCHAR),
                   s.station_name_osm, s.osm_relation_id
            FROM osm_line_stops_quality s
            LEFT JOIN osm_nodes_quality n USING(osm_node_id)
            WHERE n.osm_node_id IS NULL
        """, "High", "relationships", "stop_node_orphan",
         "Nœud d'arrêt absent de osm_nodes."),

        ("osm_line_stops_quality", """
            SELECT line_id, CAST(osm_node_id AS VARCHAR),
                   station_name_osm, osm_relation_id
            FROM osm_line_stops_quality
            WHERE station_name_osm IS NULL
               OR length(trim(station_name_osm))=0
        """, "Low", "completeness", "empty_station_name",
         "Nom de station OSM absent."),

        ("osm_line_stops_quality", """
            SELECT line_id, CAST(osm_relation_id AS VARCHAR), '',
                json_object(
                    'count',COUNT(*),
                    'min',MIN(stop_sequence_extracted),
                    'max',MAX(stop_sequence_extracted),
                    'distinct',COUNT(DISTINCT stop_sequence_extracted)
                )
            FROM osm_line_stops_quality
            GROUP BY line_id,osm_relation_id
            HAVING MIN(stop_sequence_extracted)<>0
                OR MAX(stop_sequence_extracted)<>COUNT(*)-1
                OR COUNT(DISTINCT stop_sequence_extracted)<>COUNT(*)
        """, "High", "sequences", "stop_sequence_not_contiguous",
         "Séquence d'arrêts discontinue ou répétée."),

        ("osm_line_stops_quality", """
            SELECT s.line_id, CAST(s.osm_node_id AS VARCHAR),
                   s.station_name_osm,
                   json_object(
                       'stop_line',s.line_id,
                       'route_line',r.line_id
                   )
            FROM osm_line_stops_quality s
            JOIN osm_routes_quality r USING(osm_relation_id)
            WHERE s.line_id IS DISTINCT FROM r.line_id
        """, "Medium", "relationships", "stop_line_relation_mismatch",
         "Le line_id de l'arrêt diffère de celui de sa relation."),

        ("osm_line_stops_quality", """
            SELECT r.line_id, CAST(r.osm_relation_id AS VARCHAR), '',
                   'stop_rows=0'
            FROM osm_routes_quality r
            LEFT JOIN osm_line_stops_quality s USING(osm_relation_id)
            GROUP BY r.line_id,r.osm_relation_id
            HAVING COUNT(s.osm_relation_id)=0
        """, "Medium", "completeness", "route_without_stops",
         "Relation sans arrêt associé."),

        ("osm_route_geometry_quality", """
            SELECT line_id, CAST(osm_way_id AS VARCHAR), '',
                   osm_relation_id
            FROM osm_route_geometry_quality
            WHERE osm_relation_id IS NULL OR osm_way_id IS NULL
        """, "High", "identifiers", "null_geometry_identifiers",
         "Point géométrique sans identifiant de relation ou de way."),

        ("osm_route_geometry_quality", """
            SELECT g.line_id, CAST(g.osm_way_id AS VARCHAR), '',
                   g.osm_relation_id
            FROM osm_route_geometry_quality g
            LEFT JOIN osm_routes_quality r USING(osm_relation_id)
            WHERE r.osm_relation_id IS NULL
        """, "High", "relationships", "geometry_relation_orphan",
         "Géométrie associée à une relation absente."),

        ("osm_route_geometry_quality", """
            SELECT g.line_id, CAST(g.osm_way_id AS VARCHAR), '',
                json_object(
                    'geometry_line',g.line_id,
                    'route_line',r.line_id
                )
            FROM osm_route_geometry_quality g
            JOIN osm_routes_quality r USING(osm_relation_id)
            WHERE g.line_id IS DISTINCT FROM r.line_id
        """, "Medium", "relationships", "geometry_line_relation_mismatch",
         "Le line_id de la géométrie diffère de celui de la relation."),

        ("osm_route_geometry_quality", """
            SELECT line_id, CAST(osm_way_id AS VARCHAR), '',
                json_object(
                    'relation_id',osm_relation_id,
                    'member_sequence',osm_member_sequence,
                    'point_sequence',point_sequence,
                    'count',COUNT(*)
                )
            FROM osm_route_geometry_quality
            GROUP BY line_id,osm_relation_id,
                     osm_member_sequence,point_sequence,osm_way_id
            HAVING COUNT(*)>1
        """, "High", "duplicates", "duplicate_geometry_point_key",
         "Clé de point géométrique répétée."),

        ("osm_route_geometry_quality", """
            SELECT line_id, CAST(osm_way_id AS VARCHAR), '',
                json_object(
                    'relation_id',osm_relation_id,
                    'member_sequence',osm_member_sequence,
                    'min',MIN(point_sequence),
                    'max',MAX(point_sequence),
                    'count',COUNT(*)
                )
            FROM osm_route_geometry_quality
            GROUP BY line_id,osm_relation_id,
                     osm_member_sequence,osm_way_id
            HAVING MIN(point_sequence)<>0
                OR MAX(point_sequence)<>COUNT(*)-1
                OR COUNT(DISTINCT point_sequence)<>COUNT(*)
        """, "High", "sequences", "geometry_point_sequence_not_contiguous",
         "Séquence des points d'un way discontinue."),

        ("osm_route_geometry_quality", """
            SELECT r.line_id, CAST(r.osm_relation_id AS VARCHAR), '',
                   'geometry_points=0'
            FROM osm_routes_quality r
            LEFT JOIN osm_route_geometry_quality g USING(osm_relation_id)
            GROUP BY r.line_id,r.osm_relation_id
            HAVING COUNT(g.osm_relation_id)=0
        """, "Medium", "completeness", "route_without_geometry",
         "Relation sans point géométrique."),

    ]

    for args in checks:
        check(*args)

    # Coordonnées numériques, finies et dans les bornes WGS84.
    for table in (
        "osm_nodes_quality",
        "osm_line_stops_quality",
        "osm_route_geometry_quality",
    ):

        line_expr = (
            "''" if table == "osm_nodes_quality"
            else "COALESCE(CAST(line_id AS VARCHAR),'')"
        )

        check(
            table,
            f"""
                SELECT {line_expr}, '', '',
                    json_object(
                        'latitude',latitude,
                        'longitude',longitude
                    )
                FROM {table}
                WHERE latitude IS NULL
                   OR longitude IS NULL
                   OR NOT isfinite(latitude)
                   OR NOT isfinite(longitude)
                   OR latitude NOT BETWEEN -90 AND 90
                   OR longitude NOT BETWEEN -180 AND 180
            """,
            "High",
            "coordinates",
            "invalid_coordinates",
            f"Coordonnées nulles, non finies ou hors limites dans {table}.",
        )

    return issues, query_count


# ================================================================
# 6. CONTROLES GEOGRAPHIQUES
# ================================================================

def add_geographic_issues(
    frames: dict[str, pd.DataFrame],
    run_id: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:

    issues = []

    stats = {
        "geo_available": GEO_AVAILABLE,
        "metric_crs": METRIC_CRS,
        "ways_reconstructed": 0,
        "valid_lines": 0,
        "invalid_or_short_ways": 0,
        "geometry_points": 0,
        "relations_with_geometry": 0,
        "stops_checked_against_route": 0,
        "stops_without_route_geometry": 0,
        "distance_calculation_failures": 0,
        "geometry_length_km": 0.0,
        "max_consecutive_jump_m": None,
        "max_stop_to_route_distance_m": None,
        "casablanca_bbox": CASABLANCA_BBOX,
    }

    if not GEO_AVAILABLE:

        issues.append(make_issue(
            run_id,
            severity="Medium",
            category="dependency",
            issue_type="geospatial_libraries_unavailable",
            source_table="osm_route_geometry_quality",
            description="Contrôles spatiaux non exécutés : dépendance géographique manquante.",
            current_value=GEO_IMPORT_ERROR,
            tool="Python import check",
        ))

        return issues, stats

    nodes = frames["osm_nodes_quality"].copy()
    stops = frames["osm_line_stops_quality"].copy()
    geom = frames["osm_route_geometry_quality"].copy()

    # ------------------------------------------------------------
    # Normalisation des identifiants et coordonnées
    # ------------------------------------------------------------

    for frame in (nodes, stops, geom):

        frame["latitude"] = pd.to_numeric(
            frame["latitude"], errors="coerce"
        )

        frame["longitude"] = pd.to_numeric(
            frame["longitude"], errors="coerce"
        )

    stops["_relation_key"] = (
        stops["osm_relation_id"].apply(normalize_id)
    )

    geom["_relation_key"] = (
        geom["osm_relation_id"].apply(normalize_id)
    )

    nodes["_node_key"] = (
        nodes["osm_node_id"].apply(normalize_id)
    )

    stops["_node_key"] = (
        stops["osm_node_id"].apply(normalize_id)
    )

    # ------------------------------------------------------------
    # Filtrage des coordonnées valides
    # ------------------------------------------------------------

    valid_geom = geom.dropna(subset=[
        "_relation_key",
        "osm_member_sequence",
        "osm_way_id",
        "point_sequence",
        "latitude",
        "longitude",
    ]).copy()

    valid_geom = valid_geom[
        valid_geom["latitude"].between(-90, 90)
        & valid_geom["longitude"].between(-180, 180)
    ].copy()

    stats["geometry_points"] = int(len(valid_geom))

    # ------------------------------------------------------------
    # Reconstruction de chaque way séparément
    # ------------------------------------------------------------

    way_records = []

    group_cols = [
        "_relation_key",
        "osm_member_sequence",
        "osm_way_id",
    ]

    for key, group in valid_geom.groupby(
        group_cols,
        dropna=False,
    ):

        group = group.sort_values("point_sequence")

        coords = list(zip(
            group["longitude"].astype(float),
            group["latitude"].astype(float),
        ))

        relation_key = key[0]
        member_sequence = key[1]
        way_id = key[2]

        line_id = str(group["line_id"].iloc[0])

        if len(coords) < 2:

            stats["invalid_or_short_ways"] += 1

            issues.append(make_issue(
                run_id,
                severity="Medium",
                category="geometry",
                issue_type="way_with_less_than_two_points",
                source_table="osm_route_geometry_quality",
                description="Un way possède moins de deux points.",
                line_id=line_id,
                element_id=way_id,
                current_value={
                    "relation_id": relation_key,
                    "member_sequence": member_sequence,
                    "point_count": len(coords),
                },
                tool="Shapely",
            ))

            continue

        repeated = [
            i for i in range(1, len(coords))
            if coords[i] == coords[i - 1]
        ]

        if repeated:

            issues.append(make_issue(
                run_id,
                severity="Low",
                category="geometry",
                issue_type="consecutive_duplicate_geometry_coordinates",
                source_table="osm_route_geometry_quality",
                description="Coordonnées identiques consécutives dans un way.",
                line_id=line_id,
                element_id=way_id,
                current_value={
                    "relation_id": relation_key,
                    "member_sequence": member_sequence,
                    "point_indexes": repeated[:20],
                },
                tool="Shapely",
            ))

        clean_coords = [coords[0]]

        for coord in coords[1:]:

            if coord != clean_coords[-1]:
                clean_coords.append(coord)

        if len(clean_coords) < 2:

            stats["invalid_or_short_ways"] += 1
            continue

        line = LineString(clean_coords)

        if line.is_empty or not line.is_valid or line.length == 0:

            stats["invalid_or_short_ways"] += 1

            issues.append(make_issue(
                run_id,
                severity="Medium",
                category="geometry",
                issue_type="invalid_or_zero_length_way",
                source_table="osm_route_geometry_quality",
                description="Géométrie vide, invalide ou de longueur nulle.",
                line_id=line_id,
                element_id=way_id,
                current_value={
                    "relation_id": relation_key,
                    "is_empty": line.is_empty,
                    "is_valid": line.is_valid,
                },
                tool="Shapely",
            ))

            continue

        way_records.append({
            "relation_id": relation_key,
            "member_sequence": member_sequence,
            "way_id": way_id,
            "line_id": line_id,
            "geometry": line,
        })

        outside = [
            (lon, lat)
            for lon, lat in clean_coords
            if not (
                CASABLANCA_BBOX["min_lon"] <= lon <= CASABLANCA_BBOX["max_lon"]
                and CASABLANCA_BBOX["min_lat"] <= lat <= CASABLANCA_BBOX["max_lat"]
            )
        ]

        if outside:

            issues.append(make_issue(
                run_id,
                severity="Low",
                category="geography",
                issue_type="point_outside_configured_casablanca_bbox",
                source_table="osm_route_geometry_quality",
                description="Au moins un point est hors de la zone indicative de Casablanca.",
                line_id=line_id,
                element_id=way_id,
                current_value={
                    "relation_id": relation_key,
                    "outside_points": len(outside),
                    "bbox": CASABLANCA_BBOX,
                },
                tool="GeoPandas/Shapely",
            ))

    stats["ways_reconstructed"] = len(way_records)
    stats["valid_lines"] = len(way_records)

    # ------------------------------------------------------------
    # Projection métrique et regroupement par relation
    # ------------------------------------------------------------

    relation_geometries = {}

    if way_records:

        way_gdf = gpd.GeoDataFrame(
            way_records,
            geometry="geometry",
            crs="EPSG:4326",
        )

        way_gdf = way_gdf.to_crs(METRIC_CRS)

        stats["geometry_length_km"] = round(
            float(way_gdf.geometry.length.sum()) / 1000,
            3,
        )

        # --------------------------------------------------------
        # Distance entre points consécutifs des ways
        # --------------------------------------------------------

        max_jump = 0.0

        for record in way_records:

            coords = list(record["geometry"].coords)

            points_gdf = gpd.GeoDataFrame(
                geometry=[
                    Point(x, y) for x, y in coords
                ],
                crs="EPSG:4326",
            ).to_crs(METRIC_CRS)

            metric_points = list(points_gdf.geometry)

            for index, (a, b) in enumerate(
                zip(metric_points, metric_points[1:])
            ):

                distance = float(a.distance(b))

                max_jump = max(max_jump, distance)

                if distance > MAX_CONSECUTIVE_GEOMETRY_JUMP_M:

                    issues.append(make_issue(
                        run_id,
                        severity="Medium",
                        category="geography",
                        issue_type="large_consecutive_geometry_jump",
                        source_table="osm_route_geometry_quality",
                        description="Distance élevée entre deux points consécutifs d'un way.",
                        line_id=record["line_id"],
                        element_id=record["way_id"],
                        current_value={
                            "relation_id": record["relation_id"],
                            "point_index": index,
                            "distance_m": round(distance, 2),
                            "threshold_m": MAX_CONSECUTIVE_GEOMETRY_JUMP_M,
                        },
                        tool="GeoPandas/Shapely",
                    ))

        stats["max_consecutive_jump_m"] = round(max_jump, 2)

        # Les géométries sont déjà projetées en EPSG:32629.
        # On construit une union par identifiant normalisé de relation.
        for relation_key, group in way_gdf.groupby("relation_id"):

            valid_lines = [
                geometry
                for geometry in group.geometry
                if geometry is not None
                and not geometry.is_empty
            ]

            if not valid_lines:
                continue

            merged_geometry = unary_union(valid_lines)

            if merged_geometry is not None and not merged_geometry.is_empty:

                relation_geometries[str(relation_key)] = merged_geometry

        stats["relations_with_geometry"] = len(relation_geometries)

    # ------------------------------------------------------------
    # Distance entre les arrêts et leur itinéraire
    # ------------------------------------------------------------

    stop_valid = stops.dropna(subset=[
        "_relation_key",
        "latitude",
        "longitude",
    ]).copy()

    stop_valid = stop_valid[
        stop_valid["latitude"].between(-90, 90)
        & stop_valid["longitude"].between(-180, 180)
    ].copy()

    distances = []

    for _, stop in stop_valid.iterrows():

        relation_key = stop["_relation_key"]

        route_geometry = relation_geometries.get(relation_key)

        if route_geometry is None:

            stats["stops_without_route_geometry"] += 1
            continue

        try:

            point = Point(
                float(stop["longitude"]),
                float(stop["latitude"]),
            )

            stop_gdf = gpd.GeoDataFrame(
                geometry=[point],
                crs="EPSG:4326",
            ).to_crs(METRIC_CRS)

            # route_geometry est déjà en EPSG:32629.
            stop_metric = stop_gdf.geometry.iloc[0]

            distance = float(
                stop_metric.distance(route_geometry)
            )

            if not math.isfinite(distance):
                raise ValueError("Distance calculée non finie.")

            stats["stops_checked_against_route"] += 1
            distances.append(distance)

            if distance > MAX_STOP_TO_ROUTE_DISTANCE_M:

                issues.append(make_issue(
                    run_id,
                    severity="Medium",
                    category="stop_route_spatial",
                    issue_type="stop_far_from_its_route_geometry",
                    source_table="osm_line_stops_quality",
                    description="Arrêt situé à une distance importante de la géométrie de sa relation.",
                    line_id=stop.get("line_id", ""),
                    element_id=stop.get("osm_node_id", ""),
                    station_name=stop.get("station_name_osm", ""),
                    current_value={
                        "relation_id": relation_key,
                        "distance_m": round(distance, 2),
                        "threshold_m": MAX_STOP_TO_ROUTE_DISTANCE_M,
                    },
                    tool="GeoPandas/Shapely",
                ))

        except Exception as exc:

            stats["distance_calculation_failures"] += 1

            issues.append(make_issue(
                run_id,
                severity="Low",
                category="stop_route_spatial",
                issue_type="stop_route_distance_calculation_failed",
                source_table="osm_line_stops_quality",
                description="Le calcul de distance entre cet arrêt et sa relation a échoué.",
                line_id=stop.get("line_id", ""),
                element_id=stop.get("osm_node_id", ""),
                station_name=stop.get("station_name_osm", ""),
                current_value={
                    "relation_id": relation_key,
                    "error": str(exc),
                },
                tool="GeoPandas/Shapely",
            ))

    if distances:

        stats["max_stop_to_route_distance_m"] = round(
            max(distances),
            2,
        )

    # ------------------------------------------------------------
    # Comparaison des coordonnées arrêt / nœud OSM
    # ------------------------------------------------------------

    node_coords = nodes.dropna(
        subset=["_node_key"]
    ).copy()

    node_coords = node_coords.drop_duplicates(
        subset=["_node_key"]
    )

    node_lookup = (
        node_coords.set_index("_node_key")[
            ["latitude", "longitude"]
        ].to_dict("index")
    )

    for _, stop in stops.iterrows():

        node = node_lookup.get(stop.get("_node_key"))

        if node is None:
            continue

        try:

            stop_lat = float(stop["latitude"])
            stop_lon = float(stop["longitude"])

            node_lat = float(node["latitude"])
            node_lon = float(node["longitude"])

            if not all(map(math.isfinite, [
                stop_lat, stop_lon, node_lat, node_lon
            ])):
                continue

            if (
                abs(stop_lat - node_lat) > 1e-7
                or abs(stop_lon - node_lon) > 1e-7
            ):

                issues.append(make_issue(
                    run_id,
                    severity="Low",
                    category="stop_node_consistency",
                    issue_type="stop_coordinates_differ_from_node",
                    source_table="osm_line_stops_quality",
                    description="Les coordonnées de l'arrêt diffèrent de celles du nœud OSM correspondant.",
                    line_id=stop.get("line_id", ""),
                    element_id=stop.get("osm_node_id", ""),
                    station_name=stop.get("station_name_osm", ""),
                    current_value={
                        "stop": [stop_lat, stop_lon],
                        "node": [node_lat, node_lon],
                    },
                    tool="Pandas",
                ))

        except (TypeError, ValueError):
            continue

    # ------------------------------------------------------------
    # Distance entre arrêts successifs
    # ------------------------------------------------------------

    valid_stops = stops.dropna(subset=[
        "_relation_key",
        "stop_sequence_extracted",
        "latitude",
        "longitude",
    ]).copy()

    valid_stops = valid_stops[
        valid_stops["latitude"].between(-90, 90)
        & valid_stops["longitude"].between(-180, 180)
    ].copy()

    for relation_key, group in valid_stops.groupby("_relation_key"):

        group = group.sort_values("stop_sequence_extracted")

        if len(group) < 2:
            continue

        stop_points = gpd.GeoDataFrame(
            geometry=[
                Point(float(row.longitude), float(row.latitude))
                for row in group.itertuples()
            ],
            crs="EPSG:4326",
        ).to_crs(METRIC_CRS)

        stop_rows = list(group.itertuples())

        for index in range(len(stop_points) - 1):

            point_a = stop_points.geometry.iloc[index]
            point_b = stop_points.geometry.iloc[index + 1]

            distance = float(point_a.distance(point_b))

            if not math.isfinite(distance):
                continue

            if distance > MAX_CONSECUTIVE_STOPS_DISTANCE_M:

                stop_b = stop_rows[index + 1]

                issues.append(make_issue(
                    run_id,
                    severity="Low",
                    category="stop_spacing",
                    issue_type="large_distance_between_consecutive_stops",
                    source_table="osm_line_stops_quality",
                    description="Distance élevée entre deux arrêts successifs ; vérifier le tracé et l'ordre.",
                    line_id=getattr(stop_b, "line_id", ""),
                    element_id=getattr(stop_b, "osm_node_id", ""),
                    station_name=getattr(stop_b, "station_name_osm", ""),
                    current_value={
                        "relation_id": relation_key,
                        "distance_m": round(distance, 2),
                        "threshold_m": MAX_CONSECUTIVE_STOPS_DISTANCE_M,
                    },
                    tool="GeoPandas",
                ))

    return issues, stats


# ================================================================
# 7. CONTROLES SEMANTIQUES
# ================================================================

def add_semantic_issues(
    frames: dict[str, pd.DataFrame],
    run_id: str,
) -> list[dict[str, Any]]:

    issues = []

    nodes = frames["osm_nodes_quality"].copy()
    stops = frames["osm_line_stops_quality"].copy()

    # Noms avec espaces superflus.
    for _, row in stops.iterrows():

        name = row.get("station_name_osm")

        if pd.isna(name) or not str(name).strip():
            continue

        if str(name) != str(name).strip():

            issues.append(make_issue(
                run_id,
                severity="Low",
                category="semantics",
                issue_type="station_name_has_outer_whitespace",
                source_table="osm_line_stops_quality",
                description="Le nom de station contient des espaces en début ou fin.",
                line_id=row.get("line_id"),
                element_id=row.get("osm_node_id"),
                station_name=name,
                current_value=name,
                tool="Pandas",
            ))

    # Les objets platform et stop_position sont deux concepts OSM distincts.
    if "public_transport" in nodes.columns:
        _ = nodes["public_transport"].fillna("(absent)").value_counts()

    # Noms similaires : signalement uniquement, aucune fusion.
    if "station_name_osm" in stops.columns:

        normalized = stops.dropna(
            subset=["station_name_osm"]
        ).copy()

        normalized["_norm"] = (
            normalized["station_name_osm"]
            .astype(str)
            .str.casefold()
            .str.normalize("NFKD")
            .str.encode("ascii", errors="ignore")
            .str.decode("ascii")
            .str.replace(r"[^a-z0-9]+", " ", regex=True)
            .str.strip()
        )

        duplicates = normalized[
            normalized["_norm"].duplicated(keep=False)
        ]

        for norm, group in duplicates.groupby("_norm"):

            ids = (
                group["osm_node_id"]
                .dropna()
                .astype(str)
                .unique()
                .tolist()
            )

            if len(ids) > 1:

                first = group.iloc[0]

                issues.append(make_issue(
                    run_id,
                    severity="Low",
                    category="semantics",
                    issue_type="same_normalized_station_name_multiple_osm_objects",
                    source_table="osm_line_stops_quality",
                    description=(
                        "Plusieurs objets OSM partagent un nom normalisé. "
                        "Cela peut être légitime (platform/stop_position "
                        "ou même station). Aucune fusion automatique."
                    ),
                    line_id=first.get("line_id", ""),
                    element_id=",".join(ids[:20]),
                    station_name=str(first["station_name_osm"]),
                    current_value={
                        "normalized_name": norm,
                        "osm_node_ids": ids[:20],
                        "object_count": len(ids),
                    },
                    tool="Pandas",
                ))

    return issues


# ================================================================
# 8. CONTROLES DE PROVENANCE BRONZE
# ================================================================

def add_provenance_issues(
    run_id: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:

    issues = []

    provenance = {
        "bronze_files": [],
        "manifest_files": [],
        "sha256_checks": [],
    }

    if not BRONZE_DIR.exists():

        issues.append(make_issue(
            run_id,
            severity="Medium",
            category="provenance",
            issue_type="bronze_directory_missing",
            source_table="bronze",
            description="Le répertoire Bronze attendu est absent.",
            current_value=str(BRONZE_DIR),
            tool="Python filesystem",
        ))

        return issues, provenance

    # Recherche des exports OSM JSON.
    json_candidates = []

    for path in BRONZE_DIR.rglob("*.json"):

        if "manifest" in path.name.casefold():
            continue

        try:

            with path.open("r", encoding="utf-8") as source:
                prefix = source.read(4096)

            if '"elements"' in prefix or '"osm3s"' in prefix:
                json_candidates.append(path)

        except (OSError, UnicodeError):
            continue

    manifests = [
        p for p in BRONZE_DIR.rglob("*")
        if p.is_file()
        and "manifest" in p.name.casefold()
    ]

    provenance["bronze_files"] = [
        str(p.relative_to(ROOT))
        for p in json_candidates
    ]

    provenance["manifest_files"] = [
        str(p.relative_to(ROOT))
        for p in manifests
    ]

    if not json_candidates:

        issues.append(make_issue(
            run_id,
            severity="Medium",
            category="provenance",
            issue_type="osm_bronze_source_not_found",
            source_table="bronze",
            description="Aucun fichier JSON Bronze reconnaissable comme export OSM n'a été trouvé automatiquement.",
            current_value=str(BRONZE_DIR),
            tool="Python filesystem",
        ))

    if not manifests:

        issues.append(make_issue(
            run_id,
            severity="Low",
            category="provenance",
            issue_type="manifest_not_found",
            source_table="bronze",
            description="Aucun fichier manifeste n'a été trouvé sous data/bronze.",
            current_value=str(BRONZE_DIR),
            tool="Python filesystem",
        ))

    for manifest in manifests:

        try:

            data = json.loads(
                manifest.read_text(encoding="utf-8")
            )

        except Exception:

            issues.append(make_issue(
                run_id,
                severity="Low",
                category="provenance",
                issue_type="manifest_not_parseable_as_json",
                source_table="bronze",
                description="Manifeste présent mais non lisible comme JSON.",
                current_value=str(manifest.relative_to(ROOT)),
                tool="Python",
            ))

            continue

        entries = (
            data if isinstance(data, list)
            else data.get("sources", data.get("files", []))
            if isinstance(data, dict)
            else []
        )

        # Some source manifests describe a single file at their top level
        # instead of nesting it under `sources` or `files`.
        if (
            not entries
            and isinstance(data, dict)
            and any(data.get(key) for key in ("bronze_path", "source_path", "sha256"))
        ):
            entries = [data]

        if isinstance(entries, dict):
            entries = list(entries.values())

        if not isinstance(entries, list):
            continue

        for entry in entries:

            if not isinstance(entry, dict):
                continue

            recorded_hash = (
                entry.get("sha256")
                or entry.get("hash_sha256")
                or entry.get("checksum")
                or entry.get("sha256_hash")
            )

            source_name = (
                entry.get("bronze_path")
                or entry.get("source_path")
                or entry.get("path")
                or entry.get("file_path")
                or entry.get("filename")
                or entry.get("file")
            )

            if not recorded_hash or not source_name:
                continue

            candidates = [
                p for p in json_candidates
                if p.name == Path(str(source_name)).name
            ]

            if len(candidates) != 1:
                continue

            actual_hash = sha256_file(candidates[0])

            ok = (
                actual_hash.casefold()
                == str(recorded_hash).casefold()
            )

            provenance["sha256_checks"].append({
                "file": str(candidates[0].relative_to(ROOT)),
                "expected": str(recorded_hash),
                "actual": actual_hash,
                "matches": ok,
            })

            if not ok:

                issues.append(make_issue(
                    run_id,
                    severity="Critical",
                    category="provenance",
                    issue_type="bronze_sha256_mismatch",
                    source_table="bronze",
                    description="Le SHA256 du fichier Bronze diffère de celui du manifeste.",
                    current_value={
                        "file": str(candidates[0].relative_to(ROOT)),
                        "manifest_sha256": recorded_hash,
                        "actual_sha256": actual_hash,
                    },
                    tool="Python hashlib",
                ))

    # The Silver extraction report records which Bronze file produced the
    # Parquet tables. Check that lineage declaration against the OSM snapshot
    # found above; this does not rewrite or hash any Silver data.
    extraction_report = ROOT / "reports" / "silver" / "osm_extraction_report.json"
    if extraction_report.is_file():
        try:
            report_data = json.loads(extraction_report.read_text(encoding="utf-8"))
            declared_source = str(report_data.get("source_file", "")).replace("\\", "/")
            bronze_paths = {
                str(path.relative_to(ROOT)).replace("\\", "/")
                for path in json_candidates
            }
            matches_bronze = declared_source in bronze_paths
            provenance["silver_lineage"] = {
                "extraction_report": str(extraction_report.relative_to(ROOT)).replace("\\", "/"),
                "declared_source_file": declared_source,
                "matches_osm_bronze_file": matches_bronze,
            }
            if not matches_bronze:
                issues.append(make_issue(
                    run_id,
                    severity="Critical",
                    category="provenance",
                    issue_type="silver_extraction_source_mismatch",
                    source_table="silver_extraction_report",
                    description="La source Bronze déclarée dans le rapport d'extraction Silver ne correspond pas au fichier OSM Bronze trouvé.",
                    current_value={
                        "declared_source_file": declared_source,
                        "osm_bronze_files": sorted(bronze_paths),
                    },
                    tool="Python filesystem",
                ))
        except (OSError, json.JSONDecodeError, AttributeError) as exc:
            issues.append(make_issue(
                run_id,
                severity="Low",
                category="provenance",
                issue_type="silver_extraction_report_unreadable",
                source_table="silver_extraction_report",
                description="Le rapport d'extraction Silver est absent ou illisible ; le lien déclaré vers Bronze ne peut pas être contrôlé.",
                current_value=str(exc),
                tool="Python JSON",
            ))
    else:
        issues.append(make_issue(
            run_id,
            severity="Low",
            category="provenance",
            issue_type="silver_extraction_report_missing",
            source_table="silver_extraction_report",
            description="Le rapport d'extraction Silver est absent ; la source Bronze déclarée ne peut pas être contrôlée.",
            current_value=str(extraction_report.relative_to(ROOT)).replace("\\", "/"),
            tool="Python filesystem",
        ))

    return issues, provenance


# ================================================================
# 9. PERSISTANCE DES ANOMALIES
# ================================================================

def persist_issues(
    con: duckdb.DuckDBPyConnection,
    issues: list[dict[str, Any]],
) -> None:

    if not issues:
        return

    rows = [
        tuple(issue.get(col) for col in ISSUE_COLUMNS)
        for issue in issues
    ]

    placeholders = ", ".join(
        "?" for _ in ISSUE_COLUMNS
    )

    con.executemany(
        f"""
        INSERT INTO osm_quality_issues (
            {', '.join(ISSUE_COLUMNS)}
        )
        VALUES ({placeholders})
        ON CONFLICT(run_id, dedupe_key) DO NOTHING
        """,
        rows,
    )


# ================================================================
# 10. GENERATION DES RAPPORTS
# ================================================================

def write_outputs(
    con: duckdb.DuckDBPyConnection,
    run_id: str,
    observed: dict[str, dict[str, Any]],
    geo_stats: dict[str, Any],
    provenance: dict[str, Any],
) -> None:

    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    rows = con.execute("""
        SELECT
            issue_id,
            run_id,
            CAST(detected_at_utc AS VARCHAR),
            severity,
            category,
            issue_type,
            source_table,
            line_id,
            osm_element_id,
            station_name,
            issue_description,
            current_value,
            status,
            detection_tool
        FROM osm_quality_issues
        WHERE run_id=?
        ORDER BY
            CASE severity
                WHEN 'Critical' THEN 0
                WHEN 'High' THEN 1
                WHEN 'Medium' THEN 2
                ELSE 3
            END,
            category,
            issue_type
    """, [run_id]).fetchall()

    columns = [d[0] for d in con.description]

    with ISSUES_CSV.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as f:

        writer = csv.writer(f)
        writer.writerow(columns)
        writer.writerows(rows)

    run = con.execute("""
        SELECT * FROM osm_quality_runs
        WHERE run_id=?
    """, [run_id]).fetchone()

    if run is None:
        raise RuntimeError(
            "Run absent du registre DuckDB après commit."
        )

    report = [
        "# Contrôle qualité OSM — rapport complet",
        "",
        "## Résumé de l'exécution",
        "",
        f"- Run ID : `{run_id}`",
        f"- Statut : **{run[3]}**",
        f"- Début UTC : `{run[1]}`",
        f"- Fin UTC : `{run[2]}`",
        (
            f"- Anomalies : **{run[8]}** "
            f"(Critical {run[9]}, High {run[10]}, "
            f"Medium {run[11]}, Low {run[12]})."
        ),
        f"- Contrôles SQL exécutés : {run[13]}",
        "",
        "## Tables Silver chargées",
        "",
        "| Table DuckDB | Parquet | Lignes | Colonnes |",
        "|---|---|---:|---|",
    ]

    for table, info in observed.items():

        report.append(
            f"| `{table}` | `{info['filename']}` | "
            f"{info['row_count']} | "
            f"{', '.join(info['columns'].keys())} |"
        )

    report.extend([
        "",
        "## Contrôles géographiques",
        "",
        f"- Bibliothèques disponibles : `{geo_stats.get('geo_available')}`",
        f"- CRS métrique : `{geo_stats.get('metric_crs')}`",
        f"- Ways reconstruits : {geo_stats.get('ways_reconstructed')}",
        f"- Ways invalides ou trop courts : {geo_stats.get('invalid_or_short_ways')}",
        f"- Points géographiques analysés : {geo_stats.get('geometry_points')}",
        f"- Relations avec géométrie : {geo_stats.get('relations_with_geometry')}",
        f"- Arrêts contrôlés par rapport à leur itinéraire : {geo_stats.get('stops_checked_against_route')}",
        f"- Arrêts sans géométrie de relation : {geo_stats.get('stops_without_route_geometry')}",
        f"- Échecs de calcul de distance : {geo_stats.get('distance_calculation_failures')}",
        f"- Longueur cumulée des ways valides : {geo_stats.get('geometry_length_km')} km",
        f"- Saut consécutif maximal : {geo_stats.get('max_consecutive_jump_m')} m",
        f"- Distance maximale arrêt-itinéraire : {geo_stats.get('max_stop_to_route_distance_m')} m",
        "",
        "Les distances sont calculées en mètres après projection en EPSG:32629.",
        "La boîte englobante de Casablanca est une zone indicative configurable,",
        "et non une frontière administrative officielle.",
        "",
        "## Provenance Bronze",
        "",
        f"- Fichiers JSON OSM candidats : {len(provenance.get('bronze_files', []))}",
        f"- Manifestes trouvés : {len(provenance.get('manifest_files', []))}",
        f"- Comparaisons SHA256 réalisées : {len(provenance.get('sha256_checks', []))}",
        "",
        "Détails SHA256 :",
    ])

    if provenance.get("sha256_checks"):

        for item in provenance["sha256_checks"]:

            report.append(
                f"- `{item['file']}` : correspondance = "
                f"**{item['matches']}**."
            )

    else:

        report.append(
            "- Aucune comparaison possible : chemin ou hash non identifié dans le manifeste."
        )

    report.extend([
        "",
        "## Anomalies détectées",
        "",
    ])

    if not rows:

        report.append(
            "Aucune anomalie détectée par les contrôles effectivement exécutés."
        )

    else:

        for row in rows:

            report.append(
                f"- **{row[3]} — {row[5]}** "
                f"(`{row[6]}`, ligne `{row[7] or 'inconnue'}`, "
                f"élément `{row[8] or 'inconnu'}`) : "
                f"{row[10]} Valeur : `{row[11]}`."
            )

    report.extend([
        "",
        "## Seuils spatiaux configurés",
        "",
        f"- Saut entre points : {MAX_CONSECUTIVE_GEOMETRY_JUMP_M} m",
        f"- Arrêt vers itinéraire : {MAX_STOP_TO_ROUTE_DISTANCE_M} m",
        f"- Distance entre arrêts successifs : {MAX_CONSECUTIVE_STOPS_DISTANCE_M} m",
        "",
        "Ces seuils sont configurables et servent au dépistage.",
        "Les alertes nécessitent une vérification contextuelle.",
        "",
        "## Tables persistantes DuckDB",
        "",
        "- `osm_nodes_quality`",
        "- `osm_routes_quality`",
        "- `osm_line_stops_quality`",
        "- `osm_route_geometry_quality`",
        "- `osm_quality_issues`",
        "- `osm_quality_runs`",
        "",
        "## Limites",
        "",
        "- Ce contrôle vérifie la cohérence interne des exports, pas leur exactitude officielle.",
        "- La boîte englobante de Casablanca est approximative et configurable.",
        "- Les ways sont reconstruits séparément.",
        "- Les relations peuvent être composées de plusieurs ways.",
        "- Les noms identiques ne sont jamais fusionnés automatiquement.",
        "- Les arrêts sans géométrie correspondante ne sont pas considérés comme des distances infinies.",
        "- Les seuils spatiaux ne prouvent pas à eux seuls une erreur.",
        "",
    ])

    REPORT_MD.write_text(
        "\n".join(report),
        encoding="utf-8",
    )


# ================================================================
# 11. EXECUTION PRINCIPALE
# ================================================================

def main() -> int:

    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    run_id = str(uuid.uuid4())
    started = utc_now()

    con = duckdb.connect(str(DB_FILE))

    create_registry_tables(con)

    observed = {}

    try:

        # Chargement des Parquet.
        con.execute("BEGIN TRANSACTION")

        try:

            observed, frames = load_parquet_tables(con)

            con.execute("COMMIT")

        except Exception:

            con.execute("ROLLBACK")
            raise

        # Contrôles SQL.
        sql_issues, query_count = run_sql_checks(
            con,
            observed,
            run_id,
        )

        # Contrôles géographiques.
        geo_issues, geo_stats = add_geographic_issues(
            frames,
            run_id,
        )

        # Contrôles sémantiques.
        semantic_issues = add_semantic_issues(
            frames,
            run_id,
        )

        # Contrôles de provenance.
        provenance_issues, provenance = add_provenance_issues(
            run_id,
        )

        all_issues = (
            sql_issues
            + geo_issues
            + semantic_issues
            + provenance_issues
        )

        # Persistance et historique.
        con.execute("BEGIN TRANSACTION")

        try:

            persist_issues(con, all_issues)

            counts = {
                str(severity).lower(): int(count)
                for severity, count in con.execute("""
                    SELECT severity, COUNT(*)
                    FROM osm_quality_issues
                    WHERE run_id=?
                    GROUP BY severity
                """, [run_id]).fetchall()
            }

            for severity in (
                "critical",
                "high",
                "medium",
                "low",
            ):
                counts.setdefault(severity, 0)

            total = sum(counts.values())

            finished = utc_now()

            row_counts = {
                key: int(value["row_count"])
                for key, value in observed.items()
            }

            summary = {
                "geo_stats": geo_stats,
                "provenance": provenance,
                "sql_issues": len(sql_issues),
                "geographic_issues": len(geo_issues),
                "semantic_issues": len(semantic_issues),
                "provenance_issues": len(provenance_issues),
                "thresholds_m": {
                    "geometry_jump": MAX_CONSECUTIVE_GEOMETRY_JUMP_M,
                    "stop_to_route": MAX_STOP_TO_ROUTE_DISTANCE_M,
                    "consecutive_stops": MAX_CONSECUTIVE_STOPS_DISTANCE_M,
                },
            }

            con.execute("""
                INSERT INTO osm_quality_runs VALUES (
                    ?, ?, ?, 'completed',
                    ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?
                )
            """, [
                run_id,
                started,
                finished,
                row_counts.get("osm_nodes_quality", 0),
                row_counts.get("osm_routes_quality", 0),
                row_counts.get("osm_line_stops_quality", 0),
                row_counts.get("osm_route_geometry_quality", 0),
                total,
                counts["critical"],
                counts["high"],
                counts["medium"],
                counts["low"],
                query_count,
                json.dumps(
                    summary,
                    ensure_ascii=False,
                    default=str,
                ),
            ])

            con.execute("COMMIT")

        except Exception:

            con.execute("ROLLBACK")
            raise

        # Génération des fichiers de sortie.
        write_outputs(
            con,
            run_id,
            observed,
            geo_stats,
            provenance,
        )

        print(f"Run DuckDB : {run_id}")
        print(f"Base persistante : {DB_FILE.relative_to(ROOT)}")
        print(f"Contrôles SQL exécutés : {query_count}")

        print(
            f"Anomalies : {total} "
            f"(Critical={counts['critical']}, "
            f"High={counts['high']}, "
            f"Medium={counts['medium']}, "
            f"Low={counts['low']})"
        )

        print("\n=== RESULTATS GEOGRAPHIQUES ===")
        print(
            "Ways reconstruits : "
            f"{geo_stats['ways_reconstructed']}"
        )
        print(
            "Relations avec géométrie : "
            f"{geo_stats['relations_with_geometry']}"
        )
        print(
            "Arrêts contrôlés : "
            f"{geo_stats['stops_checked_against_route']}"
        )
        print(
            "Arrêts sans géométrie correspondante : "
            f"{geo_stats['stops_without_route_geometry']}"
        )
        print(
            "Échecs de calcul : "
            f"{geo_stats['distance_calculation_failures']}"
        )
        print(
            "Distance maximale arrêt-itinéraire : "
            f"{geo_stats['max_stop_to_route_distance_m']} m"
        )

        print(f"\nRapport : {REPORT_MD.relative_to(ROOT)}")
        print(f"CSV : {ISSUES_CSV.relative_to(ROOT)}")

        return (
            1
            if counts["critical"] or counts["high"]
            else 0
        )

    except Exception as exc:

        try:
            con.execute("ROLLBACK")
        except Exception:
            pass

        print(f"ERREUR : {exc}")
        raise

    finally:

        con.close()


if __name__ == "__main__":
    raise SystemExit(main())

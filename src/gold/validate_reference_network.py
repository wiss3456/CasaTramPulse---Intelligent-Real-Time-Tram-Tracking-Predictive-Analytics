"""Validate Gold route tables against the current HTML/OSM Silver inputs."""

from __future__ import annotations

import csv
import json
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
GOLD_DIR = ROOT / "data" / "gold" / "network"
OSM_DIR = ROOT / "data" / "silver" / "osm"
REF_DIR = ROOT / "data" / "silver" / "reference"
RECON_DIR = ROOT / "data" / "silver" / "reconciliation"
REPORT_DIR = ROOT / "reports" / "gold"
REPORT_PATH = REPORT_DIR / "reference_network_validation_report.md"
ISSUES_PATH = REPORT_DIR / "reference_network_validation_issues.csv"

LINES = ("T1", "T2", "T3", "T4")
MAX_WAY_GAP_M = 100.0
ISSUE_FIELDS = [
    "issue_id", "severity", "category", "line_id", "station_name", "osm_relation_id",
    "osm_object_id", "description", "observed_value",
]

GOLD_FILES = {
    "reference_lines": GOLD_DIR / "reference_lines.csv",
    "reference_stations": GOLD_DIR / "reference_stations.csv",
    "line_directions": GOLD_DIR / "line_directions.csv",
    "direction_stops": GOLD_DIR / "direction_stops.csv",
    "station_osm_objects": GOLD_DIR / "station_osm_objects.csv",
    "route_segments": GOLD_DIR / "route_segments.csv",
}
SILVER_FILES = {
    "reference_stops": REF_DIR / "reference_line_stops.csv",
    "osm_routes": OSM_DIR / "osm_routes.csv",
    "osm_stops": OSM_DIR / "osm_line_stops.csv",
    "osm_nodes": OSM_DIR / "osm_nodes.csv",
    "osm_geometry": OSM_DIR / "osm_route_geometry.csv",
    "decisions": RECON_DIR / "reconciliation_decisions.csv",
    "final_reviews": RECON_DIR / "reconciliation_final_decisions.csv",
}


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Fichier requis absent : {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def as_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def as_float(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    value = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(value), math.sqrt(max(0.0, 1 - value)))


def normalize_terminal_name(value: str) -> str:
    text = unicodedata.normalize("NFKD", value.casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    tokens = re.sub(r"[^a-z0-9]+", " ", text).split()
    ignored = {"gare", "de", "terminus", "plage"}
    return " ".join(token for token in tokens if token not in ignored)


def validate_network(gold: dict[str, list[dict[str, str]]], silver: dict[str, list[dict[str, str]]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    def add_issue(severity: str, category: str, description: str, *, line_id: str = "", station_name: str = "", relation: str = "", object_id: str = "", value: Any = "") -> None:
        issues.append({
            "issue_id": f"NET-{len(issues) + 1:04d}",
            "severity": severity,
            "category": category,
            "line_id": line_id,
            "station_name": station_name,
            "osm_relation_id": relation,
            "osm_object_id": object_id,
            "description": description,
            "observed_value": value,
        })

    def check(category: str, label: str, passed: bool, detail: str) -> None:
        checks.append({"category": category, "label": label, "passed": passed, "detail": detail})

    lines = gold["reference_lines"]
    stations = gold["reference_stations"]
    directions = gold["line_directions"]
    direction_stops = gold["direction_stops"]
    objects = gold["station_osm_objects"]
    segments = gold["route_segments"]
    source_stops = silver["reference_stops"]
    routes = silver["osm_routes"]
    osm_stops = silver["osm_stops"]
    osm_nodes = silver["osm_nodes"]
    geometry = silver["osm_geometry"]
    decisions = silver["decisions"]
    node_lookup = {row.get("osm_node_id", ""): row for row in osm_nodes}

    # 1) Lines and reference station inventory.
    actual_lines = {row.get("line_id", "") for row in lines}
    missing_lines = sorted(set(LINES) - actual_lines)
    extra_lines = sorted(actual_lines - set(LINES))
    check("lines", "T1–T4 présentes", not missing_lines and not extra_lines, f"présentes={sorted(actual_lines)}")
    for line_id in missing_lines:
        add_issue("Critical", "missing_line", "Ligne absente de reference_lines.csv.", line_id=line_id)
    for line_id in extra_lines:
        add_issue("High", "unexpected_line", "Identifiant de ligne inattendu.", line_id=line_id)

    station_ids = {row.get("station_ref_id", "") for row in stations}
    station_by_id = {row.get("station_ref_id", ""): row for row in stations}
    source_count = len(source_stops)
    check("stations", "Occurrences HTML conservées", len(stations) == source_count, f"Gold={len(stations)}, Silver={source_count}")
    if len(stations) != source_count:
        add_issue("Critical", "station_inventory_mismatch", "Le nombre d'occurrences Gold diffère de la référence Silver.", value=f"Gold={len(stations)}; Silver={source_count}")
    source_stops_by_line: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in source_stops:
        source_stops_by_line[row.get("line_id", "")].append(row)
    html_sequence_errors = 0
    for line_id in LINES:
        rows = sorted(source_stops_by_line[line_id], key=lambda row: as_int(row.get("stop_sequence")) or 0)
        sequences = [as_int(row.get("stop_sequence")) for row in rows]
        if not sequences or sequences != list(range(1, len(sequences) + 1)):
            html_sequence_errors += 1
            add_issue("High", "html_sequence_discontinuity", "Séquence HTML Silver non continue à partir de 1.", line_id=line_id, value=sequences)
    check("sequences", "Séquences de référence HTML continues", html_sequence_errors == 0, f"lignes en anomalie={html_sequence_errors}")
    for row in stations:
        station_id = row.get("station_ref_id", "")
        line_id = row.get("line_id", "")
        if not row.get("reference_name", "").strip() or not row.get("source_url", "").strip() or not row.get("source_name", "").strip():
            add_issue("High", "station_provenance_missing", "Nom ou provenance HTML manquant dans le référentiel.", line_id=line_id, object_id=station_id)
        try:
            coordinate_points = json.loads(row.get("osm_coordinate_points_json", "[]") or "[]")
        except json.JSONDecodeError:
            coordinate_points = None
            add_issue("High", "station_coordinate_json_invalid", "Champ JSON des coordonnées OSM illisible.", line_id=line_id, object_id=station_id)
        if not row.get("osm_node_ids", "").strip() and coordinate_points == []:
            add_issue("Medium", "station_osm_link_missing", "Aucun lien OSM déterministe ni coordonnée OSM n'est disponible pour cette occurrence de station.", line_id=line_id, station_name=row.get("reference_name", ""), object_id=station_id)

    # 2) Two OSM relations/directions per line when available.
    relation_counts: dict[str, int] = defaultdict(int)
    directions_per_line: dict[str, set[str]] = defaultdict(set)
    direction_by_relation: dict[str, dict[str, str]] = {}
    for row in directions:
        line_id = row.get("line_id", "")
        relation_id = row.get("osm_relation_id", "")
        relation_counts[line_id] += 1
        directions_per_line[line_id].add(row.get("direction", "unknown"))
        direction_by_relation[relation_id] = row
    source_route_ids = {row.get("osm_relation_id", "") for row in routes}
    gold_route_ids = {row.get("osm_relation_id", "") for row in directions}
    for line_id in LINES:
        count = relation_counts[line_id]
        two_directions = count == 2 and len(directions_per_line[line_id] - {"unknown", ""}) == 2
        check("directions", f"Deux directions OSM {line_id}", two_directions, f"relations={count}; directions={sorted(directions_per_line[line_id])}")
        if count != 2:
            add_issue("High", "direction_relation_count", "La ligne ne possède pas exactement deux relations/directions OSM.", line_id=line_id, value=count)
        elif not two_directions:
            add_issue("High", "direction_labels", "Deux relations existent mais leurs directions ne sont pas distinctes ou sont inconnues.", line_id=line_id, value=sorted(directions_per_line[line_id]))
    missing_relations = sorted(source_route_ids - gold_route_ids)
    if missing_relations:
        add_issue("Critical", "osm_relations_not_exported", "Des relations Silver ne figurent pas dans line_directions.csv.", value=";".join(missing_relations))
    check("directions", "Relations OSM Silver exportées", not missing_relations, f"Silver={len(source_route_ids)}, Gold={len(gold_route_ids)}")

    # 3) Stop ordering, coordinate ranges, source identity, and associations.
    stops_by_relation: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in direction_stops:
        stops_by_relation[row.get("osm_relation_id", "")].append(row)
        lat = as_float(row.get("latitude"))
        lon = as_float(row.get("longitude"))
        if (lat is None) != (lon is None):
            add_issue("High", "incomplete_coordinate", "Latitude et longitude doivent être toutes deux présentes ou absentes.", line_id=row.get("line_id", ""), relation=row.get("osm_relation_id", ""), object_id=row.get("osm_node_id", ""))
        elif lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180):
            add_issue("Critical", "invalid_coordinate", "Coordonnée hors des limites WGS84.", line_id=row.get("line_id", ""), relation=row.get("osm_relation_id", ""), object_id=row.get("osm_node_id", ""), value=f"{lat},{lon}")
        if row.get("station_ref_id") and row["station_ref_id"] not in station_ids:
            add_issue("Critical", "unknown_station_reference", "Un arrêt directionnel référence une station_ref_id absente.", line_id=row.get("line_id", ""), relation=row.get("osm_relation_id", ""), object_id=row.get("osm_node_id", ""), value=row["station_ref_id"])
        node = node_lookup.get(row.get("osm_node_id", ""))
        if row.get("osm_node_id") and node is None:
            add_issue("High", "osm_stop_node_missing", "Identifiant d'arrêt absent de la table Silver osm_nodes.", line_id=row.get("line_id", ""), relation=row.get("osm_relation_id", ""), object_id=row.get("osm_node_id", ""))
        elif node:
            for field in ("latitude", "longitude"):
                stop_value, node_value = as_float(row.get(field)), as_float(node.get(field))
                if stop_value is not None and node_value is not None and abs(stop_value - node_value) > 1e-7:
                    add_issue("Medium", "stop_node_coordinate_difference", "Coordonnée de l'arrêt directionnel différente de osm_nodes Silver.", line_id=row.get("line_id", ""), relation=row.get("osm_relation_id", ""), object_id=row.get("osm_node_id", ""), value=f"{field}: stop={stop_value}; node={node_value}")

    for relation_id, rows in stops_by_relation.items():
        rows.sort(key=lambda row: as_int(row.get("direction_sequence")) if as_int(row.get("direction_sequence")) is not None else -1)
        sequence = [as_int(row.get("direction_sequence")) for row in rows]
        expected_zero_based = list(range(len(rows)))
        if sequence != expected_zero_based:
            add_issue("High", "stop_sequence_discontinuity", "Séquence OSM directionnelle non continue à partir de zéro.", line_id=rows[0].get("line_id", ""), relation=relation_id, value=sequence)
        linked = [row for row in rows if row.get("station_ref_id")]
        html_sequences = [as_int(row.get("html_sequence")) for row in linked]
        html_sequences = [value for value in html_sequences if value is not None]
        direction = direction_by_relation.get(relation_id, {}).get("direction", "unknown")
        monotonic = all(a < b for a, b in zip(html_sequences, html_sequences[1:])) if direction == "forward" else all(a > b for a, b in zip(html_sequences, html_sequences[1:])) if direction == "reverse" else False
        if linked and not monotonic:
            add_issue("Medium", "html_osm_order_mismatch", "L'ordre des associations HTML–OSM n'est pas monotone selon la direction inférée.", line_id=rows[0].get("line_id", ""), relation=relation_id, value=html_sequences)

        route = direction_by_relation.get(relation_id, {})
        if rows:
            first_name = normalize_terminal_name(rows[0].get("osm_station_name", ""))
            last_name = normalize_terminal_name(rows[-1].get("osm_station_name", ""))
            from_name = normalize_terminal_name(route.get("from_name_osm", ""))
            to_name = normalize_terminal_name(route.get("to_name_osm", ""))
            if from_name and first_name and from_name != first_name:
                add_issue("Low", "origin_name_difference", "Premier arrêt de la relation différent du nom `from` OSM; vérifier une variante de libellé.", line_id=route.get("line_id", ""), relation=relation_id, value=f"from={from_name}; premier_arrêt={first_name}")
            if to_name and last_name and to_name != last_name:
                add_issue("Low", "terminus_name_difference", "Dernier arrêt de la relation différent du nom `to` OSM; vérifier une variante de libellé.", line_id=route.get("line_id", ""), relation=relation_id, value=f"to={to_name}; dernier_arrêt={last_name}")

    accepted_decisions = {
        (row.get("line_id", ""), row.get("osm_relation_id", ""), row.get("osm_node_id", ""), row.get("reference_sequence", ""))
        for row in decisions
        if row.get("decision") in {"AUTO_MATCH", "AUTO_MATCH_TERMINUS", "AUTO_MATCH_MULTILINGUAL"}
    }
    accepted_decisions.update(
        (row.get("line_id", ""), row.get("osm_relation_id", ""), row.get("osm_node_id", ""), row.get("reference_sequence", ""))
        for row in silver.get("final_reviews", [])
        if row.get("review_decision") == "CONFIRMED_MATCH" and row.get("osm_node_id")
    )
    invalid_associations = 0
    for row in objects:
        key = (row.get("line_id", ""), row.get("osm_relation_id", ""), row.get("osm_node_id", ""), row.get("html_sequence", ""))
        if key not in accepted_decisions:
            invalid_associations += 1
            add_issue("Critical", "association_not_in_decisions", "Lien station–objet absent des décisions déterministes Silver.", line_id=row.get("line_id", ""), relation=row.get("osm_relation_id", ""), object_id=row.get("osm_node_id", ""), value=key)
        if row.get("station_ref_id") not in station_ids:
            add_issue("Critical", "association_station_missing", "Objet OSM lié à une station interne inconnue.", line_id=row.get("line_id", ""), relation=row.get("osm_relation_id", ""), object_id=row.get("osm_node_id", ""))
        else:
            station = station_by_id[row["station_ref_id"]]
            if station.get("line_id") != row.get("line_id") or str(station.get("html_sequence", "")) != str(row.get("html_sequence", "")):
                add_issue("Critical", "association_line_or_sequence_mismatch", "Ligne ou séquence de l'objet lié différente de la station interne.", line_id=row.get("line_id", ""), relation=row.get("osm_relation_id", ""), object_id=row.get("osm_node_id", ""), value=f"station={station.get('line_id')}/{station.get('html_sequence')}; object={row.get('line_id')}/{row.get('html_sequence')}")
        node = node_lookup.get(row.get("osm_node_id", ""))
        if node:
            for field in ("latitude", "longitude"):
                a, b = as_float(row.get(field)), as_float(node.get(field))
                if a is not None and b is not None and abs(a - b) > 1e-7:
                    add_issue("Medium", "coordinate_source_difference", "Coordonnée de l'objet associée différente de osm_nodes Silver.", line_id=row.get("line_id", ""), relation=row.get("osm_relation_id", ""), object_id=row.get("osm_node_id", ""), value=f"{field}: {a} vs {b}")
    check("associations", "Associations OSM justified by automatic decisions or reviewed overlay", invalid_associations == 0, f"Gold links={len(objects)}; unsupported={invalid_associations}")

    # 4) Way-derived route segments: IDs, ordering, coordinates, lengths, and gaps.
    segments_by_relation: dict[str, list[dict[str, str]]] = defaultdict(list)
    unique_segment_ids: set[str] = set()
    geometry_lookup = {
        (row.get("osm_relation_id", ""), row.get("osm_member_sequence", ""), row.get("osm_way_id", ""), row.get("point_sequence", "")): row
        for row in geometry
    }
    coordinate_errors = 0
    for segment in segments:
        relation_id = segment.get("osm_relation_id", "")
        segments_by_relation[relation_id].append(segment)
        segment_id = segment.get("segment_id", "")
        if not segment_id or segment_id in unique_segment_ids:
            add_issue("Critical", "segment_id_missing_or_duplicate", "Identifiant de segment absent ou dupliqué.", line_id=segment.get("line_id", ""), relation=relation_id, object_id=segment_id)
        unique_segment_ids.add(segment_id)
        start = (as_float(segment.get("start_latitude")), as_float(segment.get("start_longitude")))
        end = (as_float(segment.get("end_latitude")), as_float(segment.get("end_longitude")))
        if any(value is None for value in (*start, *end)):
            add_issue("Critical", "segment_coordinate_missing", "Segment avec coordonnée manquante.", line_id=segment.get("line_id", ""), relation=relation_id, object_id=segment.get("osm_way_id", ""))
            continue
        if not (-90 <= start[0] <= 90 and -180 <= start[1] <= 180 and -90 <= end[0] <= 90 and -180 <= end[1] <= 180):
            add_issue("Critical", "segment_coordinate_invalid", "Segment avec coordonnées hors limites WGS84.", line_id=segment.get("line_id", ""), relation=relation_id, object_id=segment.get("osm_way_id", ""))
        recalculated = distance_m(start[0], start[1], end[0], end[1])
        recorded = as_float(segment.get("length_m"))
        if recorded is None or abs(recalculated - recorded) > 0.1:
            add_issue("High", "segment_length_mismatch", "Longueur calculée différente de la distance entre coordonnées du segment.", line_id=segment.get("line_id", ""), relation=relation_id, object_id=segment.get("segment_id", ""), value=f"recorded={recorded}; recomputed={recalculated:.2f}")
        for seq_field, coordinate in (("point_sequence_start", start), ("point_sequence_end", end)):
            source = geometry_lookup.get((relation_id, segment.get("osm_member_sequence", ""), segment.get("osm_way_id", ""), segment.get(seq_field, "")))
            if not source:
                coordinate_errors += 1
                add_issue("High", "geometry_source_point_missing", "Extrémité de segment absente des points de géométrie Silver.", line_id=segment.get("line_id", ""), relation=relation_id, object_id=segment.get("osm_way_id", ""), value=segment.get(seq_field, ""))
            else:
                source_coordinate = (as_float(source.get("latitude")), as_float(source.get("longitude")))
                if source_coordinate != coordinate:
                    coordinate_errors += 1
                    add_issue("Critical", "geometry_coordinate_changed", "Une coordonnée Silver a été modifiée pendant l'export Gold.", line_id=segment.get("line_id", ""), relation=relation_id, object_id=segment.get("osm_way_id", ""), value=f"{source_coordinate} vs {coordinate}")

    for relation_id, rows in segments_by_relation.items():
        rows.sort(key=lambda row: as_int(row.get("segment_sequence")) if as_int(row.get("segment_sequence")) is not None else -1)
        sequence = [as_int(row.get("segment_sequence")) for row in rows]
        if sequence != list(range(1, len(rows) + 1)):
            add_issue("High", "segment_sequence_discontinuity", "Séquence des segments non continue dans la relation.", line_id=rows[0].get("line_id", ""), relation=relation_id, value=sequence)

    # Compare the end of one ordered way with the beginning of the next.
    gaps: list[dict[str, Any]] = []
    ways_by_relation: dict[str, dict[tuple[int, str], list[dict[str, str]]]] = defaultdict(lambda: defaultdict(list))
    for relation_id, rows in segments_by_relation.items():
        for row in rows:
            member_sequence = as_int(row.get("osm_member_sequence"))
            if member_sequence is not None:
                ways_by_relation[relation_id][(member_sequence, row.get("osm_way_id", ""))].append(row)
    for relation_id, ways in ways_by_relation.items():
        ordered_ways = sorted(ways.items())
        previous_end: tuple[float, float] | None = None
        previous_way_id = ""
        previous_member_sequence: int | None = None
        for (member_sequence, way_id), rows in ordered_ways:
            rows.sort(key=lambda row: as_int(row.get("segment_sequence")) or 0)
            first = (as_float(rows[0].get("start_latitude")), as_float(rows[0].get("start_longitude")))
            last = (as_float(rows[-1].get("end_latitude")), as_float(rows[-1].get("end_longitude")))
            if previous_end is not None and first[0] is not None and first[1] is not None:
                gap = distance_m(previous_end[0], previous_end[1], first[0], first[1])
                if gap > MAX_WAY_GAP_M:
                    route = direction_by_relation.get(relation_id, {})
                    gap_row = {
                        "line_id": route.get("line_id", rows[0].get("line_id", "")),
                        "osm_relation_id": relation_id,
                        "left_way_id": previous_way_id,
                        "right_way_id": way_id,
                        "left_member_sequence": previous_member_sequence,
                        "right_member_sequence": member_sequence,
                        "gap_m": round(gap, 2),
                    }
                    gaps.append(gap_row)
                    add_issue("High", "way_continuity_gap", "Rupture entre deux ways consécutifs; aucun segment de raccord n'est créé.", line_id=gap_row["line_id"], relation=relation_id, object_id=f"{previous_way_id}->{way_id}", value=gap_row["gap_m"])
            previous_end = last if last[0] is not None and last[1] is not None else None
            previous_way_id = way_id
            previous_member_sequence = member_sequence
    check("geometry", "Points source Silver préservés", coordinate_errors == 0, f"extrémités différentes ou absentes={coordinate_errors}")
    check("geometry", "Géométries présentes", bool(segments), f"segments={len(segments)}")
    check("continuity", "Ruptures > 100 m", not gaps, f"ruptures={len(gaps)}")

    geojson_path = GOLD_DIR / "route_segments.geojson"
    try:
        geojson = json.loads(geojson_path.read_text(encoding="utf-8"))
        features = geojson.get("features", [])
        geojson_valid = (
            geojson.get("type") == "FeatureCollection"
            and len(features) == len(segments)
            and all(feature.get("geometry", {}).get("type") == "LineString" for feature in features)
        )
    except (OSError, json.JSONDecodeError, AttributeError):
        features = []
        geojson_valid = False
    check("geometry", "Export GeoJSON cohérent avec route_segments.csv", geojson_valid, f"CSV={len(segments)}; GeoJSON={len(features)}")
    if not geojson_valid:
        add_issue("High", "geojson_export_mismatch", "Export GeoJSON absent, invalide ou différent de route_segments.csv.", value=f"CSV={len(segments)}; GeoJSON={len(features)}")

    coordinate_issue_categories = {"incomplete_coordinate", "invalid_coordinate", "segment_coordinate_missing", "segment_coordinate_invalid", "stop_node_coordinate_difference", "coordinate_source_difference"}
    coordinate_issues = sum(issue["category"] in coordinate_issue_categories for issue in issues)
    provenance_issues = sum(issue["category"] == "station_provenance_missing" for issue in issues)
    terminal_issues = sum(issue["category"] in {"origin_name_difference", "terminus_name_difference"} for issue in issues)
    stop_sequence_issues = sum(issue["category"] == "stop_sequence_discontinuity" for issue in issues)
    check("coordinates", "Coordonnées présentes valides et cohérentes", coordinate_issues == 0, f"écarts ou valeurs invalides={coordinate_issues}")
    check("terminus", "Origine et terminus comparés aux arrêts extrêmes", terminal_issues == 0, f"différences de libellé à revoir={terminal_issues}")
    check("provenance", "Provenance HTML présente", provenance_issues == 0, f"stations sans provenance={provenance_issues}")
    check("sequences", "Séquences d'arrêts OSM continues", stop_sequence_issues == 0, f"relations en anomalie={stop_sequence_issues}")

    stats = {
        "line_count": len(lines),
        "station_count": len(stations),
        "direction_count": len(directions),
        "direction_stop_count": len(direction_stops),
        "linked_object_count": len(objects),
        "segment_count": len(segments),
        "unresolved_count": len(gold.get("unresolved_reconciliation", [])),
        "gaps": gaps,
        "checks": checks,
        "issues": issues,
    }
    return issues, stats


def write_report(stats: dict[str, Any]) -> None:
    issues = stats["issues"]
    counts = {severity: sum(issue["severity"] == severity for issue in issues) for severity in ("Critical", "High", "Medium", "Low")}
    lines = [
        "# Validation du réseau de référence CasaTram AI",
        "",
        "Ce rapport contrôle la structure des itinéraires pour préparer la simulation GPS. Il n'analyse pas les correspondances entre lignes.",
        "",
        "## Résumé",
        "",
        f"- Lignes : {stats['line_count']} ; stations de référence : {stats['station_count']}.",
        f"- Relations/directions : {stats['direction_count']} ; arrêts directionnels : {stats['direction_stop_count']}.",
        f"- Objets OSM associés : {stats['linked_object_count']} ; segments de ways : {stats['segment_count']}.",
        f"- Cas de réconciliation non résolus : {stats['unresolved_count']} (conservés séparément).",
        f"- État de préparation : {'à examiner' if counts['Critical'] or counts['High'] or counts['Medium'] else 'structurellement cohérent'}; une préparation structurelle ne certifie pas les temps de trajet.",
        f"- Anomalies : Critical={counts['Critical']}, High={counts['High']}, Medium={counts['Medium']}, Low={counts['Low']}.",
        "",
        "## Contrôles",
        "",
        "| Catégorie | Contrôle | Résultat | Détail |",
        "|---|---|---|---|",
    ]
    for item in stats["checks"]:
        lines.append(f"| {item['category']} | {item['label']} | {'OK' if item['passed'] else 'À examiner'} | {item['detail']} |")
    lines.extend(["", "## Ruptures géographiques détectées", ""])
    if stats["gaps"]:
        lines.extend([
            "| Ligne | Relation | Way précédent | Way suivant | Membres | Écart (m) |",
            "|---|---:|---:|---:|---:|---:|",
        ])
        for gap in stats["gaps"]:
            lines.append(
                f"| {gap['line_id']} | {gap['osm_relation_id']} | {gap['left_way_id']} | {gap['right_way_id']} | "
                f"{gap['left_member_sequence']} → {gap['right_member_sequence']} | {gap['gap_m']} |"
            )
    else:
        lines.append("Aucune rupture supérieure au seuil de 100 m détectée.")
    lines.extend(["", "## Anomalies à examiner", ""])
    if issues:
        for issue in issues:
            identity = ", ".join(value for value in (issue["line_id"], issue["station_name"], issue["osm_relation_id"], issue["osm_object_id"]) if value)
            lines.append(f"- **{issue['severity']} / {issue['category']}** ({identity}): {issue['description']} Valeur : `{issue['observed_value']}`.")
    else:
        lines.append("Aucune anomalie détectée par ces contrôles structurels.")
    lines.extend([
        "",
        "## Limites et interprétation",
        "",
        "Les segments représentent des paires de coordonnées consécutives à l'intérieur d'un way OSM. Ils ne représentent pas les segments métier entre stations. Les coordonnées et identifiants OSM sont conservés sans correction automatique. Une continuité géométrique acceptable ne certifie pas le service réel. Une rupture est documentée, jamais comblée artificiellement.",
        "",
        "Le contrôle confirme une préparation structurelle, pas la précision opérationnelle d'une simulation. Les relations OSM et les rapprochements HTML restent dépendants de leurs sources et décisions Silver.",
        "",
    ])
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    gold = {name: read_csv(path) for name, path in GOLD_FILES.items()}
    silver = {name: read_csv(path) for name, path in SILVER_FILES.items()}
    gold["unresolved_reconciliation"] = read_csv(GOLD_DIR / "unresolved_reconciliation.csv")
    issues, stats = validate_network(gold, silver)
    write_csv(ISSUES_PATH, issues, ISSUE_FIELDS)
    write_report(stats)
    print(f"Rapport de validation : {REPORT_PATH.relative_to(ROOT)}")
    print(f"Anomalies : {ISSUES_PATH.relative_to(ROOT)} ({len(issues)})")
    print(
        f"Lignes={stats['line_count']}; stations={stats['station_count']}; directions={stats['direction_count']}; "
        f"arrêts={stats['direction_stop_count']}; objets associés={stats['linked_object_count']}; segments={stats['segment_count']}"
    )
    return 1 if any(issue["severity"] == "Critical" for issue in issues) else 0


if __name__ == "__main__":
    raise SystemExit(main())

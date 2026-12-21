"""Build a provisional, traceable CasaTram reference network from Silver.

Only deterministic name-rule decisions are linked. Fuzzy and positional
candidates remain unresolved. No cross-line connection analysis is performed.
"""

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
REF_DIR = ROOT / "data" / "silver" / "reference"
OSM_DIR = ROOT / "data" / "silver" / "osm"
RECON_DIR = ROOT / "data" / "silver" / "reconciliation"
OUT_DIR = ROOT / "data" / "gold" / "network"
REPORT = ROOT / "reports" / "gold" / "reference_network_report.md"

EXPECTED_LINES = ("T1", "T2", "T3", "T4")
ACCEPTED_DECISIONS = {"AUTO_MATCH", "AUTO_MATCH_TERMINUS", "AUTO_MATCH_MULTILINGUAL", "CONFIRMED_MATCH"}

INPUTS = {
    "lines": REF_DIR / "reference_lines.csv",
    "reference_stops": REF_DIR / "reference_line_stops.csv",
    "routes": OSM_DIR / "osm_routes.csv",
    "osm_stops": OSM_DIR / "osm_line_stops.csv",
    "nodes": OSM_DIR / "osm_nodes.csv",
    "geometry": OSM_DIR / "osm_route_geometry.csv",
    "decisions": RECON_DIR / "reconciliation_decisions.csv",
    "final_reviews": RECON_DIR / "reconciliation_final_decisions.csv",
}


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Fichier requis absent : {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        return [dict(row) for row in csv.DictReader(source)]


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def integer(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return None


def number(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (ValueError, TypeError):
        return None


def normalized_name(value: str) -> str:
    text = unicodedata.normalize("NFKD", value.casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    value = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(value), math.sqrt(max(0.0, 1 - value)))


def internal_station_id(line_id: str, sequence: int) -> str:
    return f"{line_id}-S{sequence:03d}"


def orient_ways_by_connectivity(
    ways: list[tuple[int, str, list[dict[str, str]]]],
    anchor: tuple[float | None, float | None] | None,
) -> list[tuple[int, str, list[dict[str, str]]]]:
    """Orient ordered OSM ways to minimize gaps between consecutive members.

    Silver geometry may begin after the first stop/member of a relation, so
    the first stop is used only to break ties between equally continuous paths.
    """
    if not ways:
        return []

    # State 0 preserves Silver point order; state 1 reverses the way.
    # Optimize total inter-way distance first and anchor distance second.
    costs: list[dict[int, tuple[float, float, int | None]]] = []
    first_costs: dict[int, tuple[float, float, int | None]] = {}
    for orientation in (0, 1):
        points = ways[0][2] if orientation == 0 else list(reversed(ways[0][2]))
        coord = (number(points[0].get("latitude")), number(points[0].get("longitude")))
        anchor_distance = 0.0
        if anchor and None not in (*anchor, *coord):
            anchor_distance = haversine_m(*anchor, *coord)  # type: ignore[arg-type]
        first_costs[orientation] = (0.0, anchor_distance, None)
    costs.append(first_costs)

    for index in range(1, len(ways)):
        current_costs: dict[int, tuple[float, float, int | None]] = {}
        for orientation in (0, 1):
            current = ways[index][2] if orientation == 0 else list(reversed(ways[index][2]))
            current_start = (number(current[0].get("latitude")), number(current[0].get("longitude")))
            candidates: list[tuple[float, float, int]] = []
            for previous_orientation in (0, 1):
                previous_cost = costs[index - 1][previous_orientation]
                previous = ways[index - 1][2] if previous_orientation == 0 else list(reversed(ways[index - 1][2]))
                previous_end = (number(previous[-1].get("latitude")), number(previous[-1].get("longitude")))
                if None in (*previous_end, *current_start):
                    gap = float("inf")
                else:
                    gap = haversine_m(*previous_end, *current_start)  # type: ignore[arg-type]
                candidates.append((previous_cost[0] + gap, previous_cost[1], previous_orientation))
            best = min(candidates)
            current_costs[orientation] = (best[0], best[1], best[2])
        costs.append(current_costs)

    orientation = min((0, 1), key=lambda state: (costs[-1][state][0], costs[-1][state][1], state))
    orientations = [orientation]
    for index in range(len(ways) - 1, 0, -1):
        previous = costs[index][orientations[-1]][2]
        orientations.append(0 if previous is None else previous)
    orientations.reverse()
    return [
        (member_seq, way_id, points if state == 0 else list(reversed(points)))
        for (member_seq, way_id, points), state in zip(ways, orientations)
    ]


def build_network(data: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    lines = data["lines"]
    refs = data["reference_stops"]
    routes = data["routes"]
    stops = data["osm_stops"]
    nodes = data["nodes"]
    geometry = data["geometry"]
    review_by_key = {
        (row.get("line_id", ""), row.get("osm_relation_id", ""), row.get("osm_node_id", ""), row.get("reference_sequence", "")): row
        for row in data["final_reviews"]
        if row.get("review_decision") == "CONFIRMED_MATCH" and row.get("osm_node_id")
    }
    decisions = []
    for source_row in data["decisions"]:
        row = dict(source_row)
        key = (row.get("line_id", ""), row.get("osm_relation_id", ""), row.get("osm_node_id", ""), row.get("reference_sequence", ""))
        reviewed = review_by_key.get(key)
        if reviewed:
            row["decision"] = "CONFIRMED_MATCH"
            row["confidence"] = reviewed.get("confidence", "high_internal_evidence")
            row["evidence"] = reviewed.get("review_evidence", "")
            row["justification"] = reviewed.get("review_justification", "")
        decisions.append(row)

    node_by_id = {row["osm_node_id"]: row for row in nodes}
    refs_by_key: dict[tuple[str, int], dict[str, str]] = {}
    refs_by_line: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in refs:
        seq = integer(row.get("stop_sequence"))
        if seq is None:
            continue
        key = (row.get("line_id", ""), seq)
        refs_by_key[key] = row
        refs_by_line[key[0]].append(row)

    accepted: dict[tuple[str, str, str], dict[str, str]] = {}
    for row in decisions:
        if row.get("decision") not in ACCEPTED_DECISIONS:
            continue
        node_id = row.get("osm_node_id", "").strip()
        if node_id:
            accepted[(row.get("line_id", ""), row.get("osm_relation_id", ""), node_id)] = row

    station_link_counts: dict[tuple[str, int], int] = defaultdict(int)
    for (line_id, _, _), decision in accepted.items():
        seq = integer(decision.get("reference_sequence"))
        if seq is not None:
            station_link_counts[(line_id, seq)] += 1

    station_rows: list[dict[str, Any]] = []
    for line_id in EXPECTED_LINES:
        for ref in sorted(refs_by_line.get(line_id, []), key=lambda r: integer(r.get("stop_sequence")) or 0):
            seq = integer(ref.get("stop_sequence"))
            if seq is None:
                continue
            count = station_link_counts.get((line_id, seq), 0)
            reviewed_count = sum(
                1 for row in accepted.values()
                if row.get("line_id") == line_id
                and integer(row.get("reference_sequence")) == seq
                and row.get("decision") == "CONFIRMED_MATCH"
            )
            station_rows.append({
                "station_ref_id": internal_station_id(line_id, seq),
                "line_id": line_id,
                "html_sequence": seq,
                "reference_name": ref.get("station_name_reference", ""),
                "station_slug": ref.get("station_slug", ""),
                "source_name": ref.get("source_name", ""),
                "source_url": ref.get("source_url", ""),
                "source_status": ref.get("source_status", ""),
                "verification_status": ref.get("verification_status", ""),
                "accepted_osm_link_count": count,
                "reviewed_osm_link_count": reviewed_count,
                "network_status": "linked_by_reviewed_match" if reviewed_count else ("linked_by_name_rule" if count else "unresolved_html_reference"),
                "identity_note": "HTML label; OSM link accepted by deterministic rule or documented review; not official certification.",
            })

    route_by_id = {row.get("osm_relation_id", ""): row for row in routes}
    direction_rows: list[dict[str, Any]] = []
    direction_stop_rows: list[dict[str, Any]] = []
    link_rows: list[dict[str, Any]] = []
    unresolved_decisions = [row for row in decisions if row.get("decision") not in ACCEPTED_DECISIONS]

    stops_by_relation: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in stops:
        stops_by_relation[row.get("osm_relation_id", "")].append(row)
    decisions_by_relation: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in decisions:
        decisions_by_relation[row.get("osm_relation_id", "")].append(row)
    decision_by_stop: dict[tuple[str, str], dict[str, str]] = {}
    for row in decisions:
        relation_id = row.get("osm_relation_id", "")
        node_ids = row.get("osm_node_id", "").strip() or row.get("candidate_osm_node_ids", "")
        for node_id in (value.strip() for value in node_ids.split(";")):
            if node_id:
                decision_by_stop[(relation_id, node_id)] = row

    geometry_segments: list[dict[str, Any]] = []
    geometry_by_way: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for point in geometry:
        key = (
            point.get("osm_relation_id", ""),
            point.get("osm_member_sequence", ""),
            point.get("osm_way_id", ""),
        )
        geometry_by_way[key].append(point)

    geometry_counts: dict[str, int] = defaultdict(int)
    geometry_gaps: list[dict[str, Any]] = []
    for relation_id in sorted(route_by_id):
        route = route_by_id[relation_id]
        line_id = route.get("line_id", "")
        rel_decisions = decisions_by_relation.get(relation_id, [])
        direction_values = {row.get("inferred_direction", "unknown") for row in rel_decisions}
        direction = next(iter(direction_values)) if len(direction_values) == 1 else "unknown"
        direction_rows.append({
            "line_id": line_id,
            "osm_relation_id": relation_id,
            "direction": direction,
            "from_name_osm": route.get("from_name_osm", ""),
            "to_name_osm": route.get("to_name_osm", ""),
            "route_name_osm": route.get("route_name_osm", ""),
            "route_type": route.get("route_type", ""),
            "direction_status": "inferred_from_termini" if direction != "unknown" else "needs_review",
        })

        relation_stops = sorted(
            stops_by_relation.get(relation_id, []),
            key=lambda r: integer(r.get("stop_sequence_extracted")) if integer(r.get("stop_sequence_extracted")) is not None else -1,
        )
        rel_links: dict[str, dict[str, str]] = {
            row.get("osm_node_id", ""): row for row in rel_decisions
            if row.get("decision") in ACCEPTED_DECISIONS and row.get("osm_node_id")
        }
        for stop in relation_stops:
            node_id = stop.get("osm_node_id", "")
            match = rel_links.get(node_id)
            review_match = decision_by_stop.get((relation_id, node_id))
            ref_seq = integer(match.get("reference_sequence")) if match else None
            station_id = internal_station_id(line_id, ref_seq) if ref_seq is not None else ""
            latitude = number(stop.get("latitude"))
            longitude = number(stop.get("longitude"))
            direction_stop_rows.append({
                "line_id": line_id,
                "osm_relation_id": relation_id,
                "direction": direction,
                "direction_sequence": stop.get("stop_sequence_extracted", ""),
                "station_ref_id": station_id,
                "html_sequence": ref_seq if ref_seq is not None else "",
                "html_station_name": match.get("reference_station_name", "") if match else "",
                "osm_node_id": node_id,
                "osm_station_name": stop.get("station_name_osm", ""),
                "member_role": stop.get("member_role", ""),
                "latitude": latitude if latitude is not None else "",
                "longitude": longitude if longitude is not None else "",
                "link_status": match.get("decision", "unresolved") if match else (
                    review_match.get("decision", "unresolved") if review_match else "unresolved"
                ),
                "osm_representation_note": "Objet OSM conservé individuellement; platform/stop_position non fusionnés.",
            })
            if match:
                link_rows.append({
                    "station_ref_id": station_id,
                    "line_id": line_id,
                    "osm_relation_id": relation_id,
                    "direction": direction,
                    "html_sequence": ref_seq,
                    "html_station_name": match.get("reference_station_name", ""),
                    "osm_sequence": stop.get("stop_sequence_extracted", ""),
                    "osm_station_name": stop.get("station_name_osm", ""),
                    "osm_node_id": node_id,
                    "member_role": stop.get("member_role", ""),
                    "latitude": latitude if latitude is not None else "",
                    "longitude": longitude if longitude is not None else "",
                    "decision": match.get("decision", ""),
                    "confidence_label": match.get("confidence", ""),
                "match_evidence": match.get("evidence", ""),
                "match_justification": match.get("justification", ""),
                })

        ways = []
        for (rel, member_seq, way_id), points in geometry_by_way.items():
            if rel != relation_id:
                continue
            ordered = sorted(points, key=lambda p: integer(p.get("point_sequence")) or 0)
            if len(ordered) < 2:
                continue
            ways.append((integer(member_seq) or 0, way_id, ordered))
        ways.sort(key=lambda item: (item[0], item[1]))
        first_stop = relation_stops[0] if relation_stops else None
        first_stop_coords = (
            (number(first_stop.get("latitude")), number(first_stop.get("longitude")))
            if first_stop else None
        )
        oriented_ways = orient_ways_by_connectivity(ways, first_stop_coords)
        previous_end: tuple[float, float] | None = None
        previous_way_id = ""
        for member_seq, way_id, oriented_points in oriented_ways:
            start = (number(oriented_points[0].get("latitude")), number(oriented_points[0].get("longitude")))
            if previous_end is not None and None not in (*previous_end, *start):
                gap = haversine_m(*previous_end, *start)  # type: ignore[arg-type]
                if gap > 100:
                    geometry_gaps.append({
                        "line_id": line_id, "osm_relation_id": relation_id,
                        "left_way_id": previous_way_id,
                        "right_way_id": way_id,
                        "gap_m": round(gap, 2),
                        "note": "Rupture after continuity-based orientation; no artificial connector created.",
                    })
            tail_lat = number(oriented_points[-1].get("latitude"))
            tail_lon = number(oriented_points[-1].get("longitude"))
            if tail_lat is not None and tail_lon is not None:
                previous_end = (tail_lat, tail_lon)
            previous_way_id = way_id
        for member_seq, way_id, ordered in oriented_ways:
            for first, second in zip(ordered, ordered[1:]):
                lat1, lon1 = number(first.get("latitude")), number(first.get("longitude"))
                lat2, lon2 = number(second.get("latitude")), number(second.get("longitude"))
                if None in (lat1, lon1, lat2, lon2):
                    continue
                geometry_counts[relation_id] += 1
                geometry_segments.append({
                    "segment_id": f"{relation_id}-SEG-{geometry_counts[relation_id]:04d}",
                    "line_id": line_id,
                    "osm_relation_id": relation_id,
                    "direction": direction,
                    "segment_sequence": geometry_counts[relation_id],
                    "osm_member_sequence": member_seq,
                    "osm_way_id": way_id,
                    "point_sequence_start": first.get("point_sequence", ""),
                    "point_sequence_end": second.get("point_sequence", ""),
                    "start_latitude": lat1,
                    "start_longitude": lon1,
                    "end_latitude": lat2,
                    "end_longitude": lon2,
                    "length_m": round(haversine_m(lat1, lon1, lat2, lon2), 2),
                })

    linked_objects_by_station: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for linked_object in link_rows:
        if linked_object.get("station_ref_id"):
            linked_objects_by_station[linked_object["station_ref_id"]].append(linked_object)
    for station in station_rows:
        linked_objects = linked_objects_by_station.get(station["station_ref_id"], [])
        station["osm_node_ids"] = ";".join(sorted({row["osm_node_id"] for row in linked_objects}))
        station["osm_coordinate_points_json"] = json.dumps([
            {
                "osm_node_id": row["osm_node_id"],
                "osm_relation_id": row["osm_relation_id"],
                "direction": row["direction"],
                "latitude": row["latitude"],
                "longitude": row["longitude"],
            }
            for row in linked_objects
            if row["latitude"] != "" and row["longitude"] != ""
        ], ensure_ascii=False, separators=(",", ":"))

    return {
        "station_rows": station_rows,
        "direction_rows": direction_rows,
        "direction_stop_rows": direction_stop_rows,
        "link_rows": link_rows,
        "geometry_segments": geometry_segments,
        "geometry_gaps": geometry_gaps,
        "unresolved_decisions": unresolved_decisions,
        "geometry_counts": dict(geometry_counts),
        "refs_by_line": refs_by_line,
        "routes": routes,
        "stops": stops,
        "geometry": geometry,
    }


def write_outputs(result: dict[str, Any], data: dict[str, list[dict[str, str]]]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_DIR / "reference_lines.csv", data["lines"], list(data["lines"][0].keys()))
    write_csv(OUT_DIR / "reference_stations.csv", result["station_rows"], [
        "station_ref_id", "line_id", "html_sequence", "reference_name", "station_slug",
        "source_name", "source_url", "source_status", "verification_status",
        "accepted_osm_link_count", "reviewed_osm_link_count", "osm_node_ids", "osm_coordinate_points_json",
        "network_status", "identity_note",
    ])
    write_csv(OUT_DIR / "line_directions.csv", result["direction_rows"], [
        "line_id", "osm_relation_id", "direction", "from_name_osm", "to_name_osm",
        "route_name_osm", "route_type", "direction_status",
    ])
    write_csv(OUT_DIR / "direction_stops.csv", result["direction_stop_rows"], [
        "line_id", "osm_relation_id", "direction", "direction_sequence", "station_ref_id",
        "html_sequence", "html_station_name", "osm_node_id", "osm_station_name", "member_role",
        "latitude", "longitude", "link_status", "osm_representation_note",
    ])
    write_csv(OUT_DIR / "station_osm_objects.csv", result["link_rows"], [
        "station_ref_id", "line_id", "osm_relation_id", "direction", "html_sequence",
        "html_station_name", "osm_sequence", "osm_station_name", "osm_node_id", "member_role",
        "latitude", "longitude", "decision", "confidence_label", "match_evidence",
        "match_justification",
    ])
    segment_fields = [
        "segment_id", "line_id", "osm_relation_id", "direction", "segment_sequence", "osm_member_sequence",
        "osm_way_id", "point_sequence_start", "point_sequence_end", "start_latitude",
        "start_longitude", "end_latitude", "end_longitude", "length_m",
    ]
    write_csv(OUT_DIR / "route_segments.csv", result["geometry_segments"], segment_fields)
    write_csv(OUT_DIR / "unresolved_reconciliation.csv", result["unresolved_decisions"], list(result["unresolved_decisions"][0].keys()) if result["unresolved_decisions"] else [
        "line_id", "osm_relation_id", "inferred_direction", "reference_sequence",
        "reference_station_name", "osm_sequence", "osm_station_name", "osm_node_id",
        "original_match_status", "decision", "confidence", "evidence", "justification",
        "candidate_osm_node_ids",
    ])

    features = []
    for segment in result["geometry_segments"]:
        features.append({
            "type": "Feature",
            "properties": {key: segment[key] for key in (
                "segment_id", "line_id", "osm_relation_id", "direction", "segment_sequence", "osm_way_id", "length_m"
            )},
            "geometry": {
                "type": "LineString",
                "coordinates": [
                    [segment["start_longitude"], segment["start_latitude"]],
                    [segment["end_longitude"], segment["end_latitude"]],
                ],
            },
        })
    (OUT_DIR / "route_segments.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def write_report(result: dict[str, Any], data: dict[str, list[dict[str, str]]]) -> None:
    line_ids = {row.get("line_id", "") for row in data["lines"]}
    routes_per_line: dict[str, int] = defaultdict(int)
    for route in result["routes"]:
        routes_per_line[route.get("line_id", "")] += 1

    report = [
        "# CasaTram AI — réseau de référence",
        "",
        "> Réseau provisoire construit à partir des données Silver HTML et OSM. Aucun contrôle ou rapprochement de correspondances entre lignes n'est effectué ici.",
        "",
        "## Résumé",
        "",
        f"- Lignes présentes : {', '.join(sorted(line_ids))}.",
        f"- Stations de référence : {len(result['station_rows'])}.",
        f"- Relations OSM / directions : {len(result['direction_rows'])}.",
        f"- Arrêts ordonnés des relations : {len(result['direction_stop_rows'])}.",
        f"- Liens HTML-OSM acceptés (règle automatique ou revue documentée) : {len(result['link_rows'])}.",
        f"- Segments entre points consécutifs des ways : {len(result['geometry_segments'])}.",
        f"- Cas de réconciliation non résolus conservés : {len(result['unresolved_decisions'])}.",
        "",
        "## Relations et directions OSM",
        "",
        "| Ligne | Relations présentes |",
        "|---|---:|",
    ]
    for line_id in EXPECTED_LINES:
        report.append(f"| {line_id} | {routes_per_line[line_id]} |")

    report.extend(["", "## Ruptures géographiques entre ways", ""])
    if result["geometry_gaps"]:
        report.extend([
            "| Ligne | Relation OSM | Way précédent | Way suivant | Écart (m) |",
            "|---|---:|---:|---:|---:|",
        ])
        for gap in result["geometry_gaps"]:
            report.append(
                f"| {gap['line_id']} | {gap['osm_relation_id']} | {gap['left_way_id']} | "
                f"{gap['right_way_id']} | {gap['gap_m']} |"
            )
    else:
        report.append("Aucune rupture supérieure au seuil de contrôle de 100 m n'a été détectée.")

    report.extend([
        "",
        "## Interprétation géographique",
        "",
        "- `route_segments.csv` contient les tronçons entre deux coordonnées consécutives à l'intérieur d'un way OSM; ce ne sont pas des segments métier entre stations.",
        "- Les coordonnées exportées sont celles des points OSM; les ways ne sont pas raccordés artificiellement.",
        "- `unresolved_reconciliation.csv` conserve séparément les liens qui ne satisfont pas les règles déterministes.",
        "- Les noms HTML sont une référence secondaire; les liens automatiques HTML–OSM ne certifient pas l'identité terrain.",
        "",
    ])
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(report), encoding="utf-8")

def main() -> int:
    data = {name: read_csv(path) for name, path in INPUTS.items()}
    if not data["lines"] or not data["reference_stops"]:
        raise ValueError("Les fichiers de référence HTML sont vides.")
    result = build_network(data)
    write_outputs(result, data)
    write_report(result, data)
    print(f"Réseau provisoire construit dans : {OUT_DIR.relative_to(ROOT)}")
    print(f"Rapport de cohérence : {REPORT.relative_to(ROOT)}")
    print(f"Associations HTML-OSM acceptées (automatiques et revue) : {len(result['link_rows'])}")
    print(f"Arrêts directionnels : {len(result['direction_stop_rows'])}; segments : {len(result['geometry_segments'])}")
    print(f"Cas de réconciliation non résolus conservés : {len(result['unresolved_decisions'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

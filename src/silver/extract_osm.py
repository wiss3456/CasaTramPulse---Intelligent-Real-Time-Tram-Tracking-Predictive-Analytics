"""Extract the Bronze OSM export into traceable Silver tables.

This step preserves source identifiers and records OSM member order as-is.
It does not correct station names or claim that the member order is the
official passenger-service order.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
INPUT_FILE = ROOT / "data" / "bronze" / "osm" / "osm_casablanca_tram.json"
OUTPUT_DIR = ROOT / "data" / "silver" / "osm"
REPORT_FILE = ROOT / "reports" / "silver" / "osm_extraction_report.json"


def load_osm_data() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not INPUT_FILE.is_file():
        raise FileNotFoundError(f"Fichier Bronze introuvable : {INPUT_FILE}")
    with INPUT_FILE.open("r", encoding="utf-8") as stream:
        data = json.load(stream)
    elements = data.get("elements") if isinstance(data, dict) else None
    if not isinstance(elements, list):
        raise ValueError("Le JSON doit contenir une liste 'elements'.")
    if not all(isinstance(item, dict) for item in elements):
        raise ValueError("Chaque élément OSM doit être un objet JSON.")
    return data, elements


def _tags(element: dict[str, Any]) -> dict[str, Any]:
    tags = element.get("tags", {})
    return tags if isinstance(tags, dict) else {}


def build_tables(elements: list[dict[str, Any]]) -> tuple[dict[str, pd.DataFrame], dict[str, int]]:
    nodes = [item for item in elements if item.get("type") == "node"]
    relations = [item for item in elements if item.get("type") == "relation"]
    node_by_id = {item.get("id"): item for item in nodes if item.get("id") is not None}

    node_rows = []
    for node in nodes:
        tags = _tags(node)
        node_rows.append({
            "osm_node_id": node.get("id"),
            "latitude": node.get("lat"),
            "longitude": node.get("lon"),
            "name": tags.get("name"),
            "ref": tags.get("ref"),
            "railway": tags.get("railway"),
            "public_transport": tags.get("public_transport"),
            "tags_json": json.dumps(tags, ensure_ascii=False, sort_keys=True),
        })

    route_rows = []
    stop_rows = []
    geometry_rows = []
    unresolved_members = 0
    for relation in relations:
        tags = _tags(relation)
        relation_id = relation.get("id")
        members = relation.get("members", [])
        if not isinstance(members, list):
            members = []
        route_rows.append({
            "osm_relation_id": relation_id,
            "line_id": tags.get("ref"),
            "route_name_osm": tags.get("name"),
            "route_type": tags.get("route"),
            "from_name_osm": tags.get("from"),
            "to_name_osm": tags.get("to"),
            "network": tags.get("network"),
            "operator": tags.get("operator"),
            "colour": tags.get("colour"),
            "tags_json": json.dumps(tags, ensure_ascii=False, sort_keys=True),
        })

        stop_sequence = 0
        for member_sequence, member in enumerate(members):
            if not isinstance(member, dict):
                unresolved_members += 1
                continue
            member_type = member.get("type")
            member_ref = member.get("ref")
            if member_type == "node" and member.get("role") == "stop":
                node = node_by_id.get(member_ref, {})
                tags_node = _tags(node)
                lat = node.get("lat", member.get("lat"))
                lon = node.get("lon", member.get("lon"))
                if not node and (lat is None or lon is None):
                    unresolved_members += 1
                stop_rows.append({
                    "osm_relation_id": relation_id,
                    "line_id": tags.get("ref"),
                    "osm_member_sequence": member_sequence,
                    "stop_sequence_extracted": stop_sequence,
                    "osm_node_id": member_ref,
                    "member_role": member.get("role"),
                    "station_name_osm": tags_node.get("name"),
                    "station_ref_osm": tags_node.get("ref"),
                    "latitude": lat,
                    "longitude": lon,
                })
                stop_sequence += 1

            # Overpass embeds way geometry inside relation members in this export.
            if member_type == "way":
                geometry = member.get("geometry", [])
                if not isinstance(geometry, list):
                    unresolved_members += 1
                    continue
                for point_sequence, point in enumerate(geometry):
                    if not isinstance(point, dict) or point.get("lat") is None or point.get("lon") is None:
                        unresolved_members += 1
                        continue
                    geometry_rows.append({
                        "osm_relation_id": relation_id,
                        "line_id": tags.get("ref"),
                        "osm_member_sequence": member_sequence,
                        "osm_way_id": member_ref,
                        "point_sequence": point_sequence,
                        "latitude": point["lat"],
                        "longitude": point["lon"],
                    })

    tables = {
        "osm_nodes": pd.DataFrame(node_rows),
        "osm_routes": pd.DataFrame(route_rows),
        "osm_line_stops": pd.DataFrame(stop_rows),
        "osm_route_geometry": pd.DataFrame(geometry_rows),
    }
    counts = {
        "input_elements": len(elements),
        "nodes": len(node_rows),
        "relations": len(route_rows),
        "line_stops": len(stop_rows),
        "route_geometry_points": len(geometry_rows),
        "unresolved_members_or_points": unresolved_members,
        "element_types": dict(Counter(str(item.get("type")) for item in elements)),
    }
    return tables, counts


def save_tables(tables: dict[str, pd.DataFrame]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, frame in tables.items():
        frame.to_csv(OUTPUT_DIR / f"{name}.csv", index=False, encoding="utf-8-sig")
        frame.to_parquet(OUTPUT_DIR / f"{name}.parquet", index=False)


def main() -> None:
    data, elements = load_osm_data()
    tables, counts = build_tables(elements)
    save_tables(tables)
    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "source_file": INPUT_FILE.relative_to(ROOT).as_posix(),
        "osm_timestamp_osm_base": data.get("osm3s", {}).get("timestamp_osm_base"),
        "tables": {name: {"rows": len(frame), "columns": list(frame.columns)} for name, frame in tables.items()},
        "counts": counts,
        "interpretation": {
            "stop_sequence_extracted": "ordre des membres stop dans la relation OSM; pas un ordre officiel validé",
            "station_names": "noms OSM conservés; aucune correction ni comparaison officielle effectuée",
            "geometry": "points des ways intégrés aux membres des relations; ne garantit pas une topologie de réseau routable",
        },
    }
    REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, frame in tables.items():
        print(f"[OK] {name}: {len(frame)} lignes")
    print(f"[INFO] Éléments non résolus/points invalides: {counts['unresolved_members_or_points']}")
    print(f"[OK] Rapport: {REPORT_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

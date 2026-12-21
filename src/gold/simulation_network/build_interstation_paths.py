"""Extrait les géométries de voies entre arrêts consécutifs, sans lignes droites."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from pyproj import Transformer
from shapely import from_wkt
from shapely.geometry import LineString, MultiLineString
from shapely.ops import substring, transform

ROOT = Path(__file__).resolve().parents[3]
OUT_DIR = ROOT / "data" / "gold" / "simulation_network"
REPORT_DIR = ROOT / "reports" / "simulation_network"
PATHS_FILE = OUT_DIR / "direction_paths.parquet"
PROJECTED_FILE = OUT_DIR / "projected_stops.parquet"
DIRECTION_STATUS_FILE = OUT_DIR / "direction_validation.parquet"
TARGET = OUT_DIR / "interstation_paths.parquet"
REPORT = REPORT_DIR / "interstation_build_report.md"
METRIC_CRS = "EPSG:32629"
TO_METRIC = Transformer.from_crs("EPSG:4326", METRIC_CRS, always_xy=True).transform
TO_WGS84 = Transformer.from_crs(METRIC_CRS, "EPSG:4326", always_xy=True).transform


def metric_line(geometry: Any) -> LineString:
    if not isinstance(geometry, LineString):
        raise ValueError("Un parcours discontinu (MultiLineString) ne peut pas produire d'interstations VALID")
    return transform(TO_METRIC, geometry)


def extract_section(line: LineString, start_m: float, end_m: float) -> LineString:
    """Extrait une portion curviligne, en refusant les mesures nulles ou inversées."""
    if not (0 <= start_m < end_m <= line.length):
        raise ValueError(f"Mesures interstations invalides : {start_m} -> {end_m} (longueur {line.length})")
    section = substring(line, start_m, end_m)
    if not isinstance(section, LineString) or section.is_empty or section.length <= 0:
        raise ValueError("La portion interstation est vide ou de longueur nulle")
    return section


def build_interstations() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    paths = pd.read_parquet(PATHS_FILE).to_dict("records")
    stops = pd.read_parquet(PROJECTED_FILE).to_dict("records")
    statuses = pd.read_parquet(DIRECTION_STATUS_FILE).to_dict("records")
    status_by_id = {str(row["osm_relation_id"]): row for row in statuses}
    stops_by_id: dict[str, list[dict[str, Any]]] = {}
    for row in stops:
        stops_by_id.setdefault(str(row["osm_relation_id"]), []).append(row)
    output: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for path in paths:
        relation_id = str(path["osm_relation_id"])
        direction_status = status_by_id.get(relation_id, {}).get("simulation_status", "UNUSABLE")
        if direction_status != "VALID" or path["geometry_status"] != "VALID":
            issues.append({"osm_relation_id": relation_id, "line_id": path["line_id"],
                           "issue": "direction_not_validated_for_simulation", "detail": direction_status})
            continue
        geometry = from_wkt(str(path["geometry_wkt"]))
        line = metric_line(geometry)
        ordered = sorted(stops_by_id.get(relation_id, []), key=lambda row: int(row["direction_sequence"]))
        for first, second in zip(ordered, ordered[1:]):
            if (first.get("validation_status") != "VALID"
                    or second.get("validation_status") != "VALID"):
                issues.append({"osm_relation_id": relation_id, "line_id": path["line_id"],
                               "issue": "stop_projection_requires_review",
                               "detail": f"{first['osm_node_id']} -> {second['osm_node_id']}"})
                continue
            start = float(first["projected_distance_m"])
            end = float(second["projected_distance_m"])
            base = {"line_id": path["line_id"], "osm_relation_id": relation_id,
                    "direction": path["direction"], "from_osm_node_id": first["osm_node_id"],
                    "to_osm_node_id": second["osm_node_id"],
                    "from_station_ref_id": first["station_ref_id"], "to_station_ref_id": second["station_ref_id"],
                    "from_sequence": int(first["direction_sequence"]),
                    "to_sequence": int(second["direction_sequence"]),
                    "start_distance_m": round(start, 3), "end_distance_m": round(end, 3)}
            if end <= start:
                issues.append({"osm_relation_id": relation_id, "line_id": path["line_id"],
                               "issue": "non_positive_interstation_distance", "detail": f"{start} -> {end}"})
                continue
            try:
                section = extract_section(line, start, end)
            except ValueError:
                issues.append({"osm_relation_id": relation_id, "line_id": path["line_id"],
                               "issue": "empty_interstation_geometry", "detail": f"{start} -> {end}"})
                continue
            gps_section = transform(TO_WGS84, section)
            output.append({**base, "length_m": round(section.length, 3), "geometry_wkt": gps_section.wkt,
                           "validation_status": "VALID", "source": "Gold route segments + projected OSM stops",
                           "metric_crs": METRIC_CRS})
    return output, issues


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    rows, issues = build_interstations()
    pd.DataFrame(rows).to_parquet(TARGET, index=False)
    lines = ["# Construction des parcours interstations", "",
             f"Parcours interstations produits : {len(rows)}.",
             f"Relations ou paires exclues/documentées : {len(issues)}.", "",
             "Les géométries sont des sous-chaînes du tracé OSM en projection métrique; aucune ligne droite entre quais n'est créée.", ""]
    if issues:
        lines.extend(["## Points à examiner", ""])
        lines.extend(f"- {item['line_id']} / relation {item['osm_relation_id']} : {item['issue']} ({item['detail']})." for item in issues)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Interstations valides : {len(rows)}; cas exclus/documentés : {len(issues)}")
    print(f"Parquet : {TARGET}\nRapport : {REPORT}")


if __name__ == "__main__":
    main()

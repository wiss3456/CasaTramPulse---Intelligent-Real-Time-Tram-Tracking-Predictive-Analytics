"""Projette les arrêts OSM sur chaque parcours et évalue leur ordre."""

from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd
from pyproj import Transformer
from shapely import from_wkt
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import transform

ROOT = Path(__file__).resolve().parents[3]
GOLD_DIR = ROOT / "data" / "gold" / "network"
OUT_DIR = ROOT / "data" / "gold" / "simulation_network"
REPORT_DIR = ROOT / "reports" / "simulation_network"
STOPS_FILE = GOLD_DIR / "direction_stops.csv"
PATHS_FILE = OUT_DIR / "direction_paths.parquet"
PROJECTED_FILE = OUT_DIR / "projected_stops.parquet"
DIRECTION_STATUS_FILE = OUT_DIR / "direction_validation.parquet"
REPORT_FILE = REPORT_DIR / "station_projection_report.md"
METRIC_CRS = "EPSG:32629"
TO_METRIC = Transformer.from_crs("EPSG:4326", METRIC_CRS, always_xy=True).transform
TO_WGS84 = Transformer.from_crs(METRIC_CRS, "EPSG:4326", always_xy=True).transform
MAX_PROJECTION_DISTANCE_M = 50.0
AMBIGUITY_DISTANCE_DELTA_M = 5.0
AMBIGUITY_MEASURE_SEPARATION_M = 100.0
ORDER_TOLERANCE_M = 0.05


def read_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Fichier requis absent : {path}")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def metric_parts(geometry: Any) -> list[LineString]:
    if isinstance(geometry, LineString):
        parts = [geometry]
    elif isinstance(geometry, MultiLineString):
        parts = list(geometry.geoms)
    else:
        raise ValueError(f"Type de géométrie non pris en charge : {geometry.geom_type}")
    return [transform(TO_METRIC, part) for part in parts if len(part.coords) >= 2]


def projection_candidates(parts: list[LineString], longitude: float, latitude: float) -> list[dict[str, float]]:
    point = transform(TO_METRIC, Point(longitude, latitude))
    candidates: list[dict[str, float]] = []
    part_offset = 0.0
    for part in parts:
        coords = list(part.coords)
        edge_offset = 0.0
        for index, (a, b) in enumerate(zip(coords, coords[1:])):
            edge = LineString([a, b])
            local_measure = edge.project(point)
            projected = edge.interpolate(local_measure)
            candidates.append({"measure": part_offset + edge_offset + local_measure,
                               "distance": point.distance(projected), "x": projected.x, "y": projected.y,
                               "edge_index": float(index)})
            edge_offset += edge.length
        part_offset += part.length
    candidates.sort(key=lambda item: (item["distance"], item["measure"]))
    deduped: list[dict[str, float]] = []
    for candidate in candidates:
        if not any(abs(candidate["measure"] - prior["measure"]) < 0.05 for prior in deduped):
            deduped.append(candidate)
    if not deduped:
        return []
    best = deduped[0]["distance"]
    return [item for item in deduped if item["distance"] <= best + AMBIGUITY_DISTANCE_DELTA_M]


def choose_monotonic(candidates_by_stop: list[list[dict[str, float]]]) -> tuple[list[dict[str, float]], bool]:
    """Choisit globalement les projections les plus proches en respectant l'ordre."""
    if not candidates_by_stop or any(not candidates for candidates in candidates_by_stop):
        return [], False
    costs: list[list[float]] = [[c["distance"] for c in candidates_by_stop[0]]]
    parents: list[list[int]] = [[-1] * len(candidates_by_stop[0])]
    for i in range(1, len(candidates_by_stop)):
        current_costs, current_parents = [], []
        for current in candidates_by_stop[i]:
            options = []
            for j, previous in enumerate(candidates_by_stop[i - 1]):
                # Un recul n'est jamais autorisé : contrainte stricte.
                if current["measure"] <= previous["measure"] + ORDER_TOLERANCE_M:
                    options.append(math.inf)
                else:
                    options.append(costs[-1][j] + current["distance"])
            best_index = min(range(len(options)), key=options.__getitem__)
            current_costs.append(options[best_index])
            current_parents.append(best_index)
        costs.append(current_costs)
        parents.append(current_parents)
    index = min(range(len(costs[-1])), key=costs[-1].__getitem__)
    if not math.isfinite(costs[-1][index]):
        return [], False
    chosen = [candidates_by_stop[-1][index]]
    for i in range(len(candidates_by_stop) - 1, 0, -1):
        index = parents[i][index]
        chosen.append(candidates_by_stop[i - 1][index])
    chosen.reverse()
    monotonic = all(right["measure"] > left["measure"] + ORDER_TOLERANCE_M
                    for left, right in zip(chosen, chosen[1:]))
    return chosen, monotonic


def project_all() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    paths = pd.read_parquet(PATHS_FILE).to_dict("records")
    stops = read_rows(STOPS_FILE)
    by_relation: dict[str, list[dict[str, str]]] = defaultdict(list)
    for stop in stops:
        by_relation[stop["osm_relation_id"]].append(stop)
    path_by_relation = {str(path["osm_relation_id"]): path for path in paths}
    output: list[dict[str, Any]] = []
    direction_rows: list[dict[str, Any]] = []

    for relation_id, route_stops in sorted(by_relation.items(), key=lambda pair: int(pair[0])):
        path = path_by_relation.get(relation_id)
        if path is None:
            for stop in route_stops:
                output.append({**stop, "projected_longitude": None, "projected_latitude": None,
                               "projected_distance_m": None, "offset_from_route_m": None,
                               "projection_ambiguous": True, "validation_status": "UNUSABLE"})
            direction_rows.append({"line_id": route_stops[0]["line_id"], "osm_relation_id": relation_id,
                                   "direction": route_stops[0]["direction"], "simulation_status": "UNUSABLE",
                                   "reason": "route_geometry_missing", "stop_count": len(route_stops)})
            continue
        geometry = from_wkt(str(path["geometry_wkt"]))
        parts = metric_parts(geometry)
        route_stops.sort(key=lambda row: (int(row["direction_sequence"]), int(row["html_sequence"] or 0)))
        candidates_by_stop = [projection_candidates(parts, float(stop["longitude"]), float(stop["latitude"]))
                              for stop in route_stops]
        chosen, monotonic = choose_monotonic(candidates_by_stop)
        ambiguous_count = 0
        far_count = 0
        for i, (stop, candidates) in enumerate(zip(route_stops, candidates_by_stop)):
            selected = chosen[i] if len(chosen) == len(route_stops) else (candidates[0] if candidates else None)
            ambiguous = bool(candidates and any(
                abs(item["measure"] - candidates[0]["measure"]) >= AMBIGUITY_MEASURE_SEPARATION_M
                for item in candidates[1:]
            ))
            if ambiguous:
                ambiguous_count += 1
            offset_m = selected["distance"] if selected else math.inf
            if offset_m > MAX_PROJECTION_DISTANCE_M:
                far_count += 1
            projected = transform(TO_WGS84, Point(selected["x"], selected["y"])) if selected else None
            point_status = "VALID" if selected and offset_m <= MAX_PROJECTION_DISTANCE_M and not ambiguous else "REVIEW"
            output.append({
                **stop,
                "projected_longitude": projected.x if projected else None,
                "projected_latitude": projected.y if projected else None,
                "projected_distance_m": round(selected["measure"], 3) if selected else None,
                "offset_from_route_m": round(offset_m, 3) if selected else None,
                "projection_ambiguous": ambiguous,
                "candidate_projection_count": len(candidates),
                "validation_status": point_status,
            })
        # Une projection sans solution globale ordonnée ne peut pas être déclarée VALID.
        geometry_status = str(path["geometry_status"])
        status = "VALID"
        reasons = []
        if geometry_status != "VALID":
            status = "REVIEW"
            reasons.append("route_geometry_has_discontinuity_or_invalid_segment")
        if not monotonic:
            status = "REVIEW"
            reasons.append("stop_projections_not_strictly_increasing")
        if len(chosen) != len(route_stops):
            status = "REVIEW"
            reasons.append("no_feasible_global_monotonic_projection")
        if far_count:
            status = "REVIEW"
            reasons.append(f"{far_count}_stops_more_than_{MAX_PROJECTION_DISTANCE_M:g}m_from_route")
        if ambiguous_count:
            status = "REVIEW"
            reasons.append(f"{ambiguous_count}_ambiguous_projections")
        # Vérification des terminus : éloignement le long de la voie signalé,
        # mais aucune coordonnée n'est forcée à 0 ou à la longueur totale.
        if len(chosen) == len(route_stops) and len(chosen) >= 2:
            lead_offset = chosen[0]["measure"]
            tail_offset = float(path["length_m"]) - chosen[-1]["measure"]
            if lead_offset < -1 or tail_offset < -1:
                status = "REVIEW"
                reasons.append("stop_outside_route_measure")
        else:
            lead_offset = None
            tail_offset = None
        direction_rows.append({"line_id": path["line_id"], "osm_relation_id": relation_id,
                               "direction": path["direction"], "simulation_status": status,
                               "geometry_status": geometry_status, "stop_order_status": "VALID" if monotonic else "REVIEW",
                               "stop_count": len(route_stops), "far_stop_count": far_count,
                               "ambiguous_projection_count": ambiguous_count,
                               "reason": ";".join(reasons) if reasons else "all_projection_and_order_checks_passed",
                               "length_m": path["length_m"],
                               "start_stop_chainage_m": lead_offset,
                               "end_stop_remaining_m": tail_offset})
    return output, direction_rows


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    projected, directions = project_all()
    pd.DataFrame(projected).to_parquet(PROJECTED_FILE, index=False)
    pd.DataFrame(directions).to_parquet(DIRECTION_STATUS_FILE, index=False)
    lines = ["# Projection des arrêts sur les parcours", "",
             f"Projection calculée en {METRIC_CRS}; seuil de revue : {MAX_PROJECTION_DISTANCE_M:.0f} m.", "",
             "| Ligne | Relation | Direction | Arrêts | Éloignés | Ambigus | Ordre | Statut simulation | Motif |",
             "|---|---:|---|---:|---:|---:|---|---|---|"]
    for row in directions:
        lines.append(f"| {row['line_id']} | {row['osm_relation_id']} | {row['direction']} | {row['stop_count']} | {row.get('far_stop_count', 0)} | {row.get('ambiguous_projection_count', 0)} | {row.get('stop_order_status', 'N/A')} | {row['simulation_status']} | {row['reason']} |")
    REPORT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Arrêts projetés : {len(projected)}; directions : "
          f"{dict(pd.Series([row['simulation_status'] for row in directions]).value_counts())}")
    print(f"Sorties : {PROJECTED_FILE}, {DIRECTION_STATUS_FILE}, {REPORT_FILE}")


if __name__ == "__main__":
    main()

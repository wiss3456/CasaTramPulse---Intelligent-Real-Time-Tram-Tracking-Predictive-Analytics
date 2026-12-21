"""Reconstruit les parcours par direction depuis les segments Gold existants.

Les coordonnées sources sont conservées. Une rupture n'est jamais comblée : les
parties restent séparées dans un MultiLineString et le parcours est marqué REVIEW.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd
from pyproj import Transformer
from shapely.geometry import LineString, MultiLineString
from shapely.ops import transform

ROOT = Path(__file__).resolve().parents[3]
GOLD_DIR = ROOT / "data" / "gold" / "network"
OUT_DIR = ROOT / "data" / "gold" / "simulation_network"
REPORT_DIR = ROOT / "reports" / "simulation_network"
SOURCE = GOLD_DIR / "route_segments.csv"
TARGET = OUT_DIR / "direction_paths.parquet"
GEOJSON = OUT_DIR / "direction_paths.geojson"
REPORT = REPORT_DIR / "path_build_report.md"
METRIC_CRS = "EPSG:32629"  # UTM 29N, adapté à Casablanca
GAP_TOLERANCE_M = 0.50
TO_METRIC = Transformer.from_crs("EPSG:4326", METRIC_CRS, always_xy=True).transform
TO_WGS84 = Transformer.from_crs(METRIC_CRS, "EPSG:4326", always_xy=True).transform


def read_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Fichier Gold requis absent : {path}")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1 = a
    lon2, lat2 = b
    radius = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(h), math.sqrt(max(0.0, 1 - h)))


def _float(row: dict[str, Any], field: str) -> float:
    value = float(row[field])
    if not math.isfinite(value):
        raise ValueError(f"Valeur non finie pour {field}: {value}")
    return value


def assemble_route(rows: list[dict[str, str]]) -> dict[str, Any]:
    """Assemble les paires de points sans inventer de segment de raccordement."""
    if not rows:
        raise ValueError("Aucun segment fourni")
    rows = sorted(rows, key=lambda row: int(row["segment_sequence"]))
    coords: list[tuple[float, float]] = []
    parts: list[list[tuple[float, float]]] = []
    gaps: list[dict[str, Any]] = []
    zero_segments: list[str] = []
    duplicate_points = 0
    previous_sequence: int | None = None

    for row in rows:
        sequence = int(row["segment_sequence"])
        if previous_sequence is not None and sequence != previous_sequence + 1:
            gaps.append({"after_segment_sequence": previous_sequence, "before_segment_sequence": sequence,
                         "gap_m": None, "reason": "segment_sequence_gap"})
        previous_sequence = sequence
        start = (_float(row, "start_longitude"), _float(row, "start_latitude"))
        end = (_float(row, "end_longitude"), _float(row, "end_latitude"))
        if not (-180 <= start[0] <= 180 and -90 <= start[1] <= 90 and
                -180 <= end[0] <= 180 and -90 <= end[1] <= 90):
            raise ValueError(f"Coordonnée WGS84 invalide au segment {row.get('segment_id')}")
        if haversine_m(start, end) < 0.01:
            zero_segments.append(str(row.get("segment_id", sequence)))
        if not parts:
            parts = [[start, end]]
            coords = [start, end]
            continue
        last = parts[-1][-1]
        gap = haversine_m(last, start)
        if gap <= GAP_TOLERANCE_M and start == last:
            parts[-1].append(end)
            coords.append(end)
        elif gap <= GAP_TOLERANCE_M:
            # Ne jamais créer de ligne entre deux points différents,
            # même pour un écart faible; conserver les deux parties.
            gaps.append({"after_segment_sequence": sequence - 1,
                         "before_segment_sequence": sequence,
                         "gap_m": round(gap, 6), "reason": "small_geographic_discontinuity"})
            parts.append([start, end])
            coords.extend([start, end])
        else:
            gaps.append({"after_segment_sequence": sequence - 1,
                         "before_segment_sequence": sequence,
                         "gap_m": round(gap, 3), "reason": "geographic_discontinuity"})
            parts.append([start, end])
            coords.extend([start, end])

    clean_parts: list[list[tuple[float, float]]] = []
    for part in parts:
        compact = [part[0]]
        for point in part[1:]:
            if point == compact[-1]:
                duplicate_points += 1
            else:
                compact.append(point)
        if len(compact) >= 2:
            clean_parts.append(compact)
    if not clean_parts:
        raise ValueError("Géométrie insuffisante : aucun segment non nul")

    projected_parts = [transform(TO_METRIC, LineString(part)) for part in clean_parts]
    length_m = sum(line.length for line in projected_parts)
    geometry = (LineString(clean_parts[0]) if len(clean_parts) == 1
                else MultiLineString(clean_parts))
    status = "VALID" if not gaps and not zero_segments and geometry.is_valid and length_m > 0 else "REVIEW"
    first = rows[0]
    return {
        "line_id": first["line_id"],
        "osm_relation_id": first["osm_relation_id"],
        "direction": first["direction"],
        "geometry_wkt": geometry.wkt,
        "length_m": round(length_m, 3),
        "segment_count": len(rows),
        "coordinate_count": sum(len(part) for part in clean_parts),
        "geometry_status": status,
        "gap_count": sum("geographic_discontinuity" in g["reason"] for g in gaps),
        "max_gap_m": round(max((g["gap_m"] or 0 for g in gaps), default=0), 3),
        "zero_length_segment_count": len(zero_segments),
        "duplicate_consecutive_point_count": duplicate_points,
        "gap_details_json": json.dumps(gaps, ensure_ascii=False),
        "osm_way_ids": ";".join(dict.fromkeys(row["osm_way_id"] for row in rows)),
        "source_file": "data/gold/network/route_segments.csv",
        "metric_crs": METRIC_CRS,
    }


def build_paths(line_filter: str | None = None) -> list[dict[str, Any]]:
    rows = read_rows(SOURCE)
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        if line_filter and row["line_id"] != line_filter:
            continue
        groups[row["osm_relation_id"]].append(row)
    return [assemble_route(group) for _, group in sorted(groups.items(), key=lambda item: int(item[0]))]


def write_outputs(paths: list[dict[str, Any]]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(paths).to_parquet(TARGET, index=False)
    features = []
    for path in paths:
        geometry = json.loads(__import__("shapely").to_geojson(__import__("shapely").from_wkt(path["geometry_wkt"])))
        features.append({"type": "Feature", "geometry": geometry,
                         "properties": {key: value for key, value in path.items() if key != "geometry_wkt"}})
    GEOJSON.write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False), encoding="utf-8")
    lines = ["# Construction des parcours directionnels", "",
             "Les géométries sont reconstruites à partir des segments Gold ordonnés. Les discontinuités restent séparées; aucune liaison artificielle n'est créée.", "",
             f"Tolérance de raccordement : {GAP_TOLERANCE_M:.2f} m. CRS métrique de calcul : {METRIC_CRS}.", "",
             "| Ligne | Relation | Direction | Segments | Longueur (m) | Statut | Ruptures | Écart max (m) |", "|---|---:|---|---:|---:|---|---:|---:|"]
    for p in paths:
        lines.append(f"| {p['line_id']} | {p['osm_relation_id']} | {p['direction']} | {p['segment_count']} | {p['length_m']:.3f} | {p['geometry_status']} | {p['gap_count']} | {p['max_gap_m']:.3f} |")
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--line", choices=("T1", "T2", "T3", "T4"), help="Limiter la construction à une ligne (par exemple T2)")
    args = parser.parse_args()
    paths = build_paths(args.line)
    write_outputs(paths)
    print(f"Parcours construits : {len(paths)}; statuts : "
          f"{dict(pd.Series([p['geometry_status'] for p in paths]).value_counts())}")
    print(f"Parquet : {TARGET}\nGeoJSON : {GEOJSON}\nRapport : {REPORT}")


if __name__ == "__main__":
    main()

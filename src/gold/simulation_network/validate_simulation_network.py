"""Contrôles indépendants du réseau simulable; aucun fichier source n'est modifié."""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd
from shapely import from_wkt
from shapely.geometry import LineString
from shapely.ops import substring, transform

try:
    from .build_direction_paths import GOLD_DIR, OUT_DIR, REPORT_DIR, read_rows, TO_METRIC
except ImportError:
    from build_direction_paths import GOLD_DIR, OUT_DIR, REPORT_DIR, read_rows, TO_METRIC

ISSUE_FILE = REPORT_DIR / "validation_issues.csv"
REPORT_FILE = REPORT_DIR / "validation_report.md"
VALIDATION_FILE = OUT_DIR / "simulation_readiness.parquet"


def validate_data(paths: list[dict], stops: list[dict], statuses: list[dict],
                  sections: list[dict], source_stops: list[dict]) -> tuple[list[dict], list[dict]]:
    """Valide chaque direction indépendamment de ses statuts pré-calculés."""
    issues: list[dict] = []
    readiness = []
    by_stops = defaultdict(list)
    by_section = defaultdict(list)
    by_source = Counter(str(x["osm_relation_id"]) for x in source_stops)
    status_by_id = {str(s["osm_relation_id"]): s for s in statuses}
    for s in stops:
        by_stops[str(s["osm_relation_id"])].append(s)
    for s in sections:
        by_section[str(s["osm_relation_id"])].append(s)

    def issue(line: str, relation: str, code: str, detail: str):
        issues.append({"line_id": line, "osm_relation_id": relation, "issue_type": code, "detail": detail})

    for route in paths:
        relation = str(route["osm_relation_id"])
        line_id = str(route["line_id"])
        original_issues = len(issues)
        expected_stops = by_source[relation]
        ordered = sorted(by_stops[relation], key=lambda x: int(x["direction_sequence"]))
        inter = by_section[relation]
        status = status_by_id.get(relation)
        geom = from_wkt(route["geometry_wkt"])
        if route["geometry_status"] != "VALID" or not isinstance(geom, LineString) or not geom.is_valid:
            issue(line_id, relation, "invalid_path_geometry", str(route["geometry_status"]))
            metric = None
        else:
            metric = transform(TO_METRIC, geom)
            if metric.is_empty or metric.length <= 0 or not math.isfinite(metric.length):
                issue(line_id, relation, "non_positive_path_length", "metric length invalid")
        if status is None or status["simulation_status"] != "VALID":
            issue(line_id, relation, "projection_status_not_valid", str(status["simulation_status"] if status else "missing"))
        if len(ordered) != expected_stops:
            issue(line_id, relation, "lost_stops", f"source={expected_stops}, projected={len(ordered)}")
        seen = set()
        measures = []
        for s in ordered:
            key = (str(s["osm_node_id"]), int(s["direction_sequence"]))
            if key in seen:
                issue(line_id, relation, "duplicate_stop", str(key))
            seen.add(key)
            try:
                m = float(s["projected_distance_m"])
                offset = float(s["offset_from_route_m"])
                lat = float(s["projected_latitude"])
                lon = float(s["projected_longitude"])
                if not all(map(math.isfinite, (m, offset, lat, lon))):
                    raise ValueError("non finite")
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise ValueError("WGS84 range")
                if metric is not None and not (-0.1 <= m <= metric.length + 0.1):
                    raise ValueError("chainage outside path")
                if s["validation_status"] != "VALID":
                    issue(line_id, relation, "stop_requires_review", str(key))
                measures.append(m)
            except (ValueError, TypeError, KeyError) as e:
                issue(line_id, relation, "invalid_stop_projection", f"{key}: {e}")
        if any(b <= a + 0.05 for a,b in zip(measures, measures[1:])):
            issue(line_id, relation, "non_monotonic_stops", "measure does not increase")
        expected_sections = max(0, expected_stops - 1)
        if len(inter) != expected_sections:
            issue(line_id, relation, "missing_interstations", f"expected={expected_sections}, found={len(inter)}")
        src_pairs = {(int(a["direction_sequence"]), int(b["direction_sequence"]))
                     for a,b in zip(ordered, ordered[1:])}
        if {(int(i["from_sequence"]), int(i["to_sequence"])) for i in inter} != src_pairs:
            issue(line_id, relation, "interstation_pairs_mismatch", "pairs differ from stop sequence")
        if metric is not None:
            for section in inter:
                try:
                    start,end = float(section["start_distance_m"]),float(section["end_distance_m"])
                    if not 0 <= start < end <= metric.length + 0.01:
                        raise ValueError("invalid measures")
                    metric_section = transform(TO_METRIC, from_wkt(section["geometry_wkt"]))
                    expected = substring(metric, start, min(end, metric.length))
                    if abs(metric_section.length - (end - start)) > 0.2:
                        raise ValueError("length mismatch")
                    if metric_section.hausdorff_distance(expected) > 0.2:
                        raise ValueError("geometry differs from parent route")
                except (ValueError, TypeError, KeyError) as e:
                    issue(line_id, relation, "invalid_interstation", f"{section.get('from_sequence')} -> {section.get('to_sequence')}: {e}")
        ready = len(issues) == original_issues
        readiness.append({"line_id":line_id,"osm_relation_id":relation,"direction":route["direction"],
                          "simulation_status":"VALID" if ready else "REVIEW",
                          "stop_count":len(ordered),"interstation_count":len(inter),
                          "issue_count":len(issues)-original_issues,
                          "length_m":float(route["length_m"])})
    ids = {str(x["osm_relation_id"]) for x in paths}
    for relation in sorted(set(by_source)-ids):
        issue("",relation,"missing_direction_path","source OSM stops have no reconstructed route")
    return readiness,issues


def run() -> tuple[list[dict],list[dict]]:
    required = [OUT_DIR / f for f in ("direction_paths.parquet","projected_stops.parquet",
                                         "direction_validation.parquet","interstation_paths.parquet")]
    for p in required:
        if not p.is_file():
            raise FileNotFoundError(f"Sortie nécessaire absente : {p}. Exécute le pipeline de construction.")
    paths,stops,statuses,sections = [pd.read_parquet(f).to_dict("records") for f in required]
    readiness,issues = validate_data(paths,stops,statuses,sections,read_rows(GOLD_DIR/"direction_stops.csv"))
    OUT_DIR.mkdir(parents=True,exist_ok=True)
    REPORT_DIR.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(readiness).to_parquet(VALIDATION_FILE,index=False)
    with ISSUE_FILE.open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=["line_id","osm_relation_id","issue_type","detail"])
        writer.writeheader();writer.writerows(issues)
    lines=["# Validation du réseau simulable","",
           "VALID signifie que les contrôles automatiques passent; cela ne constitue pas une certification officielle du sens de circulation.","",
           f"Directions évaluées : {len(readiness)}. Directions VALID : {sum(x['simulation_status']=='VALID' for x in readiness)}. Anomalies : {len(issues)}.","",
           "| Ligne | Relation | Sens | Arrêts | Interstations | Longueur (m) | Statut | Problèmes |",
           "|---|---|---|---:|---:|---:|---|---:|"]
    for x in readiness:
        lines.append(f"| {x['line_id']} | {x['osm_relation_id']} | {x['direction']} | {x['stop_count']} | {x['interstation_count']} | {x['length_m']:.1f} | {x['simulation_status']} | {x['issue_count']} |")
    lines.extend(["","## Limites","", "- La cohérence topologique et des mesures n'équivaut pas à une vérification terrain.",
                  "- Vérifier visuellement les terminus, les points de croisement et les arrêts OSM non associés à HTML.",
                  "- Aucun trajet REVIEW ne doit être utilisé par le simulateur."])
    REPORT_FILE.write_text("\n".join(lines)+"\n",encoding="utf-8")
    return readiness,issues


if __name__ == "__main__":
    ready,problems=run()
    print(f"Directions VALID : {sum(x['simulation_status']=='VALID' for x in ready)}/{len(ready)}; anomalies : {len(problems)}")
    print(REPORT_FILE)

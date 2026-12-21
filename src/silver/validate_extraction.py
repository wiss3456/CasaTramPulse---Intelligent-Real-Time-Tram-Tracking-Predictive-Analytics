"""Validate Silver OSM extraction outputs without comparing references."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data" / "silver" / "osm"
REPORT_FILE = ROOT / "reports" / "silver" / "osm_extraction_report.json"

REQUIRED_COLUMNS = {
    "osm_nodes": {"osm_node_id", "latitude", "longitude"},
    "osm_routes": {"osm_relation_id", "line_id", "route_name_osm"},
    "osm_line_stops": {"osm_relation_id", "line_id", "osm_member_sequence", "stop_sequence_extracted", "osm_node_id", "latitude", "longitude"},
    "osm_route_geometry": {"osm_relation_id", "line_id", "osm_way_id", "point_sequence", "latitude", "longitude"},
}


def main() -> None:
    if not REPORT_FILE.is_file():
        raise FileNotFoundError(f"Rapport d'extraction absent : {REPORT_FILE}; lance d'abord extract_osm.py")

    report = json.loads(REPORT_FILE.read_text(encoding="utf-8"))
    failures: list[str] = []
    for name, required in REQUIRED_COLUMNS.items():
        path = DATA_DIR / f"{name}.parquet"
        if not path.is_file():
            failures.append(f"{name}: fichier Parquet absent")
            continue
        frame = pd.read_parquet(path)
        missing = sorted(required - set(frame.columns))
        if missing:
            failures.append(f"{name}: colonnes absentes {missing}")
        if frame.empty:
            failures.append(f"{name}: table vide")
        if name in {"osm_nodes", "osm_line_stops", "osm_route_geometry"}:
            for column, low, high in (("latitude", -90, 90), ("longitude", -180, 180)):
                if column in frame and (frame[column].isna().any() or not frame[column].between(low, high).all()):
                    failures.append(f"{name}.{column}: coordonnées nulles ou hors limites géographiques")
        if name == "osm_routes" and "line_id" in frame:
            invalid = sorted(set(frame["line_id"].dropna()) - {"T1", "T2", "T3", "T4"})
            if invalid:
                failures.append(f"osm_routes.line_id: valeurs inattendues {invalid}")
        if name == "osm_nodes" and "osm_node_id" in frame and frame["osm_node_id"].duplicated().any():
            failures.append("osm_nodes: identifiants OSM dupliqués")
        if name == "osm_line_stops" and {"osm_relation_id", "osm_member_sequence"} <= set(frame.columns):
            if frame.duplicated(["osm_relation_id", "osm_member_sequence"]).any():
                failures.append("osm_line_stops: doublon relation/membre")
        print(f"[{'OK' if not any(msg.startswith(name) for msg in failures) else 'ERREUR'}] {name}: {len(frame)} lignes")

        csv_path = DATA_DIR / f"{name}.csv"
        if not csv_path.is_file():
            failures.append(f"{name}: fichier CSV absent")

    counts = report.get("counts", {})
    print("\nComptages observés (ils décrivent l'export, ce ne sont pas des règles imposées):")
    for key in ("input_elements", "nodes", "relations", "line_stops", "route_geometry_points", "unresolved_members_or_points"):
        print(f"  {key}: {counts.get(key, 'absent')}")

    if failures:
        print("\nÉCHEC DES CONTRÔLES:")
        for failure in failures:
            print(f"- {failure}")
        raise SystemExit(1)
    print("\n[OK] Fichiers lisibles et contrôles structurels passés. Aucun contrôle de vérité officielle n'a été effectué.")


if __name__ == "__main__":
    main()

"""Noms de station facultatifs issus du referentiel Gold local.

Source HTML/OSM de reconciliation, pas une certification de noms officiels.
En cas de lien manquant/contradictoire: fallback OSM sans inventer de nom.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path


def load_station_names(filename: str | Path) -> dict[tuple[str, str, str], str]:
    path = Path(filename)
    if not path.is_file():
        return {}
    output: dict[tuple[str, str, str], str] = {}
    conflicting: set[tuple[str, str, str]] = set()
    with path.open('r', encoding='utf-8-sig', newline='') as handle:
        for row in csv.DictReader(handle):
            name = (row.get('reference_name') or '').strip()
            line = (row.get('line_id') or '').strip()
            if not name or not line:
                continue
            try:
                points = json.loads(row.get('osm_coordinate_points_json') or '[]')
            except ValueError:
                continue
            for point in points:
                key = (line, str(point.get('osm_relation_id', '')),
                       str(point.get('osm_node_id', '')))
                if not all(key):
                    continue
                if key in output and output[key] != name:
                    conflicting.add(key)
                else:
                    output[key] = name
    for key in conflicting:
        output.pop(key, None)
    return output


def display_station(names: dict, line_id: str, relation_id: str,
                    node_id: str | None, sequence: int | None) -> str | None:
    if node_id is None or sequence is None:
        return None
    return names.get((str(line_id), str(relation_id), str(node_id))) or f'Station #{sequence} (OSM {node_id})'

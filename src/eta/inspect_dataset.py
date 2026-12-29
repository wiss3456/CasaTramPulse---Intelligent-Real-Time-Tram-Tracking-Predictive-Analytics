"""Inspecte le fichier ETA Parquet (lecture seule, sans charger toutes les lignes)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

import pyarrow.parquet as pq

EXPECTED_COLUMNS = [
    'run_id', 'trip_id', 'vehicle_id', 'line_id', 'osm_relation_id',
    'session_id', 'status', 'observed_at', 'speed_kmh', 'distance_along_m',
    'next_osm_node_id', 'arrival_at', 'eta_seconds', 'hour_utc',
    'day_of_week_utc', 'service_date_utc',
]


def inspect_parquet(path: Path) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"Dataset introuvable : {path}. Lancer d'abord build_dataset.py --full.")
    pf = pq.ParquetFile(path)
    names = pf.schema_arrow.names
    result = {
        'dataset': str(path),
        'rows': int(pf.metadata.num_rows),
        'columns_count': len(names),
        'columns': names,
        'schema_types': {f.name: str(f.type) for f in pf.schema_arrow},
        'missing_expected_columns': sorted(set(EXPECTED_COLUMNS) - set(names)),
        'extra_columns': sorted(set(names) - set(EXPECTED_COLUMNS)),
        'row_groups': int(pf.metadata.num_row_groups),
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description='Métadonnées Parquet ETA')
    parser.add_argument('--input', type=Path, default=Path('data/eta/eta_reference_28j_v1_full.parquet'))
    parser.add_argument('--report', type=Path, default=Path('reports/eta/dataset_profile_v1.json'))
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args()
    data = inspect_parquet(args.input)
    print(json.dumps(data, indent=2, ensure_ascii=False))
    if args.report.exists() and not args.overwrite:
        print(f'Rapport existant non écrasé : {args.report}')
        return
    args.report.parent.mkdir(parents=True, exist_ok=True)
    data['created_at_utc'] = datetime.now(timezone.utc).isoformat()
    args.report.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f'Rapport enregistré : {args.report}')


if __name__ == '__main__':
    main()

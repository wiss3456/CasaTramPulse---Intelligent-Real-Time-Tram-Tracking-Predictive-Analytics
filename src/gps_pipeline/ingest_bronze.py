"""Ingestion incrémentale, non destructive, depuis data/simulated/reference/<run_id>.

Prérequis: historique déjà importé par src/database/load_reference.py (étape 5).
Les doublons de mesures sont conservés en Bronze grâce à source_row.
"""
from __future__ import annotations
import argparse
import os
from pathlib import Path
from datetime import date
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DDL = ROOT / 'db' / '002_gps_bronze.sql'
REFERENCE = ROOT / 'data' / 'simulated' / 'reference'
REQUIRED = {'trip_id','vehicle_id','line_id','osm_relation_id','timestamp','longitude','latitude','speed_kmh','distance_along_m','source'}
COLUMNS = ['run_id','source_date','source_row','trip_id','vehicle_id','line_id','osm_relation_id',
           'observed_at','observed_longitude','observed_latitude','true_longitude','true_latitude',
           'speed_kmh','distance_along_m','vehicle_status','weather_scenario','source']


def validate_folder_name(name: str) -> str:
    if not name or any(not (c.isascii() and (c.isalnum() or c in '_-')) for c in name):
        raise ValueError('Nom de reference invalide')
    return name


def normalize(df: pd.DataFrame, run_id: str, source_date: date) -> list[tuple]:
    missing = REQUIRED - set(df.columns)
    if missing:
        raise ValueError(f'Colonnes GPS manquantes: {sorted(missing)}')
    out = []
    for i, row in enumerate(df.to_dict('records')):
        def txt(key, fallback=None):
            value = row.get(key, fallback)
            return None if value is None or pd.isna(value) else str(value)
        def num(key, fallback=None):
            value = row.get(key, fallback)
            if value is None or pd.isna(value):
                return None
            return float(value)
        stamp = pd.to_datetime(row.get('timestamp'), errors='coerce', utc=True)
        out.append((run_id,source_date,i,
                    txt('trip_id'),txt('vehicle_id'),txt('line_id'),txt('osm_relation_id'),
                    None if pd.isna(stamp) else stamp.to_pydatetime(),
                    num('observed_longitude',row.get('longitude')),
                    num('observed_latitude',row.get('latitude')),
                    num('true_longitude',row.get('longitude')),
                    num('true_latitude',row.get('latitude')),
                    num('speed_kmh'),num('distance_along_m'),txt('status'),
                    txt('weather_scenario'),txt('source')))
    return out


def ingest(run_id: str, dsn: str, *, base: Path = REFERENCE, ddl: Path = DDL) -> dict:
    import psycopg
    validate_folder_name(run_id)
    folder = base / run_id
    days = sorted(folder.glob('date=*/gps_positions.parquet'))
    if not days:
        raise FileNotFoundError(f'Aucun gps_positions.parquet sous {folder}')
    result = {}
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(ddl.read_text(encoding='utf-8'))
            cur.execute("SELECT status FROM tram.simulation_runs WHERE run_id=%s",(run_id,))
            row = cur.fetchone()
            if not row or row[0] != 'COMPLETE':
                raise ValueError('Importer d abord la reference via load_reference.py (status COMPLETE).')
            for filename in days:
                day = date.fromisoformat(filename.parent.name[5:])
                df = pd.read_parquet(filename)
                records = normalize(df, run_id, day)
                cur.execute('SELECT COUNT(*) FROM gps_bronze.raw_positions WHERE run_id=%s AND source_date=%s',(run_id,day))
                already = cur.fetchone()[0]
                if already:
                    if already != len(records):
                        raise ValueError(f'Partition déjà chargée avec nombre différent: {day} ({already} != {len(records)})')
                    print(f'{day} : deja charge ({already} lignes), ignore')
                    result[str(day)] = already
                    continue
                with cur.copy('COPY gps_bronze.raw_positions ('+','.join(COLUMNS)+') FROM STDIN') as copy:
                    for r in records:
                        copy.write_row(r)
                result[str(day)] = len(records)
                print(f'{day}: {len(records)} observations Bronze chargees')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference-name',required=True)
    args = parser.parse_args()
    dsn = os.getenv('CASATRAM_DB_DSN')
    if not dsn: parser.error('CASATRAM_DB_DSN manquant')
    print(ingest(args.reference_name,dsn))

if __name__ == '__main__': main()

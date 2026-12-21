"""CasaTram AI : orchestrer GX -> Bronze -> dbt Silver/Gold -> audit.

Prérequis : une référence déjà importée dans tram.simulation_runs (COMPLETE).
Ne génère, ni ne remplace, aucun fichier de référence. Exécution MANUELLE initiale.
"""
from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from airflow.sdk import dag, get_current_context, task

ROOT = Path('/opt/casatram')
RUN_ID_RE = re.compile(r'^[A-Za-z0-9_-]+$')


def reference_name() -> str:
    name = str(get_current_context()['params']['reference_name'])
    if not RUN_ID_RE.fullmatch(name):
        raise ValueError(f'Nom de référence invalide : {name!r}')
    return name


def db_dsn() -> str:
    user = quote(os.environ['DBT_USER'], safe='')
    password = quote(os.environ['DBT_PASSWORD'], safe='')
    host = os.environ['DBT_HOST']
    port = os.environ['DBT_PORT']
    db = quote(os.environ['DBT_DB'], safe='')
    return f'postgresql://{user}:{password}@{host}:{port}/{db}'


def execute(*arguments: str) -> None:
    # Exécute une commande DANS le conteneur Airflow, pas sur Windows.
    # Ne jamais afficher CASATRAM_DB_DSN ni le mot de passe.
    env = os.environ.copy()
    env['CASATRAM_DB_DSN'] = db_dsn()
    safe_command = ' '.join(arguments)
    print('Exécution :', safe_command, flush=True)
    subprocess.run(arguments, cwd=ROOT, env=env, check=True)


@dag(
    dag_id='casatram_gps_batch',
    description='Qualité GX, Bronze, dbt Silver/Gold et vérifications PostGIS',
    start_date=datetime(2026, 11, 1, tzinfo=timezone.utc),
    schedule=None,  # Ne pas recharger aveuglément la même référence chaque jour.
    catchup=False,
    max_active_runs=1,
    tags=['casatram', 'gps', 'batch', 'dbt', 'great-expectations'],
    params={'reference_name': 'reference_28j_v1', 'strict_quality': True},
)
def casatram_gps_batch():

    @task(task_id='check_reference')
    def check_reference() -> None:
        import psycopg
        name = reference_name()
        folder = ROOT / 'data' / 'simulated' / 'reference' / name
        files = sorted(folder.glob('date=*/gps_positions.parquet'))
        if not files:
            raise FileNotFoundError(f'Aucun fichier gps_positions.parquet dans {folder}')
        with psycopg.connect(db_dsn()) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT status FROM tram.simulation_runs WHERE run_id=%s', (name,))
                row = cur.fetchone()
        if row is None or row[0] != 'COMPLETE':
            raise ValueError(f'Importer la référence {name} avec load_reference.py avant le DAG')
        print(f'Référence {name} : {len(files)} journées ; statut COMPLETE')

    @task(task_id='validate_great_expectations')
    def validate_great_expectations() -> None:
        name = reference_name()
        cmd = ['python', 'src/gps_pipeline/validate_gx.py', '--reference-name', name]
        if get_current_context()['params']['strict_quality']:
            cmd.append('--strict')
        execute(*cmd)

    @task(task_id='ingest_bronze')
    def ingest_bronze() -> None:
        execute('python', 'src/gps_pipeline/ingest_bronze.py', '--reference-name', reference_name())

    @task(task_id='dbt_build_silver_gold')
    def dbt_build_silver_gold() -> None:
        execute('dbt', 'build', '--project-dir', 'dbt_casatram', '--profiles-dir', 'dbt_profiles')

    @task(task_id='audit_postgis')
    def audit_postgis() -> None:
        import psycopg
        name = reference_name()
        with psycopg.connect(db_dsn()) as conn:
            with conn.cursor() as cur:
                counts = {}
                for label, table in (
                    ('bronze', 'gps_bronze.raw_positions'),
                    ('silver', 'gps_silver.silver_positions'),
                    ('valid', 'gps_silver.silver_valid_positions'),
                    ('rejected', 'gps_silver.silver_rejected_positions'),
                    ('gold', 'gps_gold.gold_gps_enriched'),
                ):
                    # Les noms des tables sont des constantes de ce DAG, pas une entrée utilisateur.
                    cur.execute(f'SELECT COUNT(*) FROM {table} WHERE run_id=%s', (name,))
                    counts[label] = cur.fetchone()[0]
        print(f'AUDIT {name} : {counts}')
        if not counts['bronze'] or counts['bronze'] != counts['silver']:
            raise ValueError('Nombre de lignes Bronze/Silver incohérent')
        if counts['valid'] + counts['rejected'] != counts['silver']:
            raise ValueError('Répartition valide/rejeté incohérente')
        if counts['gold'] != counts['valid']:
            raise ValueError('Gold enrichi ne correspond pas aux lignes valides')
        print('Audit des volumes : OK')

    first = check_reference()
    gx = validate_great_expectations()
    bronze = ingest_bronze()
    dbt = dbt_build_silver_gold()
    audit = audit_postgis()
    first >> gx >> bronze >> dbt >> audit


casatram_gps_batch()


from __future__ import annotations

import os
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

from airflow.sdk import dag, get_current_context, task

ROOT=Path('/opt/casatram')


def run(*args: str) -> None:
    print('Commande :', ' '.join(args), flush=True)  # Jamais les mots de passe
    subprocess.run(args, cwd=ROOT, env=os.environ.copy(), check=True)


@dag(
    dag_id='casatram_gps_live_hourly',
    description='Consolider les NOUVELLES positions Kafka de gps_live vers Bronze/GX/dbt Silver-Gold',
    start_date=datetime(2026,12,7,tzinfo=timezone.utc),
    schedule='0 * * * *',
    catchup=False,
    max_active_runs=1,
    tags=['casatram','gps','live','quality','dbt'],
    params={'strict_gx':False},
)
def casatram_gps_live_hourly():

    @task(task_id='check_live_source')
    def check_live_source() -> str:
        run('python','-m','src.gps_pipeline.live_analytics','check')
        # Stable meme en cas de retry/re-execution d'une task du meme DAG Run.
        run_id=get_current_context()['dag_run'].run_id
        return str(uuid.uuid5(uuid.NAMESPACE_URL,f'casatram-live-hourly:{run_id}'))

    @task(task_id='incremental_bronze')
    def incremental_bronze(batch_id: str) -> str:
        run('python','-m','src.gps_pipeline.live_analytics','stage','--batch-id',batch_id)
        return batch_id

    @task(task_id='validate_new_batch_gx')
    def validate_new_batch_gx(batch_id: str) -> str:
        cmd=['python','-m','src.gps_pipeline.live_analytics','validate','--batch-id',batch_id]
        if get_current_context()['params']['strict_gx']:
            cmd.append('--strict')
        run(*cmd)
        return batch_id

    @task(task_id='dbt_build_live_silver_gold')
    def dbt_build_live_silver_gold(batch_id: str) -> str:
        run('dbt','build','--project-dir','dbt_casatram',
            '--profiles-dir','dbt_profiles','--select','live_silver_positions+')
        return batch_id

    @task(task_id='audit_live_quality')
    def audit_live_quality(batch_id: str) -> None:
        run('python','-m','src.gps_pipeline.live_analytics','audit','--batch-id',batch_id)

    batch=check_live_source()
    audit_live_quality(dbt_build_live_silver_gold(validate_new_batch_gx(incremental_bronze(batch))))

casatram_gps_live_hourly()

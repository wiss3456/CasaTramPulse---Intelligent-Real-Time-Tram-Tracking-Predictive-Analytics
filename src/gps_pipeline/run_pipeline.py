"""Exécution manuelle : GX -> ingestion Bronze -> dbt build; Airflow viendra ensuite."""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
DBT=ROOT/'dbt_casatram'
PROFILES=ROOT/'dbt_profiles'

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--reference-name',required=True)
    parser.add_argument('--strict-quality',action='store_true')
    a=parser.parse_args()
    if not os.getenv('CASATRAM_DB_DSN'):
        parser.error('Definir CASATRAM_DB_DSN')
    def call(*args):
        print('>', ' '.join(map(str,args)),flush=True)
        subprocess.run(list(map(str,args)),cwd=ROOT,check=True)
    gx = [sys.executable,'src/gps_pipeline/validate_gx.py','--reference-name',a.reference_name]
    if a.strict_quality: gx.append('--strict')
    call(*gx)
    call(sys.executable,'src/gps_pipeline/ingest_bronze.py','--reference-name',a.reference_name)
    env=os.environ.copy()
    # DBT_USER, DBT_PASSWORD etc. sont nécessaires via profiles.yml
    print('> dbt build --project-dir dbt_casatram --profiles-dir dbt_profiles',flush=True)
    subprocess.run(['dbt','build','--project-dir',str(DBT),'--profiles-dir',str(PROFILES)],cwd=ROOT,env=env,check=True)
    print('Pipeline GPS terminé. Consulte gps_silver et gps_gold dans pgAdmin.')

if __name__=='__main__':main()

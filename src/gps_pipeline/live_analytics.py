
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from unittest import result
from unittest import result
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_FILE = ROOT / 'db' / '004_live_analytics.sql'


def db_connect():
    import psycopg
    return psycopg.connect(
        host=os.environ['DBT_HOST'], port=int(os.getenv('DBT_PORT','5432')),
        dbname=os.environ['DBT_DB'], user=os.environ['DBT_USER'],
        password=os.environ['DBT_PASSWORD'],
    )


def check_sources() -> None:
    with db_connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('gps_live.position_events'), to_regclass('gps_live.rejected_events'), to_regclass('tram.routes'), to_regclass('tram.simulation_runs')")
        result = cur.fetchone()
        if None in result:
            raise RuntimeError('Les tables gps_live sont absentes : demarrer le Kafka consumer en premier.')
        cur.execute("SELECT count(*) FROM tram.routes r JOIN tram.simulation_runs s ON s.network_sha256=r.network_sha256 WHERE s.status='COMPLETE'")
        if cur.fetchone()[0] == 0:
            raise RuntimeError('Aucune route Gold importee dans tram.routes pour un run COMPLETE.')
        cur.execute("SELECT COUNT(*) FROM gps_live.position_events")
        print(f'Source Kafka -> PostGIS disponible ; {cur.fetchone()[0]} positions live deja recues.', flush=True)


def ingest_stage(batch_id: UUID) -> tuple[int, int]:
    """Etape Bronze atomique et re-executable.

    Les watermarks sont par (source, topic, partition). Le SELECT et les offsets
    derives de INSERT RETURNING utilisent le MEME snapshot SQL, evite de marquer
    des messages non copies si le consumer en insere pendant le staging.
    """
    with db_connect() as conn, conn.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('casatram-live-bronze-v1',))
        cur.execute(SCHEMA_FILE.read_text(encoding='utf-8'))
        cur.execute('''
          WITH inserted AS (
            INSERT INTO gps_bronze.live_positions (
              event_id,session_id,vehicle_id,trip_id,line_id,osm_relation_id,
              observed_at,observed_longitude,observed_latitude,speed_kmh,status,source,
              geom,kafka_topic,kafka_partition,kafka_offset,received_at,batch_id
            )
            SELECT p.event_id,p.session_id,p.vehicle_id,p.trip_id,p.line_id,
                   p.osm_relation_id,p.observed_at,p.observed_longitude,
                   p.observed_latitude,p.speed_kmh,p.status,p.source,p.geom,
                   p.kafka_topic,p.kafka_partition,p.kafka_offset,p.received_at,%s::uuid
            FROM gps_live.position_events p
            LEFT JOIN gps_ops.live_ingest_offsets w
              ON w.source_name='position_events' AND w.kafka_topic=p.kafka_topic
             AND w.kafka_partition=p.kafka_partition
            WHERE p.kafka_offset > COALESCE(w.last_offset,-1)
            ON CONFLICT DO NOTHING
            RETURNING kafka_topic,kafka_partition,kafka_offset
          ),
          progress AS (
            INSERT INTO gps_ops.live_ingest_offsets
              (source_name,kafka_topic,kafka_partition,last_offset)
            SELECT 'position_events', kafka_topic,kafka_partition,max(kafka_offset)
            FROM inserted GROUP BY kafka_topic,kafka_partition
            ON CONFLICT (source_name,kafka_topic,kafka_partition) DO UPDATE
            SET last_offset=greatest(gps_ops.live_ingest_offsets.last_offset,EXCLUDED.last_offset),
                updated_at=now()
            RETURNING 1
          )
          SELECT (SELECT count(*) FROM inserted), (SELECT count(*) FROM progress)
        ''', (batch_id,))
        accepted, _ = cur.fetchone()
        cur.execute('''
          WITH inserted AS (
            INSERT INTO gps_bronze.live_rejections (
              kafka_topic,kafka_partition,kafka_offset,reason,raw_payload,received_at,batch_id
            )
            SELECT r.kafka_topic,r.kafka_partition,r.kafka_offset,
                   r.reason,r.raw_payload,r.received_at,%s::uuid
            FROM gps_live.rejected_events r
            LEFT JOIN gps_ops.live_ingest_offsets w
              ON w.source_name='rejected_events' AND w.kafka_topic=r.kafka_topic
             AND w.kafka_partition=r.kafka_partition
            WHERE r.kafka_offset > COALESCE(w.last_offset,-1)
            ON CONFLICT DO NOTHING
            RETURNING kafka_topic,kafka_partition,kafka_offset
          ),
          progress AS (
            INSERT INTO gps_ops.live_ingest_offsets
              (source_name,kafka_topic,kafka_partition,last_offset)
            SELECT 'rejected_events',kafka_topic,kafka_partition,max(kafka_offset)
            FROM inserted GROUP BY kafka_topic,kafka_partition
            ON CONFLICT (source_name,kafka_topic,kafka_partition) DO UPDATE
            SET last_offset=greatest(gps_ops.live_ingest_offsets.last_offset,EXCLUDED.last_offset),
                updated_at=now()
            RETURNING 1
          )
          SELECT (SELECT count(*) FROM inserted), (SELECT count(*) FROM progress)
        ''', (batch_id,))
        rejected, _ = cur.fetchone()
    print(f'BRONZE live : batch={batch_id} ; nouvelles positions={accepted} ; nouveaux rejets={rejected}',flush=True)
    return accepted,rejected


def validate_stage(batch_id: UUID, *, strict: bool = False) -> dict:
    import pandas as pd
    from .validate_gx import validate_frame
    with db_connect() as conn, conn.cursor() as cur:
        cur.execute('''
          SELECT vehicle_id,trip_id,observed_at AS timestamp,
                 observed_latitude AS latitude,observed_longitude AS longitude,
                 speed_kmh,source
          FROM gps_bronze.live_positions
          WHERE batch_id=%s ORDER BY observed_at
        ''',(batch_id,))
        rows=cur.fetchall()
        cols=[c.name for c in cur.description]
        cur.execute('SELECT COUNT(*) FROM gps_bronze.live_rejections WHERE batch_id=%s',(batch_id,))
        already_rejected=cur.fetchone()[0]
    if rows:
        df=pd.DataFrame.from_records(rows,columns=cols)
        result=validate_frame(df)
    else:
        result={'passed':True,'rows':0,'results':[],'message':'Aucune nouvelle position dans cette execution'}
    result.update({'batch_id':str(batch_id),'rejected_by_consumer':already_rejected,
                   'note':'GX valide le contrat ; les controles de rail, vitesse calculee et ordre temporel sont effectues par dbt Silver.'})
    report=ROOT/'reports'/'gps_pipeline'/'live'/f'{batch_id}.json'
    report.parent.mkdir(parents=True,exist_ok=True)
    report.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(f'GX live : {"PASS" if result["passed"] else "WARN"} ; {len(rows)} observations ; rapport={report}',flush=True)
    if strict and not result['passed']:
        raise ValueError('GX live : validation stricte echouee. Consultez le rapport JSON.')
    return result


def audit_stage(batch_id: UUID) -> dict:
    with db_connect() as conn,conn.cursor() as cur:
        tables={
            'bronze': 'gps_bronze.live_positions',
            'silver': 'gps_silver.live_silver_positions',
            'valid': 'gps_silver.live_silver_valid_positions',
            'gold_latest': 'gps_gold.live_gold_vehicle_latest',
            'consumer_rejected': 'gps_bronze.live_rejections',
        }
        result={}
        for key,table in tables.items():
            cur.execute(f'SELECT count(*) FROM {table}')
            result[key]=cur.fetchone()[0]
        cur.execute('''
          SELECT quality_status,count(*)
          FROM gps_silver.live_silver_positions
          GROUP BY quality_status ORDER BY quality_status
        ''')
        result['statuses']=dict(cur.fetchall())
        cur.execute('SELECT COALESCE(SUM(observations),0) FROM gps_gold.live_gold_quality_hourly')
        
        result['gold_quality_count'] = int(cur.fetchone()[0])

        cur.execute('SELECT COALESCE(SUM(gps_observations),0) FROM gps_gold.live_gold_line_metrics_hourly')
        result['gold_line_valid_count']=int(cur.fetchone()[0])
        cur.execute('SELECT count(*) FROM gps_bronze.live_positions WHERE batch_id=%s',(batch_id,))
        result['batch_positions']=cur.fetchone()[0]
        cur.execute('SELECT count(*) FROM gps_bronze.live_rejections WHERE batch_id=%s',(batch_id,))
        result['batch_consumer_rejected']=cur.fetchone()[0]
    print('AUDIT live:',json.dumps(result,ensure_ascii=False),flush=True)
    if result['bronze'] != result['silver']:
        raise ValueError('Bronze vs Silver : nombre de positions different')
    if result['valid'] != result['statuses'].get('VALID',0):
        raise ValueError('Vue des positions valides incoherente')
    if result['gold_quality_count'] != result['bronze']+result['consumer_rejected']:
        raise ValueError('Qualite horaire Gold incoherente avec Bronze + rejets')
    if result['gold_line_valid_count'] != result['valid']:
        raise ValueError('Metriques Gold par ligne incoherentes avec les valides')
    if result['bronze'] > 0 and result['statuses'].get('UNKNOWN_ROUTE',0) == result['bronze']:
        raise ValueError('Toutes les positions sont UNKNOWN_ROUTE : verifier tram.routes et le reseau Gold utilise par le producer')
    if result['gold_latest'] > result['valid']:
        raise ValueError('Vue Gold latest incoherente')
    return result


def main() -> None:
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['check','stage','validate','audit'])
    parser.add_argument('--batch-id',type=UUID)
    parser.add_argument('--strict',action='store_true')
    args=parser.parse_args()
    if args.action=='check': check_sources();return
    if args.batch_id is None: parser.error('--batch-id est obligatoire pour cette action')
    if args.action=='stage': ingest_stage(args.batch_id)
    elif args.action=='validate': validate_stage(args.batch_id,strict=args.strict)
    elif args.action=='audit': audit_stage(args.batch_id)

if __name__=='__main__': main()

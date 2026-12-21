"""Consommation idempotente du topic station.events, sans toucher au consumer GPS."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

from confluent_kafka import Consumer
import psycopg

from .station_contracts import validate_station_event

SCHEMA_SQL = Path('/app/db/005_live_progress_stations.sql')


def connect():
    return psycopg.connect(host=os.environ['DB_HOST'],
                           port=int(os.getenv('DB_PORT', '5432')),
                           dbname=os.environ['DB_NAME'], user=os.environ['DB_USER'],
                           password=os.environ['DB_PASSWORD'], autocommit=True)


def main():
    conn = None
    for attempt in range(30):
        try:
            conn = connect()
            with conn.cursor() as cur:
                cur.execute(SCHEMA_SQL.read_text(encoding='utf-8'))
            break
        except Exception as exc:
            print(f'PostGIS pas pret ({attempt + 1}/30): {exc}', flush=True)
            if conn:
                conn.close()
            conn = None
            time.sleep(3)
    if not conn:
        raise RuntimeError('PostGIS indisponible')

    topic = os.getenv('KAFKA_STATION_TOPIC', 'gps.station.events')
    group = os.getenv('KAFKA_STATION_GROUP', 'casatram-stations-v1')
    consumer = Consumer({'bootstrap.servers': os.getenv('KAFKA_BOOTSTRAP', 'kafka:9092'),
                         'group.id': group, 'auto.offset.reset': 'earliest',
                         'enable.auto.commit': False})
    consumer.subscribe([topic])
    print(f'Station Consumer demarre : topic={topic}, group={group}', flush=True)
    n = 0
    try:
        while True:
            message = consumer.poll(1.0)
            if message is None:
                continue
            if message.error():
                raise RuntimeError(str(message.error()))
            raw = message.value().decode('utf-8', errors='replace')
            try:
                item = validate_station_event(json.loads(raw))
                error = None
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                item = None
                error = str(exc)
            with conn.transaction():
                with conn.cursor() as cursor:
                    if error is not None:
                        cursor.execute('''
                            INSERT INTO gps_live.rejected_station_events
                              (kafka_topic, kafka_partition, kafka_offset, reason, raw_payload)
                            VALUES (%s,%s,%s,%s,%s)
                            ON CONFLICT DO NOTHING
                        ''', (message.topic(), message.partition(), message.offset(), error, raw))
                    else:
                        cursor.execute('''
                            INSERT INTO gps_live.station_events
                              (event_id,session_id,trip_id,vehicle_id,line_id,
                               osm_relation_id,direction_sequence,osm_node_id,
                               event_type,occurred_at,distance_along_m,source,
                               kafka_topic,kafka_partition,kafka_offset)
                            VALUES
                              (%(event_id)s,%(session_id)s,%(trip_id)s,%(vehicle_id)s,%(line_id)s,
                               %(osm_relation_id)s,%(direction_sequence)s,%(osm_node_id)s,
                               %(event_type)s,%(timestamp)s,%(distance_along_m)s,%(source)s,
                               %(kafka_topic)s,%(kafka_partition)s,%(kafka_offset)s)
                            ON CONFLICT DO NOTHING
                        ''', {**item, 'kafka_topic': message.topic(),
                              'kafka_partition': message.partition(),
                              'kafka_offset': message.offset()})
            consumer.commit(message=message, asynchronous=False)
            n += 1
            if n % 10 == 0:
                print(f'Passages en station traites={n}', flush=True)
    except KeyboardInterrupt:
        print('Arret propre du station-consumer', flush=True)
    finally:
        consumer.close()
        conn.close()


if __name__ == '__main__':
    main()

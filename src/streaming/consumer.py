"""Consomme Kafka et stocke de facon idempotente dans PostGIS.

Commit Kafka APRES la transaction PostgreSQL. En cas de rediffusion Kafka,
l'unicite event_id empeche une double insertion en base.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

from confluent_kafka import Consumer
import psycopg


SCHEMA_SQL = Path('/app/db/003_streaming.sql')


from .contracts import validate


def db_connect():
    return psycopg.connect(
        host=os.environ['DB_HOST'], port=int(os.getenv('DB_PORT', '5432')),
        dbname=os.environ['DB_NAME'], user=os.environ['DB_USER'],
        password=os.environ['DB_PASSWORD'], autocommit=True,
    )


def main() -> None:
    bootstrap = os.getenv('KAFKA_BOOTSTRAP', 'kafka:9092')
    topic = os.getenv('KAFKA_TOPIC', 'gps.positions.raw')
    group = os.getenv('KAFKA_GROUP_ID', 'casatram-postgis-v1')

    conn = None
    for attempt in range(30):
        try:
            conn = db_connect()
            with conn.cursor() as cur:
                cur.execute(SCHEMA_SQL.read_text(encoding='utf-8'))
            break
        except Exception as exc:
            print(f'PostGIS non pret ({attempt+1}/30): {exc}', flush=True)
            if conn is not None:
                try:
                    conn.close()
                finally:
                    conn = None
            time.sleep(3)
    if conn is None:
        raise RuntimeError('Connexion PostgreSQL impossible')

    consumer = Consumer({'bootstrap.servers': bootstrap, 'group.id': group,
                         'auto.offset.reset': 'earliest', 'enable.auto.commit': False})
    consumer.subscribe([topic])
    print(f'Consumer demarre : topic={topic}, group={group}', flush=True)
    count = 0
    try:
        while True:
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                raise RuntimeError(msg.error())
            raw = msg.value().decode('utf-8', errors='replace')
            try:
                data = validate(json.loads(raw))
                # Les messages de l'ancienne version restent compatibles.
                d = data.get('distance_along_m')
                if d is not None:
                    import math
                    d = float(d)
                    if not math.isfinite(d) or d < 0:
                        raise ValueError('Distance sur parcours invalide')
                seq = data.get('next_direction_sequence')
                if seq is not None:
                    seq = int(seq)
                    if seq < 0:
                        raise ValueError('Sequence station invalide')
                next_node = data.get('next_osm_node_id')
                if next_node is not None and (not isinstance(next_node, str) or not next_node.strip()):
                    raise ValueError('Identifiant prochaine station invalide')
                if (next_node is None) != (seq is None):
                    raise ValueError('Sequence/identifiant prochaine station incoherents')
                data.update(distance_along_m=d, next_direction_sequence=seq,
                            next_osm_node_id=next_node)
                validation_error = None
            except (ValueError, TypeError, KeyError, UnicodeError, OverflowError) as exc:
                data = None
                validation_error = str(exc)

            # La transaction POSTGRESQL precede TOUJOURS le commit de l'offset Kafka.
            with conn.transaction():
                with conn.cursor() as cur:
                    if validation_error:
                        cur.execute('''
                            INSERT INTO gps_live.rejected_events
                              (kafka_topic, kafka_partition, kafka_offset, reason, raw_payload)
                            VALUES (%s, %s, %s, %s, %s)
                            ON CONFLICT (kafka_topic, kafka_partition, kafka_offset) DO NOTHING
                        ''', (msg.topic(), msg.partition(), msg.offset(), validation_error, raw))
                    else:
                        cur.execute('''
                            INSERT INTO gps_live.position_events (
                              event_id, session_id, vehicle_id, trip_id, line_id,
                              osm_relation_id, observed_at, observed_longitude,
                              observed_latitude, speed_kmh, status, source, geom,
                              kafka_topic, kafka_partition, kafka_offset,
                              distance_along_m, next_direction_sequence, next_osm_node_id
                            ) VALUES (
                              %(event_id)s, %(session_id)s, %(vehicle_id)s,
                              %(trip_id)s, %(line_id)s, %(osm_relation_id)s,
                              %(timestamp)s, %(longitude)s, %(latitude)s,
                              %(speed_kmh)s, %(status)s, %(source)s,
                              ST_SetSRID(ST_MakePoint(%(longitude)s, %(latitude)s), 4326),
                              %(kafka_topic)s, %(kafka_partition)s, %(kafka_offset)s,
                              %(distance_along_m)s, %(next_direction_sequence)s, %(next_osm_node_id)s
                            ) ON CONFLICT DO NOTHING
                            RETURNING event_id
                        ''', {**data, 'kafka_topic': msg.topic(), 'kafka_partition': msg.partition(),
                              'kafka_offset': msg.offset()})
                        was_inserted = cur.fetchone() is not None
                        if was_inserted:
                            cur.execute('''
                                INSERT INTO gps_live.latest_positions (
                                  vehicle_id, event_id, session_id, trip_id, line_id,
                                  osm_relation_id, observed_at, observed_longitude,
                                  observed_latitude, speed_kmh, status, geom,
                                  distance_along_m, next_direction_sequence, next_osm_node_id
                                ) VALUES (
                                  %(vehicle_id)s, %(event_id)s, %(session_id)s,
                                  %(trip_id)s, %(line_id)s, %(osm_relation_id)s,
                                  %(timestamp)s, %(longitude)s, %(latitude)s,
                                  %(speed_kmh)s, %(status)s,
                                  ST_SetSRID(ST_MakePoint(%(longitude)s, %(latitude)s), 4326),
                                  %(distance_along_m)s, %(next_direction_sequence)s, %(next_osm_node_id)s
                                ) ON CONFLICT (vehicle_id) DO UPDATE SET
                                  event_id=EXCLUDED.event_id,
                                  session_id=EXCLUDED.session_id,
                                  trip_id=EXCLUDED.trip_id,
                                  line_id=EXCLUDED.line_id,
                                  osm_relation_id=EXCLUDED.osm_relation_id,
                                  observed_at=EXCLUDED.observed_at,
                                  observed_longitude=EXCLUDED.observed_longitude,
                                  observed_latitude=EXCLUDED.observed_latitude,
                                  speed_kmh=EXCLUDED.speed_kmh,
                                  status=EXCLUDED.status,
                                  geom=EXCLUDED.geom,
                                  distance_along_m=EXCLUDED.distance_along_m,
                                  next_direction_sequence=EXCLUDED.next_direction_sequence,
                                  next_osm_node_id=EXCLUDED.next_osm_node_id,
                                  received_at=NOW()
                                WHERE EXCLUDED.observed_at > gps_live.latest_positions.observed_at
                            ''', data)
            consumer.commit(message=msg, asynchronous=False)
            count += 1
            if count % 20 == 0:
                print(f'Kafka messages traites={count} | dernier vehicule={data["vehicle_id"] if data else "REJECTED"}', flush=True)
    except KeyboardInterrupt:
        print('Arret propre du consumer', flush=True)
    finally:
        consumer.close()
        conn.close()


if __name__ == '__main__':
    main()

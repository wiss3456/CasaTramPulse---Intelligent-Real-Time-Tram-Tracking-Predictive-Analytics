"""Emet 8 nouvelles positions GPS simulees a chaque intervalle dans Kafka."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
import uuid

from confluent_kafka import Producer
from confluent_kafka.admin import AdminClient, NewTopic

from .live_simulator import load_routes, make_fleet
from .station_transitions import snapshot, event_from_transition


def get_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def ensure_topic(bootstrap: str, topic: str) -> None:
    for attempt in range(30):
        try:
            admin = AdminClient({'bootstrap.servers': bootstrap, 'socket.timeout.ms': 5000})
            topics = admin.list_topics(timeout=8).topics
            if topic not in topics:
                futures = admin.create_topics([NewTopic(topic, num_partitions=4, replication_factor=1)])
                try:
                    futures[topic].result(timeout=20)
                except Exception as exc:
                    if 'TOPIC_ALREADY_EXISTS' not in str(exc):
                        raise
            print(f'Topic Kafka disponible : {topic}', flush=True)
            return
        except Exception as exc:
            print(f'Kafka indisponible ({attempt + 1}/30): {exc}', flush=True)
            time.sleep(3)
    raise RuntimeError('Kafka ne repond pas')


def main() -> None:
    bootstrap = os.getenv('KAFKA_BOOTSTRAP', 'kafka:9092')
    topic = os.getenv('KAFKA_TOPIC', 'gps.positions.raw')
    station_topic = os.getenv('KAFKA_STATION_TOPIC', 'gps.station.events')
    gold_dir = Path(os.getenv('GOLD_DIR', '/app/data/gold/simulation_network'))
    interval = float(os.getenv('GPS_INTERVAL_SECONDS', '5'))
    noise = float(os.getenv('GPS_NOISE_METERS', '3'))
    factor = float(os.getenv('SIM_SPEED_FACTOR', '1'))
    maximum_ticks = get_int('STREAM_MAX_TICKS', 0)
    if not (0 < interval <= 60 and 0 < factor <= 20 and 0 <= noise <= 100 and maximum_ticks >= 0):
        raise ValueError('Parametres GPS invalides')

    routes = load_routes(gold_dir)
    fleet = make_fleet(routes, seed=get_int('STREAM_SEED', 42))
    print(f'Reseau Gold : {len(routes)} lignes, {len(fleet)} rames', flush=True)
    ensure_topic(bootstrap, topic)
    ensure_topic(bootstrap, station_topic)
    producer = Producer({'bootstrap.servers': bootstrap, 'enable.idempotence': True,
                         'acks': 'all', 'message.timeout.ms': 30000})
    session_id = uuid.uuid4()
    print(f'Session de streaming : {session_id}; topic={topic}; intervalle={interval}s', flush=True)

    tick = 0
    deadline = time.monotonic()
    try:
        while maximum_ticks == 0 or tick < maximum_ticks:
            when = datetime.now(timezone.utc).isoformat()
            errors: list[str] = []

            def delivered(err, _msg):
                if err:
                    errors.append(str(err))

            station_messages = 0
            for vehicle in fleet:
                before = snapshot(vehicle) if tick else None
                if tick:
                    vehicle.tick(interval * factor)
                lon, lat = vehicle.observed_position(noise)
                next_idx = vehicle.next_station_index()
                next_seq = vehicle.route.station_sequences[next_idx] if next_idx is not None else None
                next_node = vehicle.route.station_node_ids[next_idx] if next_idx is not None else None
                payload = {
                    'event_id': str(uuid.uuid5(session_id, f'{vehicle.vehicle_id}:{tick}')),
                    'session_id': str(session_id),
                    'vehicle_id': vehicle.vehicle_id,
                    'trip_id': vehicle.trip_id,
                    'line_id': vehicle.line_id,
                    'osm_relation_id': vehicle.route.relation_id,
                    'timestamp': when,
                    'longitude': lon, 'latitude': lat,
                    'speed_kmh': round(vehicle.speed_kmh, 2),
                    'status': vehicle.status,
                    'source': 'simulated',
                    'distance_along_m': round(vehicle.distance_m, 3),
                    'next_direction_sequence': next_seq,
                    'next_osm_node_id': next_node,
                }
                producer.produce(topic=topic, key=vehicle.vehicle_id,
                                 value=json.dumps(payload, separators=(',', ':')).encode('utf-8'),
                                 on_delivery=delivered)
                station_event = event_from_transition(vehicle, before,
                                                       session_id=session_id, timestamp=when)
                if station_event is not None:
                    producer.produce(topic=station_topic, key=vehicle.vehicle_id,
                                     value=json.dumps(station_event, separators=(',', ':')).encode('utf-8'),
                                     on_delivery=delivered)
                    station_messages += 1
                producer.poll(0)
            unsent = producer.flush(timeout=25)
            if unsent or errors:
                raise RuntimeError(f'Publication Kafka echouee : {unsent} non transmis; {errors[:2]}')
            tick += 1
            if tick % 6 == 0 or tick == 1:
                print(f'{when} | tick={tick} | {len(fleet)} positions publiees | {station_messages} passages | session={session_id}', flush=True)
            deadline += interval
            time.sleep(max(0.0, deadline - time.monotonic()))
    except KeyboardInterrupt:
        print('Arret propre du producer', flush=True)
    finally:
        producer.flush(10)


if __name__ == '__main__':
    main()

-- Etape 10 CasaTram : migration additive et idempotente.
-- Ne modifie ni tram.* historique, ni les schemas gps_bronze/silver/gold.
ALTER TABLE gps_live.position_events
    ADD COLUMN IF NOT EXISTS distance_along_m DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS next_direction_sequence INTEGER,
    ADD COLUMN IF NOT EXISTS next_osm_node_id TEXT;
ALTER TABLE gps_live.latest_positions
    ADD COLUMN IF NOT EXISTS distance_along_m DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS next_direction_sequence INTEGER,
    ADD COLUMN IF NOT EXISTS next_osm_node_id TEXT;

CREATE TABLE IF NOT EXISTS gps_live.station_events (
    event_id UUID PRIMARY KEY,
    session_id UUID NOT NULL,
    trip_id TEXT NOT NULL,
    vehicle_id TEXT NOT NULL,
    line_id TEXT NOT NULL,
    osm_relation_id TEXT NOT NULL,
    direction_sequence INTEGER NOT NULL,
    osm_node_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK(event_type IN ('ARRIVAL', 'DEPARTURE')),
    occurred_at TIMESTAMPTZ NOT NULL,
    distance_along_m DOUBLE PRECISION NOT NULL CHECK(distance_along_m >= 0),
    source TEXT NOT NULL CHECK(source = 'simulated'),
    kafka_topic TEXT NOT NULL,
    kafka_partition INTEGER NOT NULL,
    kafka_offset BIGINT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(kafka_topic, kafka_partition, kafka_offset)
);
CREATE INDEX IF NOT EXISTS live_station_events_vehicle_time_idx
    ON gps_live.station_events(vehicle_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS live_station_events_trip_idx
    ON gps_live.station_events(session_id, trip_id, occurred_at);

CREATE TABLE IF NOT EXISTS gps_live.rejected_station_events (
    kafka_topic TEXT NOT NULL,
    kafka_partition INTEGER NOT NULL,
    kafka_offset BIGINT NOT NULL,
    reason TEXT NOT NULL,
    raw_payload TEXT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (kafka_topic, kafka_partition, kafka_offset)
);

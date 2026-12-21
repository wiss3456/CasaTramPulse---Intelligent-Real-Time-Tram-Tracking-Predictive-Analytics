CREATE SCHEMA IF NOT EXISTS gps_live;

CREATE TABLE IF NOT EXISTS gps_live.position_events (
    event_id UUID PRIMARY KEY,
    session_id UUID NOT NULL,
    vehicle_id TEXT NOT NULL,
    trip_id TEXT NOT NULL,
    line_id TEXT NOT NULL,
    osm_relation_id TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    observed_longitude DOUBLE PRECISION NOT NULL,
    observed_latitude DOUBLE PRECISION NOT NULL,
    speed_kmh DOUBLE PRECISION NOT NULL,
    status TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source = 'simulated'),
    geom geometry(Point, 4326) NOT NULL,
    kafka_topic TEXT NOT NULL,
    kafka_partition INTEGER NOT NULL,
    kafka_offset BIGINT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (kafka_topic, kafka_partition, kafka_offset)
);

CREATE INDEX IF NOT EXISTS position_events_vehicle_time_idx
    ON gps_live.position_events(vehicle_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS position_events_time_idx
    ON gps_live.position_events(observed_at DESC);
CREATE INDEX IF NOT EXISTS position_events_geom_idx
    ON gps_live.position_events USING GIST(geom);

CREATE TABLE IF NOT EXISTS gps_live.latest_positions (
    vehicle_id TEXT PRIMARY KEY,
    event_id UUID NOT NULL,
    session_id UUID NOT NULL,
    trip_id TEXT NOT NULL,
    line_id TEXT NOT NULL,
    osm_relation_id TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    observed_longitude DOUBLE PRECISION NOT NULL,
    observed_latitude DOUBLE PRECISION NOT NULL,
    speed_kmh DOUBLE PRECISION NOT NULL,
    status TEXT NOT NULL,
    geom geometry(Point, 4326) NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS latest_positions_geom_idx
    ON gps_live.latest_positions USING GIST(geom);

CREATE TABLE IF NOT EXISTS gps_live.rejected_events (
    kafka_topic TEXT NOT NULL,
    kafka_partition INTEGER NOT NULL,
    kafka_offset BIGINT NOT NULL,
    reason TEXT NOT NULL,
    raw_payload TEXT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (kafka_topic, kafka_partition, kafka_offset)
);


CREATE SCHEMA IF NOT EXISTS gps_ops;
CREATE SCHEMA IF NOT EXISTS gps_bronze;

CREATE TABLE IF NOT EXISTS gps_ops.live_ingest_offsets (
    source_name text NOT NULL CHECK (source_name IN ('position_events','rejected_events')),
    kafka_topic text NOT NULL,
    kafka_partition integer NOT NULL,
    last_offset bigint NOT NULL CHECK (last_offset >= 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_name,kafka_topic,kafka_partition)
);

CREATE TABLE IF NOT EXISTS gps_bronze.live_positions (
    event_id uuid PRIMARY KEY,
    session_id uuid NOT NULL,
    vehicle_id text NOT NULL,
    trip_id text NOT NULL,
    line_id text NOT NULL,
    osm_relation_id text NOT NULL,
    observed_at timestamptz NOT NULL,
    observed_longitude double precision NOT NULL,
    observed_latitude double precision NOT NULL,
    speed_kmh double precision NOT NULL,
    status text NOT NULL,
    source text NOT NULL,
    geom geometry(Point,4326) NOT NULL,
    kafka_topic text NOT NULL,
    kafka_partition integer NOT NULL,
    kafka_offset bigint NOT NULL,
    received_at timestamptz NOT NULL,
    batch_id uuid NOT NULL,
    ingested_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(kafka_topic,kafka_partition,kafka_offset)
);
CREATE INDEX IF NOT EXISTS live_positions_ingested_idx ON gps_bronze.live_positions(ingested_at);
CREATE INDEX IF NOT EXISTS live_positions_batch_idx ON gps_bronze.live_positions(batch_id);
CREATE INDEX IF NOT EXISTS live_positions_vehicle_idx ON gps_bronze.live_positions(session_id, vehicle_id, kafka_offset);

CREATE TABLE IF NOT EXISTS gps_bronze.live_rejections (
    kafka_topic text NOT NULL,
    kafka_partition integer NOT NULL,
    kafka_offset bigint NOT NULL,
    reason text NOT NULL,
    raw_payload text NOT NULL,
    received_at timestamptz NOT NULL,
    batch_id uuid NOT NULL,
    ingested_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(kafka_topic,kafka_partition,kafka_offset)
);
CREATE INDEX IF NOT EXISTS live_rejections_batch_idx ON gps_bronze.live_rejections(batch_id);

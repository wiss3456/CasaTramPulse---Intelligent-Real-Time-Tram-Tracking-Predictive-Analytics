CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS tram;

CREATE TABLE IF NOT EXISTS tram.simulation_runs (
    run_id text PRIMARY KEY,
    network_sha256 text NOT NULL,
    source_dir text NOT NULL,
    start_date date NOT NULL,
    end_date date NOT NULL,
    days int NOT NULL CHECK (days > 0),
    seed integer,
    status text NOT NULL CHECK (status IN ('LOADING','COMPLETE')),
    positions_count bigint NOT NULL DEFAULT 0,
    trips_count bigint NOT NULL DEFAULT 0,
    events_count bigint NOT NULL DEFAULT 0,
    incidents_count bigint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz
);

CREATE TABLE IF NOT EXISTS tram.routes (
    network_sha256 text NOT NULL,
    osm_relation_id text NOT NULL,
    line_id text NOT NULL,
    geom geometry(LineString, 4326) NOT NULL,
    PRIMARY KEY (network_sha256, osm_relation_id)
);
CREATE INDEX IF NOT EXISTS routes_geom_gix ON tram.routes USING gist (geom);

CREATE TABLE IF NOT EXISTS tram.stations (
    network_sha256 text NOT NULL,
    osm_relation_id text NOT NULL,
    direction_sequence integer NOT NULL,
    osm_node_id text NOT NULL,
    projected_distance_m double precision NOT NULL CHECK (projected_distance_m >= 0),
    longitude double precision NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    latitude double precision NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    geom geometry(Point, 4326) GENERATED ALWAYS AS
       (ST_SetSRID(ST_MakePoint(longitude, latitude),4326)) STORED,
    PRIMARY KEY (network_sha256, osm_relation_id, direction_sequence),
    FOREIGN KEY (network_sha256, osm_relation_id)
      REFERENCES tram.routes (network_sha256, osm_relation_id)
);
CREATE INDEX IF NOT EXISTS stations_geom_gix ON tram.stations USING gist (geom);

CREATE TABLE IF NOT EXISTS tram.vehicles (
    run_id text NOT NULL REFERENCES tram.simulation_runs(run_id),
    vehicle_id text NOT NULL,
    line_id text NOT NULL,
    PRIMARY KEY (run_id, vehicle_id)
);

CREATE TABLE IF NOT EXISTS tram.vehicle_trips (
    run_id text NOT NULL REFERENCES tram.simulation_runs(run_id),
    trip_id text NOT NULL,
    vehicle_id text NOT NULL,
    line_id text NOT NULL,
    osm_relation_id text NOT NULL,
    departure_time timestamptz NOT NULL,
    arrival_time timestamptz,
    scheduled_departure_time timestamptz,
    trip_status text NOT NULL,
    distance_m double precision,
    weather_scenario text,
    source text NOT NULL DEFAULT 'simulated' CHECK(source='simulated'),
    PRIMARY KEY (run_id, trip_id),
    FOREIGN KEY (run_id, vehicle_id) REFERENCES tram.vehicles(run_id, vehicle_id),
    CHECK (arrival_time IS NULL OR arrival_time >= departure_time)
);
CREATE INDEX IF NOT EXISTS vehicle_trips_vehicle_idx ON tram.vehicle_trips(run_id,vehicle_id,departure_time);

CREATE TABLE IF NOT EXISTS tram.gps_positions (
    run_id text NOT NULL,
    trip_id text NOT NULL,
    vehicle_id text NOT NULL,
    line_id text NOT NULL,
    osm_relation_id text NOT NULL,
    observed_at timestamptz NOT NULL,
    true_longitude double precision NOT NULL CHECK (true_longitude BETWEEN -180 AND 180),
    true_latitude double precision NOT NULL CHECK (true_latitude BETWEEN -90 AND 90),
    observed_longitude double precision NOT NULL CHECK (observed_longitude BETWEEN -180 AND 180),
    observed_latitude double precision NOT NULL CHECK (observed_latitude BETWEEN -90 AND 90),
    geom geometry(Point, 4326) GENERATED ALWAYS AS
       (ST_SetSRID(ST_MakePoint(observed_longitude,observed_latitude),4326)) STORED,
    distance_along_m double precision NOT NULL CHECK(distance_along_m >= 0),
    speed_kmh double precision NOT NULL CHECK(speed_kmh >= 0),
    status text,
    next_osm_node_id text,
    weather_scenario text,
    source text NOT NULL DEFAULT 'simulated' CHECK(source='simulated'),
    PRIMARY KEY (run_id, trip_id, observed_at),
    FOREIGN KEY (run_id, trip_id) REFERENCES tram.vehicle_trips(run_id,trip_id)
);
CREATE INDEX IF NOT EXISTS gps_positions_vehicle_time_idx ON tram.gps_positions(run_id,vehicle_id,observed_at DESC);
CREATE INDEX IF NOT EXISTS gps_positions_geom_gix ON tram.gps_positions USING gist (geom);

CREATE TABLE IF NOT EXISTS tram.station_events (
    run_id text NOT NULL,
    trip_id text NOT NULL,
    event_seq integer NOT NULL,
    vehicle_id text NOT NULL,
    osm_relation_id text NOT NULL,
    osm_node_id text NOT NULL,
    direction_sequence integer NOT NULL,
    event_type text NOT NULL CHECK(event_type IN ('ARRIVAL','DEPARTURE')),
    occurred_at timestamptz NOT NULL,
    distance_along_m double precision,
    source text NOT NULL DEFAULT 'simulated' CHECK(source='simulated'),
    PRIMARY KEY (run_id, trip_id, event_seq),
    FOREIGN KEY (run_id,trip_id) REFERENCES tram.vehicle_trips(run_id,trip_id)
);

CREATE TABLE IF NOT EXISTS tram.turnarounds (
    run_id text NOT NULL,
    preceding_trip_id text NOT NULL,
    vehicle_id text NOT NULL,
    arrival_time timestamptz NOT NULL,
    next_departure_time timestamptz NOT NULL,
    duration_s double precision NOT NULL CHECK(duration_s >= 0),
    from_relation text NOT NULL,
    to_relation text NOT NULL,
    PRIMARY KEY (run_id,preceding_trip_id),
    FOREIGN KEY (run_id,preceding_trip_id) REFERENCES tram.vehicle_trips(run_id,trip_id),
    CHECK(next_departure_time >= arrival_time)
);

CREATE TABLE IF NOT EXISTS tram.incidents_ground_truth (
    run_id text NOT NULL REFERENCES tram.simulation_runs(run_id),
    incident_id text NOT NULL,
    trip_id text NOT NULL,
    vehicle_id text NOT NULL,
    incident_type text NOT NULL,
    start_time timestamptz NOT NULL,
    end_time timestamptz NOT NULL,
    distance_along_m double precision,
    source text NOT NULL DEFAULT 'simulated' CHECK(source='simulated'),
    PRIMARY KEY (run_id,incident_id),
    FOREIGN KEY (run_id,trip_id) REFERENCES tram.vehicle_trips(run_id,trip_id),
    CHECK(end_time >= start_time)
);
-- Cette table de vérité terrain est réservée aux évaluations ML, pas à l'API publique.

CREATE OR REPLACE VIEW tram.vehicle_latest_positions AS
SELECT DISTINCT ON (run_id, vehicle_id)
    run_id, vehicle_id, trip_id, line_id, osm_relation_id, observed_at,
    observed_latitude, observed_longitude, speed_kmh, status, geom
FROM tram.gps_positions
ORDER BY run_id, vehicle_id, observed_at DESC;

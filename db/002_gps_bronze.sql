-- Nouvelle couche GPS; n'affecte pas les tables tram existantes.
CREATE SCHEMA IF NOT EXISTS gps_bronze;
CREATE TABLE IF NOT EXISTS gps_bronze.raw_positions (
    run_id text NOT NULL,
    source_date date NOT NULL,
    source_row integer NOT NULL,
    trip_id text,
    vehicle_id text,
    line_id text,
    osm_relation_id text,
    observed_at timestamptz,
    observed_longitude double precision,
    observed_latitude double precision,
    true_longitude double precision,
    true_latitude double precision,
    speed_kmh double precision,
    distance_along_m double precision,
    vehicle_status text,
    weather_scenario text,
    source text,
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, source_date, source_row),
    FOREIGN KEY (run_id) REFERENCES tram.simulation_runs(run_id)
);
CREATE INDEX IF NOT EXISTS gps_bronze_run_trip_time_idx
ON gps_bronze.raw_positions(run_id, trip_id, observed_at);

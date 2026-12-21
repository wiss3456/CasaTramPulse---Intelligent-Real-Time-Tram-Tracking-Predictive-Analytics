{{ config(materialized='incremental', unique_key='event_id', incremental_strategy='delete+insert', on_schema_change='fail') }}

WITH network AS (
    SELECT r.osm_relation_id, r.line_id, r.geom,
           ROW_NUMBER() OVER (
               PARTITION BY r.osm_relation_id, r.line_id
               ORDER BY sr.completed_at DESC NULLS LAST, sr.network_sha256 DESC
           ) AS rn
    FROM {{ source('tram','simulation_runs') }} sr
    JOIN {{ source('tram_live','routes') }} r ON r.network_sha256=sr.network_sha256
    WHERE sr.status='COMPLETE'
), chronological AS (
    SELECT p.*,
           LAG(p.observed_at) OVER (
               PARTITION BY p.session_id, p.vehicle_id
               ORDER BY p.kafka_offset
           ) AS prev_observed_at,
           LAG(p.geom) OVER (
               PARTITION BY p.session_id, p.vehicle_id
               ORDER BY p.kafka_offset
           ) AS prev_geom
    FROM {{ source('live_bronze','live_positions') }} p
), measured AS (
    SELECT p.*,
           ST_Distance(p.geom::geography,n.geom::geography) AS distance_to_rail_m,
           EXTRACT(EPOCH FROM p.observed_at-p.prev_observed_at) AS delta_seconds,
           CASE
             WHEN p.prev_observed_at IS NOT NULL
              AND p.observed_at > p.prev_observed_at
             THEN 3.6 * ST_Distance(p.geom::geography,p.prev_geom::geography)
                  / EXTRACT(EPOCH FROM p.observed_at-p.prev_observed_at)
             ELSE NULL
           END AS calculated_speed_kmh
    FROM chronological p
    LEFT JOIN network n
      ON n.osm_relation_id=p.osm_relation_id
     AND n.line_id=p.line_id AND n.rn=1
), classified AS (
    SELECT m.*,
       CASE
         WHEN m.source IS DISTINCT FROM 'simulated' THEN 'INVALID_SOURCE'
         WHEN m.line_id NOT IN ('T1','T2','T3','T4') THEN 'INVALID_LINE'
         WHEN m.distance_to_rail_m IS NULL THEN 'UNKNOWN_ROUTE'
         WHEN m.prev_observed_at IS NOT NULL
          AND m.observed_at <= m.prev_observed_at THEN 'NON_MONOTONIC_TIME'
         WHEN m.calculated_speed_kmh > 110 THEN 'IMPOSSIBLE_JUMP'
         WHEN m.distance_to_rail_m > 120 THEN 'OFF_TRACK'
         ELSE 'VALID'
       END AS quality_status
    FROM measured m
)
SELECT event_id,session_id,vehicle_id,trip_id,line_id,osm_relation_id,
       observed_at,observed_longitude,observed_latitude,speed_kmh,status,source,
       geom,kafka_topic,kafka_partition,kafka_offset,received_at,batch_id,ingested_at,
       prev_observed_at,delta_seconds,calculated_speed_kmh,distance_to_rail_m,
       quality_status
FROM classified
{% if is_incremental() %}
-- Recalcule une marge de 24 h pour les observations arrivees tardivement.
-- Le contexte LAG reste complet, car le filtre est applique apres les fenetres.
WHERE ingested_at >= (
    SELECT COALESCE(MAX(ingested_at)-interval '1 day', '1970-01-01'::timestamptz)
    FROM {{ this }}
)
{% endif %}


  
    

  create  table "casatram"."gps_gold"."gold_gps_enriched__dbt_tmp"
  
  
    as
  
  (
    SELECT p.run_id, p.trip_id, p.vehicle_id, p.line_id, p.osm_relation_id,
       p.observed_at, p.observed_longitude, p.observed_latitude,
       p.speed_kmh, p.distance_along_m, p.vehicle_status,
       ns.osm_node_id AS next_station_id,
       ns.direction_sequence AS next_station_sequence,
       greatest(ns.projected_distance_m - p.distance_along_m, 0) AS distance_to_next_station_m,
       ST_SetSRID(ST_MakePoint(p.observed_longitude,p.observed_latitude),4326) AS geom
FROM "casatram"."gps_silver"."silver_valid_positions" p
LEFT JOIN "casatram"."tram"."simulation_runs" r ON r.run_id = p.run_id
LEFT JOIN LATERAL (
    SELECT s.osm_node_id, s.direction_sequence, s.projected_distance_m
    FROM "casatram"."tram"."stations" s
    WHERE s.network_sha256=r.network_sha256
      AND s.osm_relation_id=p.osm_relation_id
      AND s.projected_distance_m > p.distance_along_m + 0.01
    ORDER BY s.projected_distance_m, s.direction_sequence
    LIMIT 1
) ns ON true
  );
  
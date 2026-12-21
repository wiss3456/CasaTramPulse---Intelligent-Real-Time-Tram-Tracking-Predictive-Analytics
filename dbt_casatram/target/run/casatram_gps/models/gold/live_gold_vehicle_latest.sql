
  create view "casatram"."gps_gold"."live_gold_vehicle_latest__dbt_tmp"
    
    
  as (
    
-- VUE ANALYTIQUE : n'est PAS le flux operationnel instantane gps_live.latest_positions.
SELECT DISTINCT ON (vehicle_id)
       vehicle_id,event_id,session_id,trip_id,line_id,osm_relation_id,
       observed_at,observed_longitude,observed_latitude,speed_kmh,status,geom,
       distance_to_rail_m
FROM "casatram"."gps_silver"."live_silver_valid_positions"
ORDER BY vehicle_id,observed_at DESC,event_id DESC
  );
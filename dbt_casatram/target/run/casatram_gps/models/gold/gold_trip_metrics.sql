
  
    

  create  table "casatram"."gps_gold"."gold_trip_metrics__dbt_tmp"
  
  
    as
  
  (
    SELECT run_id,trip_id,vehicle_id,line_id,osm_relation_id,
       count(*) AS gps_count,
       min(observed_at) AS first_position_at,
       max(observed_at) AS last_position_at,
       round(avg(speed_kmh)::numeric,2) AS mean_speed_kmh,
       max(distance_along_m) - min(distance_along_m) AS distance_covered_m,
       sum(CASE WHEN vehicle_status='DWELLING' THEN 1 ELSE 0 END) AS dwell_observations
FROM "casatram"."gps_silver"."silver_valid_positions"
GROUP BY run_id,trip_id,vehicle_id,line_id,osm_relation_id
  );
  
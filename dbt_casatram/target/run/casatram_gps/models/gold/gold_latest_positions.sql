
  
    

  create  table "casatram"."gps_gold"."gold_latest_positions__dbt_tmp"
  
  
    as
  
  (
    SELECT DISTINCT ON (run_id,vehicle_id)
       run_id,trip_id,vehicle_id,line_id,osm_relation_id,
       observed_at,observed_longitude,observed_latitude,speed_kmh,vehicle_status,
       next_station_id,distance_to_next_station_m,geom
FROM "casatram"."gps_gold"."gold_gps_enriched"
ORDER BY run_id,vehicle_id,observed_at DESC
  );
  
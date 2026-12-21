
  
    

  create  table "casatram"."gps_silver"."silver_positions__dbt_tmp"
  
  
    as
  
  (
    WITH ranked AS (
    SELECT p.*,
           row_number() OVER (
               PARTITION BY run_id, trip_id, observed_at
               ORDER BY source_date,source_row
           ) AS duplicate_rank
    FROM "casatram"."gps_bronze"."raw_positions" p
), quality AS (
    SELECT *,
      CASE
        WHEN trip_id IS NULL OR btrim(trip_id) = '' OR vehicle_id IS NULL OR btrim(vehicle_id) = '' THEN 'MISSING_ID'
        WHEN observed_at IS NULL THEN 'INVALID_TIMESTAMP'
        WHEN observed_latitude IS NULL OR observed_longitude IS NULL
          OR observed_latitude NOT BETWEEN -90 AND 90
          OR observed_longitude NOT BETWEEN -180 AND 180
          OR observed_latitude::text IN ('NaN','Infinity','-Infinity')
          OR observed_longitude::text IN ('NaN','Infinity','-Infinity')
          THEN 'INVALID_COORDINATES'
        WHEN speed_kmh IS NULL OR speed_kmh < 0 OR speed_kmh > 100 OR speed_kmh::text IN ('NaN','Infinity','-Infinity') THEN 'INVALID_SPEED'
        WHEN distance_along_m IS NULL OR distance_along_m < 0 OR distance_along_m::text IN ('NaN','Infinity','-Infinity') THEN 'INVALID_DISTANCE'
        WHEN source IS DISTINCT FROM 'simulated' THEN 'INVALID_SOURCE'
        WHEN duplicate_rank > 1 THEN 'DUPLICATE'
        ELSE 'VALID'
      END AS quality_status
    FROM ranked
)
SELECT run_id,source_date,source_row,trip_id,vehicle_id,line_id,osm_relation_id,
       observed_at,observed_longitude,observed_latitude,true_longitude,true_latitude,
       speed_kmh,distance_along_m,vehicle_status,weather_scenario,source,
       duplicate_rank,quality_status,
       concat_ws('|',run_id,source_date::text,source_row::text) AS observation_key
FROM quality
  );
  
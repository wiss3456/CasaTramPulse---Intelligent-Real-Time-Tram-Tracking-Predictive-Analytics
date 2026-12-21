
  create view "casatram"."gps_gold"."live_gold_quality_hourly__dbt_tmp"
    
    
  as (
    
WITH checks AS (
    SELECT date_trunc('hour', observed_at) AS hour_utc,
           line_id,quality_status,count(*) AS observations
    FROM "casatram"."gps_silver"."live_silver_positions"
    GROUP BY 1,2,3
), malformed AS (
    SELECT date_trunc('hour',received_at) AS hour_utc,
           'UNKNOWN'::text AS line_id,
           'REJECTED_CONTRACT'::text AS quality_status,
           count(*) AS observations
    FROM "casatram"."gps_bronze"."live_rejections"
    GROUP BY 1
)
SELECT * FROM checks
UNION ALL
SELECT * FROM malformed
  );

  
    

  create  table "casatram"."gps_gold"."gold_quality_metrics__dbt_tmp"
  
  
    as
  
  (
    SELECT run_id, source_date, quality_status, count(*) AS observations
FROM "casatram"."gps_silver"."silver_positions"
GROUP BY run_id,source_date,quality_status
  );
  
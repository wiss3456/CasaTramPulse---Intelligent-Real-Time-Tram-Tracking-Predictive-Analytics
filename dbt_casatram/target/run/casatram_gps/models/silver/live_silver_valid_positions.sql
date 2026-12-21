
  create view "casatram"."gps_silver"."live_silver_valid_positions__dbt_tmp"
    
    
  as (
    
SELECT *
FROM "casatram"."gps_silver"."live_silver_positions"
WHERE quality_status='VALID'
  );
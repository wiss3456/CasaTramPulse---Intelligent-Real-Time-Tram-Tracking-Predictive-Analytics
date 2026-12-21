
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  SELECT run_id,trip_id,observed_at
FROM "casatram"."gps_silver"."silver_valid_positions"
GROUP BY run_id,trip_id,observed_at
HAVING count(*) > 1
  
  
      
    ) dbt_internal_test
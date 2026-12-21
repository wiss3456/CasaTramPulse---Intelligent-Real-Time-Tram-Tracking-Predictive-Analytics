
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  SELECT * FROM "casatram"."gps_gold"."gold_gps_enriched" WHERE speed_kmh < 0
  
  
      
    ) dbt_internal_test

    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select vehicle_id
from "casatram"."gps_gold"."live_gold_vehicle_latest"
where vehicle_id is null



  
  
      
    ) dbt_internal_test
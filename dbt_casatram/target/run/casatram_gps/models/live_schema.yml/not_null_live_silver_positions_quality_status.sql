
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select quality_status
from "casatram"."gps_silver"."live_silver_positions"
where quality_status is null



  
  
      
    ) dbt_internal_test
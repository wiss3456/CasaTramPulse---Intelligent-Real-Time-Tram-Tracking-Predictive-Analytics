
    
    

select
    observation_key as unique_field,
    count(*) as n_records

from "casatram"."gps_silver"."silver_valid_positions"
where observation_key is not null
group by observation_key
having count(*) > 1



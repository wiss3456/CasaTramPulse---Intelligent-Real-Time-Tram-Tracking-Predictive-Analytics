
    
    

select
    event_id as unique_field,
    count(*) as n_records

from "casatram"."gps_silver"."live_silver_valid_positions"
where event_id is not null
group by event_id
having count(*) > 1



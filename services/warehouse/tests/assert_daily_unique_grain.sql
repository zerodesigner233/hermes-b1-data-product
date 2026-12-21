-- mart_jobs_daily 粒度唯一：(stat_date, region, source)
select stat_date, region, source, count(*) as n
from {{ ref('mart_jobs_daily') }}
group by 1, 2, 3
having count(*) > 1

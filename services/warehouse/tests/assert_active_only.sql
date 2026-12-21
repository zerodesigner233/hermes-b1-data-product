-- mart_jobs_active 只能包含在报公告的岗位（且每个 dedupe_key 一行）
select m.row_id
from {{ ref('mart_jobs_active') }} m
left join {{ ref('stg_announcements') }} a on a.url = m.source_url
where a.url is null or not a.is_active

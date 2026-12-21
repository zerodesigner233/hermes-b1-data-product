-- mart_jobs_active：当前在报岗位宽表（列契约见 docs/adr/0005-data-model.md §2）
with p as (
    select * from {{ ref('stg_positions') }}
),
a as (
    select * from {{ ref('stg_announcements') }}
),
asof_d as (
    select cast('{{ var("as_of_date") }}' as date) as d
)
select
    p.dedupe_key as row_id,
    p.source,
    a.url as source_url,
    p.region,
    p.unit,
    p.name,
    p.headcount,
    p.degree_ok,
    p.fresh_ok,
    p.major_unlimited,
    p.major_cs,
    p.match,
    a.publish_date,
    a.deadline,
    case
        when a.deadline is null then null
        else date_diff('day', (select d from asof_d), a.deadline)
    end as days_to_deadline,
    a.needs_manual_review,
    p.first_seen,
    p.last_seen,
    (select cast(max(last_seen) as date) from p) as data_as_of
from p
inner join a on a.url = p.announcement_url
where a.is_active

-- mart_jobs_daily：近 N 天（var daily_window_days）按日/地区/来源的趋势
{% set window_days = var('daily_window_days') | int %}
with dates as (
    select
        cast(unnest(generate_series(
            cast('{{ var("as_of_date") }}' as date) - ({{ window_days - 1 }}),
            cast('{{ var("as_of_date") }}' as date),
            interval 1 day
        )) as date) as stat_date
),
p as (
    select * from {{ ref('stg_positions') }}
),
joined as (
    select
        d.stat_date,
        p.region,
        p.source,
        p.first_seen,
        p.deadline_hint,
        p.major_unlimited,
        p.major_cs
    from dates d
    left join (
        select pp.*, a.deadline as deadline_hint
        from p pp
        left join {{ ref('stg_announcements') }} a on a.url = pp.announcement_url
    ) p on true
)
select
    stat_date,
    coalesce(region, '未知') as region,
    source,
    count(*) filter (where cast(first_seen as date) = stat_date) as new_count,
    count(*) filter (where deadline_hint is not null and deadline_hint = stat_date - 1) as expired_count,
    count(*) filter (where deadline_hint is null or deadline_hint >= stat_date) as active_count,
    count(*) filter (where (deadline_hint is null or deadline_hint >= stat_date)
                      and (major_unlimited or major_cs)) as match_count
from joined
group by 1, 2, 3

{{ config(materialized='view') }}

with src as (
    select * from {{ ref('raw_announcements') }}
),
date_list as (
    select
        *,
        regexp_extract_all(
            coalesce(deadline_text, ''),
            '\d{4}\s*[年./\-]\s*\d{1,2}\s*[月./\-]\s*\d{1,2}\s*日?'
        ) as raw_matches
    from src
),
parsed_dates as (
    select
        *,
        list_filter(
            list_transform(
                raw_matches,
                lambda x: try_cast(
                    trim(regexp_replace(
                        replace(replace(replace(replace(replace(x, '年', '-'), '月', '-'), '日', ''), '.', '-'), '/', '-'),
                        '\s+', '', 'g'
                    )) as date
                )
            ),
            lambda d: d is not null
        ) as dlist
    from date_list
),
normalized as (
    select
        trim(url) as url,
        trim(source) as source,
        nullif(trim(coalesce(source_id, '')), '') as source_id,
        nullif(trim(coalesce(region, '')), '') as region,
        trim(title) as title,
        try_cast(publish_date as date) as publish_date,
        -- 口径（DES-01 C14–C16）：两个日期且有区间符/“报名时间/起止”取后一个；单日期含“截止”取该日期；无日期 → NULL
        case
            when len(dlist) = 0 then null
            when len(dlist) >= 2 and (
                regexp_matches(coalesce(deadline_text, ''), '至|到|—|–|~|～')
                or coalesce(deadline_text, '') like '%报名时间%'
                or coalesce(deadline_text, '') like '%起止%'
            ) then dlist[-1]
            else dlist[1]
        end as deadline,
        try_cast(headcount as integer) as headcount,
        try_cast(first_seen as timestamptz) as first_seen,
        try_cast(last_seen as timestamptz) as last_seen
    from parsed_dates
)
select
    url,
    source,
    source_id,
    region,
    title,
    publish_date,
    deadline,
    headcount,
    first_seen,
    last_seen,
    -- 口径 C17/C18：deadline NULL → 在报（待人工确认）；否则 deadline >= as_of_date
    (deadline is null or deadline >= cast('{{ var("as_of_date") }}' as date)) as is_active,
    (deadline is null) as needs_manual_review
from normalized

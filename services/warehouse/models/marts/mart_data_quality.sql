-- mart_data_quality：按来源的解析失败率 / 缺失率 / 重复率 / 死信数（DES-01 §2）
with p as (
    select * from {{ ref('raw_positions') }}
),
parsed as (
    select
        *,
        (
            trim(coalesce(unit, '')) <> ''
            and trim(coalesce(name, '')) <> ''
            and trim(coalesce(education_raw, '')) <> ''
            and trim(coalesce(major_raw, '')) <> ''
            and trim(coalesce(announcement_url, '')) <> ''
        ) as is_parsed
    from p
)
select
    cast('{{ var("as_of_date") }}' as date) as stat_date,
    parsed.source,
    count(*) as fetched_count,
    count(*) filter (where parsed.is_parsed) as parsed_count,
    round(1 - (count(*) filter (where parsed.is_parsed))::double / count(*), 4) as parse_fail_rate,
    round(1 - (count(*) filter (where parsed.is_parsed))::double / count(*), 4) as missing_rate,
    round(1 - count(distinct parsed.dedupe_key)::double / count(*), 4) as duplicate_rate,
    coalesce(max(dl.dead_letter_open), 0) as dead_letter_open
from parsed
left join {{ ref('dead_letters_snapshot') }} dl on dl.source = parsed.source
group by parsed.source

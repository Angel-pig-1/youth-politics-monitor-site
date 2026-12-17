import math
from collections import Counter

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .countries import COUNTRY_DATA
from .models import BulkCandidate, BulkCandidateCountry, CountryStatistic, EventCandidate


COUNTRY_ZH = {item[0]: item[2] for item in COUNTRY_DATA}
SENSITIVE_ISSUES = {"校园与国际冲突", "反种族主义", "右翼青年"}


def rank_focus(records: list[dict], limit: int = 6) -> dict:
    observed_pool = [record for record in records if record["latest_count"] > 0]
    observed = sorted(observed_pool, key=lambda record: (-record["latest_count"], record["country_code"]))[:limit]
    observed_codes = {record["country_code"] for record in observed}
    for record in observed:
        issues = "、".join(record["issues"])
        record["category"] = "已发生风险分析"
        record["analysis"] = f"2024年关联行动{record['latest_count']}条，主要涉及{issues}。重点研判议题叠加、组织联动和跨国传导。"
    potential_pool = [
        record for record in records
        if record["country_code"] not in observed_codes
        and (record["youth_unemployment"] is not None or record["total_count"] > 0)
    ]
    for record in potential_pool:
        unemployment = record["youth_unemployment"] or 0
        history = min(math.log1p(record["total_count"]) / math.log(101), 1)
        sensitive = sum(record["issue_counts"].get(issue, 0) for issue in SENSITIVE_ISSUES)
        sensitivity = sensitive / record["total_count"] if record["total_count"] else 0
        record["risk_score"] = min(unemployment / 15, 2) + history + 2 * sensitivity
    potential = sorted(potential_pool, key=lambda record: (-record["risk_score"], record["country_code"]))[:limit]
    for record in potential:
        issues = "、".join(record["issues"]) or "青年政治行动"
        employment = f"青年失业率{record['youth_unemployment']:.1f}%（{record['youth_unemployment_year']}年），" if record["youth_unemployment"] is not None else ""
        record["category"] = "潜在风险评估"
        record["analysis"] = f"{employment}既往关联行动{record['total_count']}条。关注{issues}与社会压力叠加。"
    return {"observed": observed, "potential": potential, "total": len(observed) + len(potential)}


async def get_risk_focus(session: AsyncSession) -> dict:
    rows = (await session.execute(
        select(BulkCandidateCountry.country_code, EventCandidate.event_date, EventCandidate.issues)
        .select_from(EventCandidate)
        .join(BulkCandidate, BulkCandidate.id == EventCandidate.bulk_candidate_id)
        .join(BulkCandidateCountry, BulkCandidateCountry.candidate_id == BulkCandidate.id)
    )).all()
    grouped = {}
    for code, event_date, issues in rows:
        record = grouped.setdefault(code, {"total": 0, "latest": 0, "issues": Counter()})
        record["total"] += 1
        if event_date.year == 2024:
            record["latest"] += 1
        record["issues"].update(issues)
    statistics = (await session.execute(
        select(CountryStatistic.country_code, CountryStatistic.value, CountryStatistic.year)
        .where(CountryStatistic.indicator_code == "SL.UEM.1524.ZS", CountryStatistic.is_current.is_(True))
        .order_by(CountryStatistic.country_code, CountryStatistic.year.desc())
    )).all()
    unemployment = {}
    for code, value, year in statistics:
        unemployment.setdefault(code, (value, year))
    records = []
    for code, name in COUNTRY_ZH.items():
        values = grouped.get(code, {"total": 0, "latest": 0, "issues": Counter()})
        unemployment_value, unemployment_year = unemployment.get(code, (None, None))
        issue_counts = dict(values["issues"])
        records.append({
            "country_code": code,
            "country_name": name,
            "latest_count": values["latest"],
            "total_count": values["total"],
            "youth_unemployment": unemployment_value,
            "youth_unemployment_year": unemployment_year,
            "issue_counts": issue_counts,
            "issues": [issue for issue, _ in values["issues"].most_common(2)],
        })
    result = rank_focus(records)
    return {
        **result,
        "as_of": "2024-06-10",
        "method": "已发生风险依据2024年公开行动记录；潜在风险综合青年就业压力、既往行动和敏感议题。",
    }


if __name__ == "__main__":
    import asyncio
    from .database import SessionLocal

    async def main():
        async with SessionLocal() as session:
            print(await get_risk_focus(session))

    asyncio.run(main())

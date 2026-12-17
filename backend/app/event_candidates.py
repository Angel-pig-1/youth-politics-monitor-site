import asyncio

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .content_analysis import THEME_LABELS, action_label, issue_label
from .countries import COUNTRY_DATA
from .database import SessionLocal
from .models import BulkCandidate, EventCandidate


COUNTRY_ZH = {item[0]: item[2] for item in COUNTRY_DATA}


async def create_event_candidates(session: AsyncSession) -> int:
    candidates = (await session.scalars(
        select(BulkCandidate).options(selectinload(BulkCandidate.country_links))
    )).unique().all()
    existing = {
        event.bulk_candidate_id: event
        for event in (await session.scalars(select(EventCandidate))).all()
    }
    created = 0
    for candidate in candidates:
        country_codes = list(dict.fromkeys(link.country_code for link in candidate.country_links))
        country = country_codes[0] if country_codes else None
        original = candidate.url or candidate.gkg_record_id
        values = {
            "title_zh": candidate.title_zh or "青年政治行动公开资料",
            "summary_zh": candidate.summary_zh or "中文概要待补。",
            "event_date": candidate.seen_at.date(),
            "country_code": country,
            "country_name": COUNTRY_ZH.get(country, country),
            "location_note": f"GDELT元数据关联{'、'.join(COUNTRY_ZH.get(code, code) for code in country_codes) or '地点未标注'}。",
            "event_type": action_label(original),
            "issues": [THEME_LABELS[theme] for theme in candidate.research_themes] if candidate.research_themes else [issue_label(candidate.themes, original)],
            "youth_grade": "Y0",
            "youth_evidence": "网址与元数据含青年及行动信号。",
            "analysis_text": candidate.analysis_text,
            "relevance_level": candidate.relevance_level or "中",
            "original_text": original,
            "source_url": candidate.url or "https://gdeltproject.org/",
        }
        event = existing.get(candidate.id)
        if event is None:
            session.add(EventCandidate(
                slug=f"gkg-{candidate.gkg_record_id.lower()}",
                review_status="unreviewed",
                bulk_candidate_id=candidate.id,
                **values,
            ))
            created += 1
        else:
            for key, value in values.items():
                setattr(event, key, value)
    await session.commit()
    return created


async def main() -> None:
    async with SessionLocal() as session:
        created = await create_event_candidates(session)
        total = await session.scalar(select(func.count(EventCandidate.id)))
        print({"created": created, "total": total})


if __name__ == "__main__":
    asyncio.run(main())

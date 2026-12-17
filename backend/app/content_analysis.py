import asyncio
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .countries import COUNTRY_DATA
from .database import SessionLocal
from .models import BulkCandidate, MediaArticle


COUNTRY_ZH = {item[0]: item[2] for item in COUNTRY_DATA}
YOUTH_WORDS = ("youth", "student", "students", "teenager", "teenagers", "young people", "schoolchildren")
ACTION_WORDS = ("protest", "strike", "rally", "demonstration", "walkout", "walk out", "activism")


def issue_label(themes: list[str], original_text: str) -> str:
    text = f"{' '.join(themes)} {original_text}".lower()
    if "gaza" in text or "palestin" in text:
        return "校园与国际冲突"
    if "black lives matter" in text or "racism" in text or "police brutality" in text:
        return "反种族主义"
    if "far right" in text or "nationalist" in text or "conservative" in text:
        return "右翼青年"
    if any(word in text for word in ("cost of living", "housing", "rent", "wages", "unemployment", "labor")):
        return "劳工与生活成本"
    return "气候行动"


THEME_LABELS = {
    "climate": "气候行动",
    "cost_of_living": "劳工与生活成本",
    "campus_gaza": "校园与国际冲突",
    "antiracism": "反种族主义",
    "right_wing_youth": "右翼青年",
}


def action_label(text: str) -> str:
    value = text.lower()
    if "walkout" in value or "walk out" in value:
        return "罢课与集会"
    if "rally" in value:
        return "集会"
    if "strike" in value:
        return "罢工罢课"
    if "protest" in value or "demonstration" in value:
        return "抗议"
    return "政治行动"


def relevance_level(original_text: str) -> str:
    text = original_text.lower()
    youth = any(word in text for word in YOUTH_WORDS)
    action = any(word in text for word in ACTION_WORDS)
    if youth and action:
        return "高"
    if youth or action:
        return "中"
    return "低"


def chinese_title(countries: list[str], issue: str, original_text: str, source: str | None) -> str:
    action = action_label(original_text)
    if issue == "气候行动":
        topic = f"青年气候{action}"
    else:
        topic = f"青年{issue}{action}"
    if source:
        return f"{topic}｜{source}"
    return topic


def apply_analysis(record, countries: list[str], themes: list[str], original_text: str, source: str | None, seen_at, research_themes: list[str] | None = None) -> None:
    issue = THEME_LABELS[research_themes[0]] if research_themes else issue_label(themes, original_text)
    level = relevance_level(original_text)
    country_text = "、".join(COUNTRY_ZH.get(code, code) for code in countries) or "地点待核"
    source_text = source or "来源待核"
    date_text = seen_at.strftime("%Y年%m月%d日")
    record.title_zh = chinese_title(countries, issue, original_text, source)
    record.summary_zh = f"{source_text}于{date_text}发布，涉及{issue}与青年行动。资料关联：{country_text}。原文：{original_text}"
    record.analysis_text = f"系统识别为{level}相关，已提取青年行动、议题、时间与来源字段。"
    record.relevance_level = level
    record.analyzed_at = datetime.now(timezone.utc)


def analyze_media_article(article: MediaArticle, countries: list[str] | None = None, themes: list[str] | None = None) -> None:
    if countries is None:
        countries = list(dict.fromkeys(context.country_code for context in article.contexts))
    if themes is None:
        themes = list(dict.fromkeys(context.theme for context in article.contexts))
    apply_analysis(article, countries, themes, article.title, article.domain, article.seen_at)


def analyze_bulk_candidate(candidate: BulkCandidate, countries: list[str] | None = None) -> None:
    if countries is None:
        countries = list(dict.fromkeys(link.country_code for link in candidate.country_links))
    original_text = candidate.url or candidate.gkg_record_id
    apply_analysis(candidate, countries, candidate.themes, original_text, candidate.source_common_name, candidate.seen_at, candidate.research_themes)


async def analyze_all(force: bool = False) -> dict:
    counts = {"media": 0, "bulk": 0}
    async with SessionLocal() as session:
        await analyze_media_session(session, force)
        await analyze_bulk_session(session, force)
        counts["media"] = await count_analyzed(session, MediaArticle)
        counts["bulk"] = await count_analyzed(session, BulkCandidate)
    return counts


async def analyze_media_session(session: AsyncSession, force: bool = False) -> None:
    statement = select(MediaArticle).options(selectinload(MediaArticle.contexts))
    if not force:
        statement = statement.where(MediaArticle.analyzed_at.is_(None))
    articles = (await session.scalars(statement)).all()
    for article in articles:
        analyze_media_article(article)
    await session.commit()


async def analyze_bulk_session(session: AsyncSession, force: bool = False) -> None:
    statement = select(BulkCandidate).options(selectinload(BulkCandidate.country_links))
    if not force:
        statement = statement.where(BulkCandidate.analyzed_at.is_(None))
    candidates = (await session.scalars(statement)).all()
    for candidate in candidates:
        analyze_bulk_candidate(candidate)
    await session.commit()


async def count_analyzed(session: AsyncSession, model) -> int:
    from sqlalchemy import func
    return await session.scalar(select(func.count(model.id)).where(model.analyzed_at.is_not(None))) or 0


async def main() -> None:
    print(await analyze_all())


if __name__ == "__main__":
    asyncio.run(main())

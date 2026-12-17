import csv
import io
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .countries import EUROPEAN_COUNTRY_CODES
from .database import get_session
from .risk_focus import get_risk_focus
from .models import BulkCandidate, BulkCandidateCountry, BulkFile, CollectionRun, Country, CountryStatistic, Event, EventCandidate, EventIssue, EventOrganization, EventSource, MediaArticle, MediaArticleContext, Movement, Organization, PolicyResponse, Source, SurveyIndicator, Transmission
from .serializers import country_dict, country_statistic_dict, event_dict, iso_utc, organization_dict, policy_dict, source_dict, survey_dict, transmission_dict


router = APIRouter(prefix="/api/v1")


def event_load_options():
    return (
        selectinload(Event.movement),
        selectinload(Event.source),
        selectinload(Event.issue_links),
    )


def event_detail_options():
    return (
        *event_load_options(),
        selectinload(Event.organization_links).selectinload(EventOrganization.organization).selectinload(Organization.source),
        selectinload(Event.organization_links).selectinload(EventOrganization.source),
        selectinload(Event.evidence_links).selectinload(EventSource.source),
        selectinload(Event.policies).selectinload(PolicyResponse.source),
    )


def transmission_load_options():
    return (
        selectinload(Transmission.source_event).selectinload(Event.source),
        selectinload(Transmission.source_event).selectinload(Event.movement),
        selectinload(Transmission.source_event).selectinload(Event.issue_links),
        selectinload(Transmission.target_event).selectinload(Event.source),
        selectinload(Transmission.target_event).selectinload(Event.movement),
        selectinload(Transmission.target_event).selectinload(Event.issue_links),
        selectinload(Transmission.source),
    )


def contains_pattern(value: str) -> str:
    escaped = value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def apply_event_filters(statement, q, country, issue, youth_grade, year, start_date, end_date, scope=None):
    if q:
        pattern = contains_pattern(q)
        statement = statement.where(or_(
            Event.title_zh.ilike(pattern, escape="\\"),
            Event.title_original.ilike(pattern, escape="\\"),
            Event.summary.ilike(pattern, escape="\\"),
            Event.city.ilike(pattern, escape="\\"),
        ))
    if country:
        statement = statement.where(Event.country_code == country.upper())
    if issue:
        statement = statement.where(Event.id.in_(
            select(EventIssue.event_id).where(EventIssue.issue == issue)
        ))
    if youth_grade:
        statement = statement.where(Event.youth_grade == youth_grade.upper())
    if scope == "core":
        statement = statement.where(Event.youth_grade.in_(["Y1", "Y2", "Y3"]))
    if year:
        statement = statement.where(Event.event_date >= date(year, 1, 1), Event.event_date <= date(year, 12, 31))
    if start_date:
        statement = statement.where(Event.event_date >= start_date)
    if end_date:
        statement = statement.where(Event.event_date <= end_date)
    return statement


def collection_run_dict(run: CollectionRun) -> dict:
    return {
        "id": run.id,
        "source": run.source,
        "country_code": run.country_code,
        "theme": run.theme,
        "window_start": iso_utc(run.window_start),
        "window_end": iso_utc(run.window_end),
        "query_text": run.query_text,
        "status": run.status,
        "requested_at": iso_utc(run.requested_at) if run.requested_at else None,
        "finished_at": iso_utc(run.finished_at) if run.finished_at else None,
        "http_status": run.http_status,
        "records_returned": run.records_returned,
        "new_articles": run.new_articles,
        "filtered_out": run.filtered_out,
        "raw_path": run.raw_path,
        "sha256": run.sha256,
        "error": run.error,
        "duration_ms": run.duration_ms,
    }


def bulk_file_dict(file: BulkFile) -> dict:
    return {
        "id": file.id,
        "batch_time": iso_utc(file.batch_time),
        "url": file.url,
        "local_path": file.local_path,
        "sha256": file.sha256,
        "http_status": file.http_status,
        "status": file.status,
        "size_bytes": file.size_bytes,
        "total_rows": file.total_rows,
        "matched_rows": file.matched_rows,
        "started_at": iso_utc(file.started_at) if file.started_at else None,
        "finished_at": iso_utc(file.finished_at) if file.finished_at else None,
        "error": file.error,
    }


@router.get("/health")
async def health(session: AsyncSession = Depends(get_session)):
    await session.execute(select(1))
    return {"status": "ok", "database": "connected", "api_version": "0.1.0"}


@router.get("/meta")
async def meta(session: AsyncSession = Depends(get_session)):
    countries = (await session.execute(select(Country.code, Country.name_zh).order_by(Country.name_zh))).all()
    event_types = (await session.scalars(select(Event.event_type).distinct().order_by(Event.event_type))).all()
    issues = (await session.scalars(select(EventIssue.issue).distinct().order_by(EventIssue.issue))).all()
    return {
        "countries": [{"code": code, "name": name} for code, name in countries],
        "event_types": event_types,
        "issues": issues,
        "youth_grades": [
            {"code": "Y0", "name": "青年属性未确认", "description": "地方事件成立，但缺少当地青年参与或领导证据；不计入核心青年运动统计。"},            {"code": "Y1", "name": "青年主导", "description": "直接材料确认青年组织发起或青年行动者掌握领导权；一般自我认同不构成充分条件。"},
            {"code": "Y2", "name": "青年为主要参与者", "description": "可靠抽样或人数材料证明青年超过参与者半数，并记录年龄定义与测量方法。"},
            {"code": "Y3", "name": "青年参与比例不明", "description": "存在青年参与证据，青年比例和领导权分别保留未知状态。"},
            {"code": "Y4", "name": "青年议题相关", "description": "只进入议题库，不计入青年运动核心总量。"},
        ],
        "evidence_grades": [
            {"code": "E1", "name": "时序线索", "description": "时间先后与议题相似，列为待检验线索。"},
            {"code": "E2", "name": "间接支持", "description": "话语或策略相似，并有时序与接触机会支持。"},
            {"code": "E3", "name": "直接行为证据", "description": "存在引用、联合行动、人员参与或组织合作证据。"},
            {"code": "E4", "name": "多方材料确认", "description": "内部文件、访谈或多方材料明确确认传导过程。"},
        ],
    }


@router.get("/countries")
async def list_countries(
    q: str | None = Query(default=None, max_length=100),
    subregion: str | None = Query(default=None, max_length=50),
    in_eu: bool | None = None,
    scope: str = Query(default="europe", pattern="^(europe|all)$"),
    session: AsyncSession = Depends(get_session),
):
    event_counts = select(func.count(Event.id)).where(Event.country_code == Country.code).scalar_subquery()
    organization_counts = select(func.count(Organization.id)).where(Organization.country_code == Country.code).scalar_subquery()
    statement = select(Country, event_counts.label("event_count"), organization_counts.label("organization_count"))
    if scope == "europe":
        statement = statement.where(Country.code.in_(EUROPEAN_COUNTRY_CODES))
    if q:
        if len(q.strip()) == 2 and q.strip().isalpha():
            statement = statement.where(Country.code == q.strip().upper())
        else:
            pattern = contains_pattern(q)
            statement = statement.where(or_(Country.name_zh.like(pattern, escape="\\"), Country.name_en.ilike(pattern, escape="\\"), Country.code.ilike(pattern, escape="\\")))
    if subregion:
        statement = statement.where(Country.subregion == subregion)
    if in_eu is not None:
        statement = statement.where(Country.in_eu == in_eu)
    rows = (await session.execute(statement.order_by(Country.in_eu.desc(), Country.name_en))).all()
    statistics = (await session.scalars(
        select(CountryStatistic).where(CountryStatistic.is_current.is_(True), CountryStatistic.indicator_code.in_(["SP.POP.TOTL", "SP.POP.1524.TO.UN", "SL.UEM.1524.ZS", "SL.UEM.NEET.ZS"])).order_by(CountryStatistic.year.desc())
    )).all()
    latest = {}
    for statistic in statistics:
        latest.setdefault((statistic.country_code, statistic.indicator_code), statistic)
    population_by_year = {}
    for statistic in statistics:
        if statistic.indicator_code in {"SP.POP.TOTL", "SP.POP.1524.TO.UN"}:
            population_by_year.setdefault(statistic.country_code, {}).setdefault(statistic.year, {})[statistic.indicator_code] = statistic.value
    shared_years = {
        code: max(
            year for year, values in years.items()
            if "SP.POP.TOTL" in values and "SP.POP.1524.TO.UN" in values
        )
        for code, years in population_by_year.items()
        if any("SP.POP.TOTL" in values and "SP.POP.1524.TO.UN" in values for values in years.values())
    }
    year_rows = (await session.execute(
        select(CountryStatistic.country_code, func.count(func.distinct(CountryStatistic.year)))
        .where(CountryStatistic.is_current.is_(True)).group_by(CountryStatistic.country_code)
    )).all()
    year_counts = dict(year_rows)
    items = []
    for country, event_count, organization_count in rows:
        youth_population = latest.get((country.code, "SP.POP.1524.TO.UN"))
        youth_unemployment = latest.get((country.code, "SL.UEM.1524.ZS"))
        neet = latest.get((country.code, "SL.UEM.NEET.ZS"))
        statistic_years = year_counts.get(country.code, 0)
        share_year = shared_years.get(country.code)
        share_values = population_by_year.get(country.code, {}).get(share_year, {}) if share_year else {}
        youth_share = None
        if share_values.get("SP.POP.TOTL"):
            youth_share = share_values["SP.POP.1524.TO.UN"] / share_values["SP.POP.TOTL"] * 100
        items.append({
            **country_dict(country),
            "event_count": event_count,
            "organization_count": organization_count,
            "statistic_years": statistic_years,
            "youth_population": youth_population.value if youth_population else None,
            "youth_population_year": youth_population.year if youth_population else None,
            "youth_share": youth_share,
            "youth_share_year": share_year,
            "youth_unemployment": youth_unemployment.value if youth_unemployment else None,
            "youth_unemployment_year": youth_unemployment.year if youth_unemployment else None,
            "neet": neet.value if neet else None,
            "coverage_level": "profile_with_events" if event_count else "registry_and_context",
        })
    subregion_statement = select(Country.subregion).distinct().order_by(Country.subregion)
    if scope == "europe":
        subregion_statement = subregion_statement.where(Country.code.in_(EUROPEAN_COUNTRY_CODES))
    subregions = (await session.scalars(subregion_statement)).all()
    return {"items": items, "total": len(items), "subregions": subregions}


@router.get("/countries/{code}")
async def get_country(code: str, session: AsyncSession = Depends(get_session)):
    country = await session.get(Country, code.upper())
    if not country:
        raise HTTPException(status_code=404, detail="国家档案不存在")
    statistics = (await session.scalars(
        select(CountryStatistic).where(CountryStatistic.country_code == country.code, CountryStatistic.is_current.is_(True))
        .options(selectinload(CountryStatistic.source)).order_by(CountryStatistic.indicator_code, CountryStatistic.year)
    )).all()
    events = (await session.scalars(
        select(Event).where(Event.country_code == country.code).options(*event_load_options()).order_by(Event.event_date.desc(), Event.id)
    )).all()
    organizations = (await session.scalars(
        select(Organization).where(Organization.country_code == country.code).options(selectinload(Organization.source)).order_by(Organization.name)
    )).all()
    return {
        **country_dict(country),
        "statistics": [country_statistic_dict(statistic) for statistic in statistics],
        "events": [event_dict(event) for event in events],
        "organizations": [organization_dict(organization) for organization in organizations],
        "coverage": {
            "event_count": len(events),
            "organization_count": len(organizations),
            "statistic_count": len(statistics),
            "statistic_years": sorted({statistic.year for statistic in statistics}),
            "indicator_count": len({statistic.indicator_code for statistic in statistics}),
        },
    }


@router.get("/stats")
async def stats(session: AsyncSession = Depends(get_session)):
    core_grades = ["Y1", "Y2", "Y3"]
    event_count = await session.scalar(select(func.count(Event.id))) or 0
    core_event_count = await session.scalar(select(func.count(Event.id)).where(Event.youth_grade.in_(core_grades))) or 0
    issue_only_count = await session.scalar(select(func.count(Event.id)).where(Event.youth_grade == "Y4")) or 0
    event_candidate_count = await session.scalar(select(func.count(EventCandidate.id))) or 0
    unreviewed_event_candidate_count = await session.scalar(select(func.count(EventCandidate.id)).where(EventCandidate.review_status == "unreviewed")) or 0
    archive_by_year = (await session.execute(
        select(func.extract("year", EventCandidate.event_date), func.count(EventCandidate.id))
        .group_by(func.extract("year", EventCandidate.event_date)).order_by(func.extract("year", EventCandidate.event_date))
    )).all()
    archive_by_country = (await session.execute(
        select(EventCandidate.country_code, EventCandidate.country_name, func.count(EventCandidate.id))
        .group_by(EventCandidate.country_code, EventCandidate.country_name).order_by(func.count(EventCandidate.id).desc())
    )).all()
    archive_issue_counts = {}
    issue_rows = (await session.scalars(select(EventCandidate.issues))).all()
    for issue_list in issue_rows:
        for issue in issue_list:
            archive_issue_counts[issue] = archive_issue_counts.get(issue, 0) + 1
    organization_count = await session.scalar(select(func.count(Organization.id))) or 0
    movement_count = await session.scalar(select(func.count(Movement.id))) or 0
    transmission_count = await session.scalar(select(func.count(Transmission.id)).where(Transmission.relation_category == "transmission")) or 0
    coordination_count = await session.scalar(select(func.count(Transmission.id)).where(Transmission.relation_category == "coordination")) or 0
    supported_transmission_count = await session.scalar(select(func.count(Transmission.id)).where(Transmission.relation_category == "transmission", Transmission.review_status == "supported")) or 0
    country_count = await session.scalar(select(func.count(func.distinct(Event.country_code))).where(Event.youth_grade.in_(core_grades))) or 0
    country_profile_count = await session.scalar(select(func.count(Country.code)).where(Country.code.in_(EUROPEAN_COUNTRY_CODES))) or 0
    by_country = (await session.execute(
        select(Event.country_code, Event.country_name, func.count(Event.id).label("count"))
        .where(Event.youth_grade.in_(core_grades))
        .group_by(Event.country_code, Event.country_name).order_by(func.count(Event.id).desc())
    )).all()
    by_youth = (await session.execute(
        select(Event.youth_grade, func.count(Event.id).label("count"))
        .group_by(Event.youth_grade).order_by(Event.youth_grade)
    )).all()
    by_year = (await session.execute(
        select(func.extract("year", Event.event_date), func.count(Event.id))
        .where(Event.youth_grade.in_(core_grades))
        .group_by(func.extract("year", Event.event_date)).order_by(func.extract("year", Event.event_date))
    )).all()
    by_issue = (await session.execute(
        select(EventIssue.issue, func.count(EventIssue.id))
        .join(Event, Event.id == EventIssue.event_id).where(Event.youth_grade.in_(core_grades))
        .group_by(EventIssue.issue).order_by(func.count(EventIssue.id).desc(), EventIssue.issue)
    )).all()
    recent_events = (await session.scalars(
        select(Event).options(*event_load_options()).order_by(Event.event_date.desc(), Event.id).limit(5)
    )).all()
    return {
        "event_count": event_count,
        "core_event_count": core_event_count,
        "issue_only_count": issue_only_count,
        "event_candidate_count": event_candidate_count,
        "event_archive_count": event_candidate_count,
        "unreviewed_event_candidate_count": unreviewed_event_candidate_count,
        "archive_by_country": [{"country_code": code, "country_name": name, "count": count} for code, name, count in archive_by_country],
        "archive_by_year": [{"year": int(year), "count": count} for year, count in archive_by_year],
        "archive_by_issue": [{"issue": issue, "count": count} for issue, count in sorted(archive_issue_counts.items(), key=lambda item: (-item[1], item[0]))],
        "organization_count": organization_count,
        "movement_count": movement_count,
        "transmission_count": transmission_count,
        "coordination_count": coordination_count,
        "supported_transmission_count": supported_transmission_count,
        "country_count": country_count,
        "country_profile_count": country_profile_count,
        "coverage_notice": "核心图表只统计Y1—Y3事件，Y4议题事件另计。",
        "by_country": [{"country_code": code, "country_name": name, "count": count} for code, name, count in by_country],
        "by_year": [{"year": int(year), "count": count} for year, count in by_year],
        "by_issue": [{"issue": issue, "count": count} for issue, count in by_issue],
        "by_youth": [{"youth_grade": grade, "count": count} for grade, count in by_youth],
        "recent_events": [event_dict(event) for event in recent_events],
    }


@router.get("/risk-focus")
async def risk_focus(session: AsyncSession = Depends(get_session)):
    return await get_risk_focus(session)


@router.get("/map-events")
async def map_events(session: AsyncSession = Depends(get_session)):
    events = (await session.scalars(select(Event).order_by(Event.event_date, Event.id))).all()
    return {"items": [{
        "id": event.id,
        "slug": event.slug,
        "title_zh": event.title_zh,
        "event_date": event.event_date.isoformat(),
        "country_code": event.country_code,
        "city": event.city,
        "latitude": event.latitude,
        "longitude": event.longitude,
        "geo_precision": event.geo_precision,
        "youth_grade": event.youth_grade,
        "review_status": event.review_status,
    } for event in events], "total": len(events)}


@router.get("/events")
async def list_events(
    q: str | None = Query(default=None, max_length=100),
    country: str | None = Query(default=None, pattern="^[A-Za-z]{2}$"),
    issue: str | None = Query(default=None, max_length=100),
    youth_grade: str | None = Query(default=None, pattern="^[Yy][0-4]$"),
    year: int | None = Query(default=None, ge=1900, le=2100),
    start_date: date | None = None,
    end_date: date | None = None,
    scope: str | None = Query(default=None, pattern="^(core|all)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="开始日期不能晚于结束日期")
    filters = (q, country, issue, youth_grade, year, start_date, end_date, scope)
    statement = select(Event).options(*event_load_options())
    statement = apply_event_filters(statement, *filters)
    count_statement = apply_event_filters(select(func.count(Event.id)), *filters)
    total = await session.scalar(count_statement) or 0
    events = (await session.scalars(
        statement.order_by(Event.event_date.desc(), Event.id).offset((page - 1) * page_size).limit(page_size)
    )).unique().all()
    return {
        "items": [event_dict(event) for event in events],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    }


@router.get("/events/{slug}")
async def get_event(slug: str, session: AsyncSession = Depends(get_session)):
    event = await session.scalar(select(Event).where(Event.slug == slug).options(*event_detail_options()))
    if not event:
        raise HTTPException(status_code=404, detail="事件不存在")
    return event_dict(event, detailed=True)


@router.get("/event-candidates")
async def list_event_candidates(
    q: str | None = Query(default=None, max_length=100),
    country: str | None = Query(default=None, pattern="^[A-Za-z]{2}$"),
    issue: str | None = Query(default=None, max_length=100),
    year: int | None = Query(default=None, ge=1900, le=2100),
    day: date | None = Query(default=None, alias="date"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
):
    statement = select(EventCandidate)
    count_statement = select(func.count(EventCandidate.id))
    if q:
        pattern = contains_pattern(q)
        condition = or_(
            EventCandidate.title_zh.ilike(pattern, escape="\\"),
            EventCandidate.summary_zh.ilike(pattern, escape="\\"),
            EventCandidate.original_text.ilike(pattern, escape="\\"),
        )
        statement = statement.where(condition)
        count_statement = count_statement.where(condition)
    if country:
        condition = EventCandidate.bulk_candidate_id.in_(select(BulkCandidateCountry.candidate_id).where(BulkCandidateCountry.country_code == country.upper()))
        statement = statement.where(condition)
        count_statement = count_statement.where(condition)
    if issue:
        condition = EventCandidate.issues.contains(issue)
        statement = statement.where(condition)
        count_statement = count_statement.where(condition)
    if year:
        condition = EventCandidate.event_date >= date(year, 1, 1)
        statement = statement.where(condition, EventCandidate.event_date <= date(year, 12, 31))
        count_statement = count_statement.where(condition, EventCandidate.event_date <= date(year, 12, 31))
    if day:
        statement = statement.where(EventCandidate.event_date == day)
        count_statement = count_statement.where(EventCandidate.event_date == day)
    total = await session.scalar(count_statement) or 0
    rows = (await session.scalars(
        statement.order_by(EventCandidate.event_date.desc(), EventCandidate.id)
        .offset((page - 1) * page_size).limit(page_size)
    )).all()
    return {
        "items": [{
            "id": candidate.id,
            "slug": candidate.slug,
            "title_zh": candidate.title_zh,
            "summary_zh": candidate.summary_zh,
            "analysis_text": candidate.analysis_text or f"相关性{candidate.relevance_level}。{candidate.location_note}{candidate.youth_evidence}",
            "event_date": candidate.event_date.isoformat(),
            "country_code": candidate.country_code,
            "country_name": candidate.country_name,
            "location_note": candidate.location_note,
            "event_type": candidate.event_type,
            "issues": candidate.issues,
            "youth_evidence": candidate.youth_evidence,
            "relevance_level": candidate.relevance_level,
            "review_status": candidate.review_status,
            "source_url": candidate.source_url,
        } for candidate in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    }


@router.get("/organizations")
async def list_organizations(
    q: str | None = Query(default=None, max_length=100),
    country: str | None = Query(default=None, pattern="^[A-Za-z]{2}$"),
    session: AsyncSession = Depends(get_session),
):
    statement = select(Organization, func.count(EventOrganization.id).label("event_count")).outerjoin(EventOrganization).group_by(Organization.id)
    if q:
        pattern = contains_pattern(q)
        statement = statement.where(or_(Organization.name.ilike(pattern, escape="\\"), Organization.name_zh.ilike(pattern, escape="\\")))
    if country:
        statement = statement.where(Organization.country_code == country.upper())
    rows = (await session.execute(statement.options(selectinload(Organization.source)).order_by(Organization.name))).all()
    return {"items": [{**organization_dict(organization), "event_count": count} for organization, count in rows], "total": len(rows)}


@router.get("/organizations/{slug}")
async def get_organization(slug: str, session: AsyncSession = Depends(get_session)):
    organization = await session.scalar(select(Organization).where(Organization.slug == slug).options(selectinload(Organization.source)))
    if not organization:
        raise HTTPException(status_code=404, detail="组织不存在")
    links = (await session.scalars(
        select(EventOrganization).where(EventOrganization.organization_id == organization.id)
        .options(selectinload(EventOrganization.event).selectinload(Event.source), selectinload(EventOrganization.event).selectinload(Event.movement), selectinload(EventOrganization.event).selectinload(Event.issue_links))
    )).all()
    return {**organization_dict(organization), "events": [{"role": link.role, **event_dict(link.event)} for link in links]}


@router.get("/movements")
async def list_movements(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(
        select(Movement, func.count(Event.id).label("event_count"))
        .options(selectinload(Movement.source))
        .outerjoin(Event).group_by(Movement.id).order_by(Movement.start_date.desc().nullslast())
    )).all()
    return {"items": [{
        "id": movement.id,
        "slug": movement.slug,
        "name_zh": movement.name_zh,
        "name_original": movement.name_original,
        "summary": movement.summary,
        "start_date": movement.start_date.isoformat() if movement.start_date else None,
        "end_date": movement.end_date.isoformat() if movement.end_date else None,
        "status": movement.status,
        "status_as_of": movement.status_as_of.isoformat() if movement.status_as_of else None,
        "source": source_dict(movement.source) if movement.source else None,
        "event_count": count,
    } for movement, count in rows], "total": len(rows)}


@router.get("/transmissions")
async def list_transmissions(
    evidence_grade: str | None = Query(default=None, pattern="^[Ee][1-4]$"),
    channel: str | None = Query(default=None, max_length=60),
    relation_category: str | None = Query(default=None, pattern="^(transmission|coordination)$"),
    session: AsyncSession = Depends(get_session),
):
    statement = select(Transmission).options(*transmission_load_options())
    if evidence_grade:
        statement = statement.where(Transmission.evidence_grade == evidence_grade.upper())
    if channel:
        statement = statement.where(Transmission.channel == channel)
    if relation_category:
        statement = statement.where(Transmission.relation_category == relation_category)
    rows = (await session.scalars(statement.order_by(Transmission.target_date.desc()))).unique().all()
    return {"items": [transmission_dict(item) for item in rows], "total": len(rows)}


@router.get("/policies")
async def list_policies(session: AsyncSession = Depends(get_session)):
    rows = (await session.scalars(select(PolicyResponse).options(selectinload(PolicyResponse.source)).order_by(PolicyResponse.response_date.desc()))).all()
    return {"items": [policy_dict(item) for item in rows], "total": len(rows)}


@router.get("/surveys")
async def list_surveys(session: AsyncSession = Depends(get_session)):
    rows = (await session.scalars(select(SurveyIndicator).options(selectinload(SurveyIndicator.source)).order_by(SurveyIndicator.wave.desc()))).all()
    return {"items": [survey_dict(item) for item in rows], "total": len(rows)}


@router.get("/sources")
async def list_sources(session: AsyncSession = Depends(get_session)):
    rows = (await session.scalars(select(Source).order_by(Source.published_at.desc().nullslast()))).all()
    return {"items": [source_dict(item) for item in rows], "total": len(rows)}


@router.get("/collection/status")
async def collection_status(session: AsyncSession = Depends(get_session)):
    article_count = await session.scalar(select(func.count(MediaArticle.id))) or 0
    terminal_statuses = ["complete", "truncated"]
    context_count = await session.scalar(select(func.count(MediaArticleContext.id))) or 0
    reviewed_count = await session.scalar(select(func.count(MediaArticleContext.id)).where(MediaArticleContext.review_status == "reviewed")) or 0
    country_count = await session.scalar(select(func.count(func.distinct(MediaArticleContext.country_code))).join(CollectionRun, CollectionRun.id == MediaArticleContext.run_id).where(CollectionRun.status.in_(terminal_statuses))) or 0
    status_rows = (await session.execute(select(CollectionRun.status, func.count(CollectionRun.id)).group_by(CollectionRun.status))).all()
    latest = (await session.scalars(select(CollectionRun).order_by(CollectionRun.requested_at.desc().nullslast()).limit(12))).all()
    country_rows = (await session.execute(
        select(Country.code, Country.name_zh, func.count(func.distinct(MediaArticleContext.article_id)))
        .outerjoin(MediaArticleContext, MediaArticleContext.country_code == Country.code)
        .outerjoin(CollectionRun, CollectionRun.id == MediaArticleContext.run_id)
        .where(Country.code.in_(EUROPEAN_COUNTRY_CODES)).group_by(Country.code, Country.name_zh)
        .order_by(func.count(func.distinct(MediaArticleContext.article_id)).desc(), Country.code)
    )).all()
    bulk_candidate_count = await session.scalar(select(func.count(BulkCandidate.id))) or 0
    coverage_task_count = await session.scalar(select(func.count(CollectionRun.id)).where(CollectionRun.source.in_(["gdelt_gkg_2", "gdelt_gkg_1"]))) or 0
    completed_coverage_count = await session.scalar(select(func.count(CollectionRun.id)).where(CollectionRun.source.in_(["gdelt_gkg_2", "gdelt_gkg_1"]), CollectionRun.status.in_(["complete", "no_result", "source_unavailable"]))) or 0
    coverage_rows = (await session.execute(
        select(CollectionRun.theme, CollectionRun.status, CollectionRun.records_returned)
        .where(CollectionRun.source.in_(["gdelt_gkg_2", "gdelt_gkg_1"]))
    )).all()
    theme_coverage = []
    for theme in sorted({row[0] for row in coverage_rows}):
        rows = [row for row in coverage_rows if row[0] == theme]
        theme_coverage.append({
            "theme": theme,
            "tasks": len(rows),
            "candidate_links": sum(row[2] for row in rows),
            "no_result": sum(row[1] == "no_result" for row in rows),
            "source_unavailable": sum(row[1] == "source_unavailable" for row in rows),
        })
    bulk_file_count = await session.scalar(select(func.count(BulkFile.id))) or 0
    bulk_complete_files = await session.scalar(select(func.count(BulkFile.id)).where(BulkFile.status == "complete")) or 0
    bulk_total_rows = await session.scalar(select(func.sum(BulkFile.total_rows))) or 0
    latest_bulk_files = (await session.scalars(select(BulkFile).order_by(BulkFile.batch_time.desc()).limit(12))).all()
    bulk_country_rows = (await session.execute(
        select(BulkCandidateCountry.country_code, func.count(BulkCandidateCountry.id))
        .group_by(BulkCandidateCountry.country_code)
    )).all()
    bulk_country_counts = {code: count for code, count in bulk_country_rows if code in EUROPEAN_COUNTRY_CODES}
    media_country_codes = (await session.scalars(select(MediaArticleContext.country_code).join(CollectionRun, CollectionRun.id == MediaArticleContext.run_id).where(CollectionRun.status.in_(terminal_statuses), MediaArticleContext.country_code.in_(EUROPEAN_COUNTRY_CODES)))).all()
    country_count = len(set(media_country_codes) | set(bulk_country_counts))
    reviewed_count += await session.scalar(select(func.count(BulkCandidate.id)).where(BulkCandidate.review_status == "reviewed")) or 0
    candidate_count = context_count + bulk_candidate_count
    return {
        "article_count": article_count,
        "context_count": context_count,
        "candidate_count": candidate_count,
        "reviewed_count": reviewed_count,
        "unreviewed_count": candidate_count - reviewed_count,
        "country_count": country_count,
        "country_target": len(EUROPEAN_COUNTRY_CODES),
        "bulk_candidate_count": bulk_candidate_count,
        "coverage_task_count": coverage_task_count,
        "completed_coverage_count": completed_coverage_count,
        "by_theme": theme_coverage,
        "bulk_file_count": bulk_file_count,
        "bulk_complete_files": bulk_complete_files,
        "bulk_total_rows": bulk_total_rows,
        "latest_bulk_files": [bulk_file_dict(file) for file in latest_bulk_files],
        "by_status": [{"status": status, "count": count} for status, count in status_rows],
        "by_country": [{
            "country_code": code,
            "country_name": name,
            "count": count + bulk_country_counts.get(code, 0),
            "media_count": count,
            "bulk_count": bulk_country_counts.get(code, 0),
        } for code, name, count in sorted(country_rows, key=lambda row: -(row[2] + bulk_country_counts.get(row[0], 0)))],
        "latest_runs": [collection_run_dict(run) for run in latest],
        "notice": "文章是GDELT检索候选语料。检索目标国与媒体来源国分列，青年身份、事件地点和现实行动需复核。",
    }


@router.get("/collection/runs")
async def collection_runs(
    country: str | None = Query(default=None, pattern="^[A-Za-z]{2}$"),
    theme: str | None = Query(default=None, max_length=60),
    status: str | None = Query(default=None, max_length=30),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
):
    statement = select(CollectionRun)
    if country:
        statement = statement.where(CollectionRun.country_code == country.upper())
    if theme:
        statement = statement.where(CollectionRun.theme == theme)
    if status:
        statement = statement.where(CollectionRun.status == status)
    total = await session.scalar(select(func.count()).select_from(statement.subquery())) or 0
    rows = (await session.scalars(statement.order_by(CollectionRun.requested_at.desc().nullslast()).offset((page - 1) * page_size).limit(page_size))).all()
    return {"items": [collection_run_dict(run) for run in rows], "total": total, "page": page, "page_size": page_size}


@router.get("/media/articles")
async def media_articles(
    q: str | None = Query(default=None, max_length=100),
    country: str | None = Query(default=None, pattern="^[A-Za-z]{2}$"),
    theme: str | None = Query(default=None, max_length=60),
    review_status: str | None = Query(default=None, max_length=30),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
):
    statement = select(MediaArticle)
    count_statement = select(func.count(MediaArticle.id))
    if q:
        pattern = contains_pattern(q)
        condition = or_(MediaArticle.title.ilike(pattern, escape="\\"), MediaArticle.domain.ilike(pattern, escape="\\"))
        statement = statement.where(condition)
        count_statement = count_statement.where(condition)
    if country:
        statement = statement.where(MediaArticle.contexts.any(MediaArticleContext.country_code == country.upper()))
        count_statement = count_statement.where(MediaArticle.contexts.any(MediaArticleContext.country_code == country.upper()))
    if theme:
        statement = statement.where(MediaArticle.contexts.any(MediaArticleContext.theme == theme))
        count_statement = count_statement.where(MediaArticle.contexts.any(MediaArticleContext.theme == theme))
    if review_status:
        statement = statement.where(MediaArticle.contexts.any(MediaArticleContext.review_status == review_status))
        count_statement = count_statement.where(MediaArticle.contexts.any(MediaArticleContext.review_status == review_status))
    total = await session.scalar(count_statement) or 0
    articles = (await session.scalars(
        statement.options(selectinload(MediaArticle.contexts)).order_by(MediaArticle.seen_at.desc(), MediaArticle.id)
        .offset((page - 1) * page_size).limit(page_size)
    )).all()
    return {
        "items": [{
            "id": article.id,
            "url": article.url,
            "title": article.title,
            "title_zh": article.title_zh,
            "summary_zh": article.summary_zh,
            "analysis_text": article.analysis_text,
            "relevance_level": article.relevance_level,
            "seen_at": iso_utc(article.seen_at),
            "domain": article.domain,
            "language": article.language,
            "source_country": article.source_country,
            "social_image": article.social_image,
            "contexts": [{
                "country_code": context.country_code,
                "theme": context.theme,
                "window_start": iso_utc(context.window_start),
                "window_end": iso_utc(context.window_end),
                "review_status": context.review_status,
            } for context in article.contexts],
        } for article in articles],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    }


@router.get("/bulk/candidates")
async def bulk_candidates(
    q: str | None = Query(default=None, max_length=100),
    country: str | None = Query(default=None, pattern="^[A-Za-z]{2}$"),
    theme: str | None = Query(default=None, max_length=60),
    year: int | None = Query(default=None, ge=1900, le=2100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
):
    statement = select(BulkCandidate)
    count_statement = select(func.count(BulkCandidate.id))
    if q:
        pattern = contains_pattern(q)
        condition = or_(BulkCandidate.title_zh.ilike(pattern, escape="\\"), BulkCandidate.summary_zh.ilike(pattern, escape="\\"), BulkCandidate.source_common_name.ilike(pattern, escape="\\"), BulkCandidate.url.ilike(pattern, escape="\\"), BulkCandidate.gkg_record_id.ilike(pattern, escape="\\"))
        statement = statement.where(condition)
        count_statement = count_statement.where(condition)
    if country:
        condition = BulkCandidate.country_links.any(BulkCandidateCountry.country_code == country.upper())
        statement = statement.where(condition)
        count_statement = count_statement.where(condition)
    if theme:
        condition = BulkCandidate.research_themes.contains(theme)
        statement = statement.where(condition)
        count_statement = count_statement.where(condition)
    if year:
        condition = BulkCandidate.seen_at >= datetime(year, 1, 1, tzinfo=timezone.utc)
        statement = statement.where(condition, BulkCandidate.seen_at <= datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc))
        count_statement = count_statement.where(condition, BulkCandidate.seen_at <= datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc))
    total = await session.scalar(count_statement) or 0
    candidates = (await session.scalars(
        statement.options(selectinload(BulkCandidate.country_links)).order_by(BulkCandidate.seen_at.desc(), BulkCandidate.id)
        .offset((page - 1) * page_size).limit(page_size)
    )).all()
    return {
        "items": [{
            "id": candidate.id,
            "gkg_record_id": candidate.gkg_record_id,
            "seen_at": iso_utc(candidate.seen_at),
            "source_common_name": candidate.source_common_name,
            "title_zh": candidate.title_zh,
            "summary_zh": candidate.summary_zh,
            "analysis_text": candidate.analysis_text,
            "relevance_level": candidate.relevance_level,
            "url": candidate.url,
            "themes": candidate.themes,
            "locations": candidate.locations,
            "persons": candidate.persons,
            "organizations": candidate.organizations,
            "tone": candidate.tone,
            "translation_info": candidate.translation_info,
            "research_themes": candidate.research_themes,
            "review_status": candidate.review_status,
            "country_codes": [link.country_code for link in candidate.country_links],
        } for candidate in candidates],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    }


def csv_text(value) -> str | None:
    if value is None or not isinstance(value, str):
        return value
    if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


@router.get("/export/event-archive.csv")
async def export_event_archive(
    q: str | None = Query(default=None, max_length=100),
    country: str | None = Query(default=None, pattern="^[A-Za-z]{2}$"),
    issue: str | None = Query(default=None, max_length=100),
    year: int | None = Query(default=None, ge=1900, le=2100),
    day: date | None = Query(default=None, alias="date"),
    session: AsyncSession = Depends(get_session),
):
    statement = select(EventCandidate)
    if q:
        pattern = contains_pattern(q)
        statement = statement.where(or_(
            EventCandidate.title_zh.ilike(pattern, escape="\\"),
            EventCandidate.summary_zh.ilike(pattern, escape="\\"),
            EventCandidate.original_text.ilike(pattern, escape="\\"),
        ))
    if country:
        statement = statement.where(EventCandidate.bulk_candidate_id.in_(select(BulkCandidateCountry.candidate_id).where(BulkCandidateCountry.country_code == country.upper())))
    if issue:
        statement = statement.where(EventCandidate.issues.contains(issue))
    if year:
        statement = statement.where(EventCandidate.event_date >= date(year, 1, 1), EventCandidate.event_date <= date(year, 12, 31))
    if day:
        statement = statement.where(EventCandidate.event_date == day)
    rows = (await session.scalars(statement.order_by(EventCandidate.event_date, EventCandidate.id))).all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["event_date", "country_code", "country_name", "title_zh", "summary_zh", "issues", "event_type", "relevance_level", "source_url", "review_status"])
    for event in rows:
        writer.writerow([
            event.event_date, csv_text(event.country_code), csv_text(event.country_name),
            csv_text(event.title_zh), csv_text(event.summary_zh), csv_text("|".join(event.issues)),
            csv_text(event.event_type), csv_text(event.relevance_level), csv_text(event.source_url), event.review_status,
        ])
    content = "\ufeff" + output.getvalue()
    return StreamingResponse(iter([content]), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": "attachment; filename=event-archive.csv",
        "X-Export-Count": str(len(rows)),
        "X-Export-Total": str(len(rows)),
    })


@router.get("/export/events.csv")
async def export_events(
    q: str | None = Query(default=None, max_length=100),
    country: str | None = Query(default=None, pattern="^[A-Za-z]{2}$"),
    issue: str | None = Query(default=None, max_length=100),
    youth_grade: str | None = Query(default=None, pattern="^[Yy][0-4]$"),
    year: int | None = Query(default=None, ge=1900, le=2100),
    start_date: date | None = None,
    end_date: date | None = None,
    scope: str | None = Query(default=None, pattern="^(core|all)$"),
    session: AsyncSession = Depends(get_session),
):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="开始日期不能晚于结束日期")
    filters = (q, country, issue, youth_grade, year, start_date, end_date, scope)
    statement = apply_event_filters(select(Event).options(*event_load_options()), *filters)
    total = await session.scalar(apply_event_filters(select(func.count(Event.id)), *filters)) or 0
    rows = (await session.scalars(statement.order_by(Event.event_date, Event.id))).all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["slug", "start_date", "end_date", "country", "city", "title_zh", "event_type", "issues", "youth_grade", "youth_evidence", "participant_min", "participant_max", "participant_estimate", "participant_note", "geo_precision", "review_status", "researcher_coding_confidence_not_probability", "source_url", "source_accessed_at"])
    for event in rows:
        writer.writerow([
            csv_text(event.slug), event.event_date, event.end_date, csv_text(event.country_code), csv_text(event.city),
            csv_text(event.title_zh), csv_text(event.event_type), csv_text("|".join(event.issues)), csv_text(event.youth_grade),
            csv_text(event.youth_evidence), event.participant_min, event.participant_max, event.participant_estimate,
            csv_text(event.participant_note), csv_text(event.geo_precision), csv_text(event.review_status), event.confidence,
            csv_text(event.source.url), csv_text(source_dict(event.source)["accessed_at"]),
        ])
    content = "\ufeff" + output.getvalue()
    return StreamingResponse(iter([content]), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": "attachment; filename=events.csv",
        "X-Export-Count": str(len(rows)),
        "X-Export-Total": str(total),
    })

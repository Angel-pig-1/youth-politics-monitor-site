from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


def new_id() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ChineseContentMixin:
    title_zh: Mapped[str | None] = mapped_column(Text)
    summary_zh: Mapped[str | None] = mapped_column(Text)
    analysis_text: Mapped[str | None] = mapped_column(Text)
    relevance_level: Mapped[str | None] = mapped_column(String(20))
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Country(Base, TimestampMixin):
    __tablename__ = "countries"

    code: Mapped[str] = mapped_column(String(2), primary_key=True)
    iso3: Mapped[str] = mapped_column(String(3), unique=True)
    name_zh: Mapped[str] = mapped_column(Text)
    name_en: Mapped[str] = mapped_column(Text)
    capital: Mapped[str] = mapped_column(Text)
    subregion: Mapped[str] = mapped_column(String(50), index=True)
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    in_eu: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    in_efta: Mapped[bool] = mapped_column(Boolean, default=False)
    is_transcontinental: Mapped[bool] = mapped_column(Boolean, default=False)
    status_note: Mapped[str | None] = mapped_column(Text)

    events: Mapped[list[Event]] = relationship(back_populates="country")
    organizations: Mapped[list[Organization]] = relationship(back_populates="country")
    statistics: Mapped[list[CountryStatistic]] = relationship(back_populates="country")


class CountryStatistic(Base, TimestampMixin):
    __tablename__ = "country_statistics"
    __table_args__ = (UniqueConstraint("country_code", "indicator_code", "year", name="unique_country_indicator_year"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    country_code: Mapped[str] = mapped_column(ForeignKey("countries.code"), index=True)
    indicator_code: Mapped[str] = mapped_column(String(60), index=True)
    indicator_name: Mapped[str] = mapped_column(Text)
    age_range: Mapped[str | None] = mapped_column(String(30))
    year: Mapped[int] = mapped_column(Integer, index=True)
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(60))
    dataset_version: Mapped[str] = mapped_column(String(60))
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"))

    country: Mapped[Country] = relationship(back_populates="statistics")
    source: Mapped[Source] = relationship()


class Source(Base, TimestampMixin):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    url: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    publisher: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(40), index=True)
    language: Mapped[str] = mapped_column(String(20), default="en")
    published_at: Mapped[date | None] = mapped_column(Date)
    accessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    license: Mapped[str] = mapped_column(String(100), default="保留原文权利，仅保存研究元数据")
    dataset_version: Mapped[str | None] = mapped_column(String(100))
    archive_url: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)


class DataSnapshot(Base, TimestampMixin):
    __tablename__ = "data_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    request_url: Mapped[str] = mapped_column(Text)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    file_path: Mapped[str] = mapped_column(Text, unique=True)
    sha256: Mapped[str] = mapped_column(String(64))
    record_count: Mapped[int] = mapped_column(Integer)
    dataset_version: Mapped[str] = mapped_column(String(60))

    source: Mapped[Source] = relationship()


class Movement(Base, TimestampMixin):
    __tablename__ = "movements"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    name_zh: Mapped[str] = mapped_column(Text)
    name_original: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(40), default="active")
    status_as_of: Mapped[date | None] = mapped_column(Date)
    source_id: Mapped[str | None] = mapped_column(ForeignKey("sources.id"))

    source: Mapped[Source | None] = relationship()
    events: Mapped[list[Event]] = relationship(back_populates="movement")


class Organization(Base, TimestampMixin):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    name: Mapped[str] = mapped_column(Text)
    name_zh: Mapped[str] = mapped_column(Text)
    country_code: Mapped[str] = mapped_column(String(2), ForeignKey("countries.code"), index=True)
    org_type: Mapped[str] = mapped_column(String(60), index=True)
    founded_year: Mapped[int | None] = mapped_column(Integer)
    ideology: Mapped[str | None] = mapped_column(String(100))
    website: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"))

    source: Mapped[Source] = relationship()
    country: Mapped[Country] = relationship(back_populates="organizations", foreign_keys=[country_code])
    event_links: Mapped[list[EventOrganization]] = relationship(back_populates="organization", cascade="all, delete-orphan")


class Event(Base, TimestampMixin):
    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("youth_grade IN ('Y0', 'Y1', 'Y2', 'Y3', 'Y4')", name="valid_youth_grade"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="valid_event_confidence"),
        CheckConstraint("participant_min IS NULL OR participant_min >= 0", name="valid_participant_min"),
        CheckConstraint("participant_max IS NULL OR participant_max >= participant_min", name="valid_participant_range"),
        CheckConstraint("participant_estimate IS NULL OR participant_estimate >= 0", name="valid_participant_estimate"),
        CheckConstraint("participant_estimate IS NULL OR ((participant_min IS NULL OR participant_estimate >= participant_min) AND (participant_max IS NULL OR participant_estimate <= participant_max))", name="valid_participant_estimate_range"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(180), unique=True, index=True)
    title_zh: Mapped[str] = mapped_column(Text)
    title_original: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    event_date: Mapped[date] = mapped_column(Date, index=True)
    end_date: Mapped[date | None] = mapped_column(Date)
    country_code: Mapped[str] = mapped_column(String(2), ForeignKey("countries.code"), index=True)
    country_name: Mapped[str] = mapped_column(String(80))
    region: Mapped[str | None] = mapped_column(String(120))
    city: Mapped[str] = mapped_column(String(120), index=True)
    venue: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    geo_precision: Mapped[str] = mapped_column(String(30), default="city")
    event_type: Mapped[str] = mapped_column(String(50), index=True)
    issues: Mapped[list[str]] = mapped_column(JSON, default=list)
    demands: Mapped[list[str]] = mapped_column(JSON, default=list)
    youth_grade: Mapped[str] = mapped_column(String(2), index=True)
    youth_leadership: Mapped[str] = mapped_column(String(30), default="unknown")
    youth_participant_share: Mapped[str] = mapped_column(String(30), default="unknown")
    youth_age_definition: Mapped[str] = mapped_column(Text, default="来源未报告统一年龄；按组织或参与证据编码")
    youth_evidence: Mapped[str] = mapped_column(Text)
    participant_min: Mapped[int | None] = mapped_column(Integer)
    participant_max: Mapped[int | None] = mapped_column(Integer)
    participant_estimate: Mapped[int | None] = mapped_column(Integer)
    participant_note: Mapped[str | None] = mapped_column(Text)
    peaceful: Mapped[bool | None] = mapped_column(Boolean)
    arrests: Mapped[int | None] = mapped_column(Integer)
    injuries: Mapped[int | None] = mapped_column(Integer)
    review_status: Mapped[str] = mapped_column(String(30), default="reviewed")
    confidence: Mapped[float] = mapped_column(Float, default=0.8)
    movement_id: Mapped[str | None] = mapped_column(ForeignKey("movements.id"))
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"))

    movement: Mapped[Movement | None] = relationship(back_populates="events")
    country: Mapped[Country] = relationship(back_populates="events")
    source: Mapped[Source] = relationship()
    organization_links: Mapped[list[EventOrganization]] = relationship(back_populates="event", cascade="all, delete-orphan")
    issue_links: Mapped[list[EventIssue]] = relationship(back_populates="event", cascade="all, delete-orphan")
    evidence_links: Mapped[list[EventSource]] = relationship(back_populates="event", cascade="all, delete-orphan")
    policies: Mapped[list[PolicyResponse]] = relationship(back_populates="event")


class EventSource(Base):
    __tablename__ = "event_sources"
    __table_args__ = (UniqueConstraint("event_id", "source_id", name="unique_event_source"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    supports: Mapped[list[str]] = mapped_column(JSON, default=list)
    quote: Mapped[str | None] = mapped_column(Text)
    page_locator: Mapped[str | None] = mapped_column(Text)

    event: Mapped[Event] = relationship(back_populates="evidence_links")
    source: Mapped[Source] = relationship()


class EventIssue(Base):
    __tablename__ = "event_issues"
    __table_args__ = (UniqueConstraint("event_id", "issue", name="unique_event_issue"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    issue: Mapped[str] = mapped_column(String(100), index=True)

    event: Mapped[Event] = relationship(back_populates="issue_links")


class EventOrganization(Base):
    __tablename__ = "event_organizations"
    __table_args__ = (UniqueConstraint("event_id", "organization_id", "role", name="unique_event_organization_role"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(50), default="participant")
    source_id: Mapped[str | None] = mapped_column(ForeignKey("sources.id"))

    source: Mapped[Source | None] = relationship()
    event: Mapped[Event] = relationship(back_populates="organization_links")
    organization: Mapped[Organization] = relationship(back_populates="event_links")


class PolicyResponse(Base, TimestampMixin):
    __tablename__ = "policy_responses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(180), unique=True)
    title: Mapped[str] = mapped_column(Text)
    jurisdiction: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(40), index=True)
    response_date: Mapped[date] = mapped_column(Date)
    document_type: Mapped[str] = mapped_column(String(60), default="policy")
    proposer: Mapped[str | None] = mapped_column(Text)
    withdrawn_date: Mapped[date | None] = mapped_column(Date)
    summary: Mapped[str] = mapped_column(Text)
    movement_id: Mapped[str | None] = mapped_column(ForeignKey("movements.id"))
    event_id: Mapped[str | None] = mapped_column(ForeignKey("events.id"))
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"))

    movement: Mapped[Movement | None] = relationship()
    event: Mapped[Event | None] = relationship(back_populates="policies")
    source: Mapped[Source] = relationship()


class SurveyIndicator(Base, TimestampMixin):
    __tablename__ = "survey_indicators"
    __table_args__ = (UniqueConstraint("slug", "country_code", "age_range", "wave", name="unique_survey_indicator_group"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(180))
    name: Mapped[str] = mapped_column(Text)
    survey: Mapped[str] = mapped_column(String(120), index=True)
    wave: Mapped[str] = mapped_column(String(60))
    country_code: Mapped[str] = mapped_column(String(2), ForeignKey("countries.code"), index=True)
    age_range: Mapped[str] = mapped_column(String(30))
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(30), default="percent")
    sample_size: Mapped[int | None] = mapped_column(Integer)
    margin_error: Mapped[float | None] = mapped_column(Float)
    question_wording: Mapped[str | None] = mapped_column(Text)
    estimate_method: Mapped[str | None] = mapped_column(Text)
    denominator: Mapped[str | None] = mapped_column(Text)
    geographic_coverage: Mapped[str | None] = mapped_column(Text)
    weight_note: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"))

    source: Mapped[Source] = relationship()


class MediaArticle(Base, TimestampMixin, ChineseContentMixin):
    __tablename__ = "media_articles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    url: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    domain: Mapped[str] = mapped_column(String(255), index=True)
    language: Mapped[str | None] = mapped_column(String(40), index=True)
    source_country: Mapped[str | None] = mapped_column(String(100), index=True)
    social_image: Mapped[str | None] = mapped_column(Text)
    first_collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    contexts: Mapped[list[MediaArticleContext]] = relationship(back_populates="article", cascade="all, delete-orphan")


class CollectionRun(Base, TimestampMixin):
    __tablename__ = "collection_runs"
    __table_args__ = (UniqueConstraint("country_code", "theme", "window_start", "window_end", "query_text", name="unique_collection_window"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source: Mapped[str] = mapped_column(String(40), default="gdelt_doc_2")
    country_code: Mapped[str] = mapped_column(ForeignKey("countries.code"), index=True)
    theme: Mapped[str] = mapped_column(String(60), index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    query_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    http_status: Mapped[int | None] = mapped_column(Integer)
    records_returned: Mapped[int] = mapped_column(Integer, default=0)
    new_articles: Mapped[int] = mapped_column(Integer, default=0)
    filtered_out: Mapped[int] = mapped_column(Integer, default=0)
    raw_path: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)

    contexts: Mapped[list[MediaArticleContext]] = relationship(back_populates="run")


class MediaArticleContext(Base):
    __tablename__ = "media_article_contexts"
    __table_args__ = (UniqueConstraint("article_id", "country_code", "theme", "window_start", "window_end", name="unique_article_context"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    article_id: Mapped[str] = mapped_column(ForeignKey("media_articles.id", ondelete="CASCADE"), index=True)
    country_code: Mapped[str] = mapped_column(ForeignKey("countries.code"), index=True)
    theme: Mapped[str] = mapped_column(String(60), index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    run_id: Mapped[str] = mapped_column(ForeignKey("collection_runs.id"), index=True)
    review_status: Mapped[str] = mapped_column(String(30), default="unreviewed", index=True)

    article: Mapped[MediaArticle] = relationship(back_populates="contexts")
    run: Mapped[CollectionRun] = relationship(back_populates="contexts")


class BulkFile(Base, TimestampMixin):
    __tablename__ = "bulk_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source: Mapped[str] = mapped_column(String(40), default="gdelt_gkg_2")
    batch_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), unique=True, index=True)
    url: Mapped[str] = mapped_column(Text, unique=True)
    local_path: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(String(64))
    http_status: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    matched_rows: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)

    candidates: Mapped[list[BulkCandidate]] = relationship(back_populates="bulk_file")


class BulkCandidate(Base, TimestampMixin, ChineseContentMixin):
    __tablename__ = "bulk_candidates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    gkg_record_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    source_collection_id: Mapped[int | None] = mapped_column(Integer)
    source_common_name: Mapped[str | None] = mapped_column(String(255), index=True)
    url: Mapped[str | None] = mapped_column(Text)
    themes: Mapped[list[str]] = mapped_column(JSON, default=list)
    locations: Mapped[list[dict]] = mapped_column(JSON, default=list)
    persons: Mapped[list[str]] = mapped_column(JSON, default=list)
    organizations: Mapped[list[str]] = mapped_column(JSON, default=list)
    all_names: Mapped[list[str]] = mapped_column(JSON, default=list)
    tone: Mapped[list[float | None]] = mapped_column(JSON, default=list)
    translation_info: Mapped[str | None] = mapped_column(Text)
    research_themes: Mapped[list[str]] = mapped_column(JSON, default=list)
    bulk_file_id: Mapped[str] = mapped_column(ForeignKey("bulk_files.id"), index=True)
    review_status: Mapped[str] = mapped_column(String(30), default="unreviewed", index=True)

    bulk_file: Mapped[BulkFile] = relationship(back_populates="candidates")
    country_links: Mapped[list[BulkCandidateCountry]] = relationship(back_populates="candidate", cascade="all, delete-orphan")


class BulkCandidateCountry(Base):
    __tablename__ = "bulk_candidate_countries"
    __table_args__ = (UniqueConstraint("candidate_id", "country_code", name="unique_bulk_candidate_country"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("bulk_candidates.id", ondelete="CASCADE"), index=True)
    country_code: Mapped[str] = mapped_column(ForeignKey("countries.code"), index=True)

    candidate: Mapped[BulkCandidate] = relationship(back_populates="country_links")


class EventCandidate(Base, TimestampMixin):
    __tablename__ = "event_candidates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    title_zh: Mapped[str] = mapped_column(Text)
    summary_zh: Mapped[str] = mapped_column(Text)
    event_date: Mapped[date] = mapped_column(Date, index=True)
    country_code: Mapped[str | None] = mapped_column(ForeignKey("countries.code"), index=True)
    country_name: Mapped[str | None] = mapped_column(String(80))
    location_note: Mapped[str] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(String(50), index=True)
    issues: Mapped[list[str]] = mapped_column(JSON, default=list)
    youth_grade: Mapped[str] = mapped_column(String(2), default="Y0")
    youth_evidence: Mapped[str] = mapped_column(Text)
    relevance_level: Mapped[str] = mapped_column(String(20), index=True)
    review_status: Mapped[str] = mapped_column(String(30), default="unreviewed", index=True)
    original_text: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text)
    analysis_text: Mapped[str | None] = mapped_column(Text)
    bulk_candidate_id: Mapped[str] = mapped_column(ForeignKey("bulk_candidates.id", ondelete="CASCADE"), unique=True)
    bulk_candidate: Mapped[BulkCandidate] = relationship()


class ArticleContent(Base, TimestampMixin):
    __tablename__ = "article_contents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("bulk_candidates.id", ondelete="CASCADE"), unique=True, index=True)
    url: Mapped[str] = mapped_column(Text)
    final_url: Mapped[str | None] = mapped_column(Text)
    http_status: Mapped[int | None] = mapped_column(Integer)
    title_original: Mapped[str | None] = mapped_column(Text)
    content_text: Mapped[str | None] = mapped_column(Text)
    raw_path: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(String(64))
    content_status: Mapped[str] = mapped_column(String(40), index=True)
    error: Mapped[str | None] = mapped_column(Text)
    generated_json: Mapped[dict | None] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Transmission(Base, TimestampMixin):
    __tablename__ = "transmissions"
    __table_args__ = (
        CheckConstraint("evidence_grade IS NULL OR evidence_grade IN ('E1', 'E2', 'E3', 'E4')", name="valid_evidence_grade"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="valid_transmission_confidence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(180), unique=True)
    source_event_id: Mapped[str | None] = mapped_column(ForeignKey("events.id"))
    target_event_id: Mapped[str | None] = mapped_column(ForeignKey("events.id"))
    source_label: Mapped[str] = mapped_column(Text)
    target_label: Mapped[str] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(String(60), index=True)
    transmission_type: Mapped[str] = mapped_column(String(60), index=True)
    content_summary: Mapped[str] = mapped_column(Text)
    source_date: Mapped[date] = mapped_column(Date)
    target_date: Mapped[date] = mapped_column(Date)
    lag_days: Mapped[int] = mapped_column(Integer)
    relation_category: Mapped[str] = mapped_column(String(30), default="transmission", index=True)
    evidence_grade: Mapped[str | None] = mapped_column(String(2), index=True)
    evidence_summary: Mapped[str] = mapped_column(Text)
    alternative_explanations: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    review_status: Mapped[str] = mapped_column(String(30), default="candidate")
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"))

    source_event: Mapped[Event | None] = relationship(foreign_keys=[source_event_id])
    target_event: Mapped[Event | None] = relationship(foreign_keys=[target_event_id])
    source: Mapped[Source] = relationship()

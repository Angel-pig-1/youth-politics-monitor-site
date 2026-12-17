from datetime import timezone

from .models import Country, CountryStatistic, Event, Organization, PolicyResponse, Source, SurveyIndicator, Transmission


def iso_utc(value) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def country_dict(country: Country) -> dict:
    return {
        "code": country.code,
        "iso3": country.iso3,
        "name_zh": country.name_zh,
        "name_en": country.name_en,
        "capital": country.capital,
        "subregion": country.subregion,
        "latitude": country.latitude,
        "longitude": country.longitude,
        "in_eu": country.in_eu,
        "in_efta": country.in_efta,
        "is_transcontinental": country.is_transcontinental,
        "status_note": country.status_note,
    }


def country_statistic_dict(statistic: CountryStatistic) -> dict:
    return {
        "id": statistic.id,
        "country_code": statistic.country_code,
        "indicator_code": statistic.indicator_code,
        "indicator_name": statistic.indicator_name,
        "age_range": statistic.age_range,
        "year": statistic.year,
        "value": statistic.value,
        "unit": statistic.unit,
        "dataset_version": statistic.dataset_version,
        "source": source_dict(statistic.source),
    }


def source_dict(source: Source) -> dict:
    return {
        "id": source.id,
        "url": source.url,
        "title": source.title,
        "publisher": source.publisher,
        "source_type": source.source_type,
        "language": source.language,
        "published_at": source.published_at.isoformat() if source.published_at else None,
        "accessed_at": iso_utc(source.accessed_at),
        "license": source.license,
        "dataset_version": source.dataset_version,
        "archive_url": source.archive_url,
        "notes": source.notes,
    }


def event_dict(event: Event, detailed: bool = False) -> dict:
    data = {
        "id": event.id,
        "slug": event.slug,
        "title_zh": event.title_zh,
        "title_original": event.title_original,
        "summary": event.summary,
        "event_date": event.event_date.isoformat(),
        "end_date": event.end_date.isoformat() if event.end_date else None,
        "country_code": event.country_code,
        "country_name": event.country_name,
        "region": event.region,
        "city": event.city,
        "venue": event.venue,
        "latitude": event.latitude,
        "longitude": event.longitude,
        "geo_precision": event.geo_precision,
        "event_type": event.event_type,
        "issues": sorted(link.issue for link in event.issue_links),
        "demands": event.demands,
        "youth_grade": event.youth_grade,
        "youth_leadership": event.youth_leadership,
        "youth_participant_share": event.youth_participant_share,
        "youth_age_definition": event.youth_age_definition,
        "youth_evidence": event.youth_evidence,
        "participant_min": event.participant_min,
        "participant_max": event.participant_max,
        "participant_estimate": event.participant_estimate,
        "participant_note": event.participant_note,
        "peaceful": event.peaceful,
        "arrests": event.arrests,
        "injuries": event.injuries,
        "review_status": event.review_status,
        "confidence": event.confidence,
        "movement": None,
        "source": source_dict(event.source),
    }
    if event.movement:
        data["movement"] = {
            "slug": event.movement.slug,
            "name_zh": event.movement.name_zh,
            "name_original": event.movement.name_original,
        }
    if detailed:
        data["organizations"] = [
            {"role": link.role, "role_source": source_dict(link.source) if link.source else None, **organization_dict(link.organization)}
            for link in event.organization_links
        ]
        data["evidence_sources"] = [{
            "supports": link.supports,
            "quote": link.quote,
            "page_locator": link.page_locator,
            "source": source_dict(link.source),
        } for link in event.evidence_links]
        data["policies"] = [policy_dict(policy) for policy in event.policies]
    return data


def organization_dict(organization: Organization) -> dict:
    return {
        "id": organization.id,
        "slug": organization.slug,
        "name": organization.name,
        "name_zh": organization.name_zh,
        "country_code": organization.country_code,
        "org_type": organization.org_type,
        "founded_year": organization.founded_year,
        "ideology": organization.ideology,
        "website": organization.website,
        "description": organization.description,
        "source": source_dict(organization.source),
    }


def policy_dict(policy: PolicyResponse) -> dict:
    return {
        "id": policy.id,
        "slug": policy.slug,
        "title": policy.title,
        "jurisdiction": policy.jurisdiction,
        "status": policy.status,
        "response_date": policy.response_date.isoformat(),
        "document_type": policy.document_type,
        "proposer": policy.proposer,
        "withdrawn_date": policy.withdrawn_date.isoformat() if policy.withdrawn_date else None,
        "summary": policy.summary,
        "source": source_dict(policy.source),
    }


def survey_dict(indicator: SurveyIndicator) -> dict:
    return {
        "id": indicator.id,
        "slug": indicator.slug,
        "name": indicator.name,
        "survey": indicator.survey,
        "wave": indicator.wave,
        "country_code": indicator.country_code,
        "age_range": indicator.age_range,
        "value": indicator.value,
        "unit": indicator.unit,
        "sample_size": indicator.sample_size,
        "margin_error": indicator.margin_error,
        "question_wording": indicator.question_wording,
        "estimate_method": indicator.estimate_method,
        "denominator": indicator.denominator,
        "geographic_coverage": indicator.geographic_coverage,
        "weight_note": indicator.weight_note,
        "source": source_dict(indicator.source),
    }


def transmission_dict(transmission: Transmission) -> dict:
    return {
        "id": transmission.id,
        "slug": transmission.slug,
        "source_event": event_dict(transmission.source_event) if transmission.source_event else None,
        "target_event": event_dict(transmission.target_event) if transmission.target_event else None,
        "source_label": transmission.source_label,
        "target_label": transmission.target_label,
        "channel": transmission.channel,
        "transmission_type": transmission.transmission_type,
        "relation_category": transmission.relation_category,
        "content_summary": transmission.content_summary,
        "source_date": transmission.source_date.isoformat(),
        "target_date": transmission.target_date.isoformat(),
        "lag_days": transmission.lag_days,
        "evidence_grade": transmission.evidence_grade,
        "evidence_summary": transmission.evidence_summary,
        "alternative_explanations": transmission.alternative_explanations,
        "confidence": transmission.confidence,
        "review_status": transmission.review_status,
        "source": source_dict(transmission.source),
    }

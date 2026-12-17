import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import Connection, inspect, select

from .base import Base
from .countries import COUNTRY_DATA
from .models import Country, EventIssue, EventSource


def upgrade_legacy(connection: Connection) -> None:
    inspector = inspect(connection)
    existing = set(inspector.get_table_names())
    for name, table in Base.metadata.tables.items():
        if name not in existing:
            table.create(connection)
    now = datetime.now(timezone.utc)
    existing_country_codes = set(connection.execute(select(Country.code)).scalars().all())
    countries = [{
        "code": item[0], "iso3": item[1], "name_zh": item[2], "name_en": item[3],
        "capital": item[4], "subregion": item[5], "latitude": item[6], "longitude": item[7],
        "in_eu": item[8], "in_efta": item[9], "is_transcontinental": item[10],
        "status_note": item[11], "created_at": now, "updated_at": now,
    } for item in COUNTRY_DATA if item[0] not in existing_country_codes]
    if countries:
        connection.execute(Country.__table__.insert(), countries)
    connection.execute(Country.__table__.update().where(Country.code == "XK").values(iso3="XKX"))

    event_columns = {column["name"] for column in inspect(connection).get_columns("events")}
    with connection.begin_nested():
        if "youth_leadership" not in event_columns:
            connection.exec_driver_sql("ALTER TABLE events ADD COLUMN youth_leadership VARCHAR(30) NOT NULL DEFAULT 'unknown'")
        if "youth_participant_share" not in event_columns:
            connection.exec_driver_sql("ALTER TABLE events ADD COLUMN youth_participant_share VARCHAR(30) NOT NULL DEFAULT 'unknown'")
        if "youth_age_definition" not in event_columns:
            connection.exec_driver_sql("ALTER TABLE events ADD COLUMN youth_age_definition TEXT NOT NULL DEFAULT '来源未报告统一年龄'")

    optional_columns = {
        "movements": [("status_as_of", "DATE"), ("source_id", "VARCHAR(36)")],
        "event_organizations": [("source_id", "VARCHAR(36)")],
        "policy_responses": [("document_type", "VARCHAR(60) NOT NULL DEFAULT 'policy'"), ("proposer", "TEXT"), ("withdrawn_date", "DATE")],
        "transmissions": [("relation_category", "VARCHAR(30) NOT NULL DEFAULT 'transmission'")],
        "country_statistics": [("is_current", "BOOLEAN NOT NULL DEFAULT 1"), ("last_seen_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'")],
    }
    for table, columns in optional_columns.items():
        if table not in existing:
            continue
        present = {column["name"] for column in inspect(connection).get_columns(table)}
        for name, definition in columns:
            if name not in present:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

    if "transmissions" in existing:
        connection.exec_driver_sql("UPDATE transmissions SET relation_category = 'coordination', evidence_grade = NULL WHERE slug IN ('global-call-new-york-2019', 'global-call-berlin-2019', 'mfol-sibling-marches-2018')")
        for slug, grade in [("global-climate-strike-berlin-2019", "Y0"), ("global-climate-strike-london-2019", "Y3")]:
            connection.exec_driver_sql(
                "UPDATE events SET youth_grade = ?, peaceful = NULL, review_status = 'needs_review' WHERE slug = ?",
                (grade, slug),
            )

    existing_issues = set(connection.execute(select(EventIssue.event_id, EventIssue.issue)).all())
    existing_sources = set(connection.execute(select(EventSource.event_id, EventSource.source_id)).all())
    rows = connection.exec_driver_sql("SELECT id, issues, source_id FROM events").all()
    for event_id, issues, source_id in rows:
        parsed_issues = json.loads(issues) if isinstance(issues, str) else issues
        for issue in parsed_issues or []:
            if (event_id, issue) not in existing_issues:
                connection.execute(EventIssue.__table__.insert(), {
                    "id": str(uuid.uuid4()), "event_id": event_id, "issue": issue,
                })
        if (event_id, source_id) not in existing_sources:
            connection.execute(EventSource.__table__.insert(), {
                "id": str(uuid.uuid4()), "event_id": event_id, "source_id": source_id,
                "supports": ["primary_record"], "quote": None, "page_locator": None,
            })

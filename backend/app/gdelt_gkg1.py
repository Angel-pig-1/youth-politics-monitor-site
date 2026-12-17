import argparse
import asyncio
import hashlib
import json
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from .countries import seed_countries
from .database import SessionLocal
from .gdelt_bulk import ACTION_THEMES, FIPS_TO_COUNTRY, GdeltBulkCollector, YOUTH_PATTERN, parse_locations, parse_themes, parse_tone, prune_raw_files, record_bulk_coverage, research_themes, split_values
from .gdelt_collector import collector_lock
from .models import BulkFile


LEGACY_FIPS = {"BU": "BG", "TU": "TR", "CJ": "HR", "BO": "BA"}


def gkg1_url(batch: datetime) -> str:
    return f"https://data.gdeltproject.org/gkg/{batch:%Y%m%d}.gkg.csv.zip"


def parse_gkg1_row(row: list[str], file_id: str) -> tuple[dict, list[str]] | None:
    if len(row) < 11 or not row[0].isdigit():
        return None
    themes = list(dict.fromkeys(parse_themes(row[3])))
    persons = split_values(row[5])
    organizations = split_values(row[6])
    all_names = list(dict.fromkeys(persons + organizations + split_values(row[9])))
    locations = parse_locations(row[4])
    countries = list(dict.fromkeys(
        LEGACY_FIPS.get(location.get("fips_country"), FIPS_TO_COUNTRY.get(location.get("fips_country")))
        for location in locations
        if LEGACY_FIPS.get(location.get("fips_country"), FIPS_TO_COUNTRY.get(location.get("fips_country")))
    ))
    if not countries:
        return None
    names_text = "\n".join(all_names).upper()
    matched_themes = research_themes(themes, f"{names_text} {row[10]}")
    has_action = any(any(action in theme.upper() for action in ACTION_THEMES) for theme in themes)
    if not (YOUTH_PATTERN.search(names_text) and has_action and matched_themes):
        return None
    seen_at = datetime.strptime(row[0], "%Y%m%d").replace(tzinfo=timezone.utc)
    record_id = "gkg1-" + hashlib.sha256("\t".join(row).encode()).hexdigest()[:40]
    return {
        "gkg_record_id": record_id,
        "seen_at": seen_at,
        "source_collection_id": None,
        "source_common_name": row[9] or None,
        "url": row[10] if row[10].startswith(("http://", "https://")) else None,
        "themes": themes,
        "locations": locations,
        "persons": persons,
        "organizations": organizations,
        "all_names": all_names,
        "tone": parse_tone(row[7]),
        "translation_info": None,
        "research_themes": matched_themes,
        "bulk_file_id": file_id,
    }, countries


class Gkg1Collector(GdeltBulkCollector):
    async def get_file(self, batch: datetime) -> BulkFile:
        file = await self.session.scalar(select(BulkFile).where(BulkFile.batch_time == batch))
        if file is None:
            file = BulkFile(batch_time=batch, url=gkg1_url(batch), source="gdelt_gkg_1")
            self.session.add(file)
        else:
            file.url = gkg1_url(batch)
            file.source = "gdelt_gkg_1"
        await self.session.commit()
        return file


async def main() -> None:
    parser = argparse.ArgumentParser(description="GDELT GKG 1.0逐日历史采集")
    parser.add_argument("--date", default="2013-04-01")
    parser.add_argument("--end-date")
    parser.add_argument("--reprocess", action="store_true")
    args = parser.parse_args()
    start = datetime.strptime(args.date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = datetime.strptime(args.end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc) if args.end_date else start
    if end < start:
        raise ValueError("结束日期不能早于开始日期")
    with collector_lock():
        async with SessionLocal() as session:
            await seed_countries(session)
            async with httpx.AsyncClient(timeout=httpx.Timeout(120), follow_redirects=True, headers={"User-Agent": "YouthPoliticsAtlas/0.1 GDELT GKG 1.0"}) as client:
                collector = Gkg1Collector(session, client, use_curl=True)
                collector.row_parser = parse_gkg1_row
                failures = []
                current = start
                while current <= end:
                    result = await collector.collect([current], reprocess=args.reprocess)
                    failures.extend(result["failures"])
                    await prune_raw_files(session, current - timedelta(days=7))
                    print(json.dumps({"date": current.date().isoformat(), "failures": result["failures"], "coverage": result["coverage"]}, ensure_ascii=False), flush=True)
                    current += timedelta(days=1)
                if failures:
                    raise RuntimeError("部分GKG 1.0文件失败，可重运行续采")


if __name__ == "__main__":
    asyncio.run(main())

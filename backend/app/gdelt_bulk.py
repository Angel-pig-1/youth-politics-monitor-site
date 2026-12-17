import argparse
import asyncio
import csv
import hashlib
import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .config import BASE_DIR, settings
from .content_analysis import analyze_bulk_candidate
from .countries import EUROPEAN_COUNTRY_CODES, seed_countries
from .database import SessionLocal
from .gdelt_collector import THEME_QUERIES, collector_lock, parse_seen_at
from .models import BulkCandidate, BulkCandidateCountry, BulkFile, CollectionRun, EventCandidate, utc_now


FIPS_TO_COUNTRY = {
    "AL": "AL", "AD": "AD", "AM": "AM", "AU": "AT", "AZ": "AZ", "BY": "BY",
    "BE": "BE", "BK": "BA", "BG": "BG", "HR": "HR", "CY": "CY", "EZ": "CZ",
    "DA": "DK", "EN": "EE", "FI": "FI", "FR": "FR", "GM": "DE", "GG": "GE",
    "GR": "GR", "HU": "HU", "IC": "IS", "EI": "IE", "IT": "IT", "KZ": "KZ",
    "KV": "XK", "LG": "LV", "LS": "LI", "LH": "LT", "LU": "LU", "MT": "MT",
    "MD": "MD", "MN": "MC", "MJ": "ME", "NL": "NL", "MK": "MK", "NO": "NO",
    "PL": "PL", "PO": "PT", "RO": "RO", "RS": "RU", "SM": "SM", "RI": "RS",
    "LO": "SK", "SI": "SI", "SP": "ES", "SW": "SE", "SZ": "CH", "TU": "TR",
    "UP": "UA", "UK": "GB", "VT": "VA", "US": "US",
}
YOUTH_PATTERN = re.compile(r"\b(YOUTH|STUDENT|STUDENTS|TEENAGER|TEENAGERS|SCHOOLCHILDREN)\b", re.IGNORECASE)
ACTION_THEMES = ("PROTEST", "STRIKE", "ACTIVISM", "DEMONSTRATION")
FILTER_VERSION = "gkg-youth-action-five-themes-v1"


def research_themes(themes: list[str], original_text: str) -> list[str]:
    text = " ".join(themes + [original_text]).upper()
    matches = []
    if any(word in text for word in ("CLIMATE", "GLOBAL_WARMING", "GLOBAL WARMING", "ENVIRONMENT")):
        matches.append("climate")
    if any(word in text for word in ("COST OF LIVING", "COST_OF_LIVING", "HOUSING", "RENT", "WAGES", "UNEMPLOYMENT", "LABOR", "LABOUR", "ECON_")):
        matches.append("cost_of_living")
    if any(word in text for word in ("GAZA", "PALESTIN", "ISRAEL", "UKRAINE", "INTERNATIONAL_CONFLICT")):
        matches.append("campus_gaza")
    if any(word in text for word in ("BLACK LIVES MATTER", "BLACK_LIVES_MATTER", "RACISM", "RACIAL", "POLICE BRUTALITY", "POLICE_BRUTALITY", "DISCRIMINATION")):
        matches.append("antiracism")
    if any(word in text for word in ("FAR RIGHT", "FAR_RIGHT", "RIGHT WING", "RIGHT_WING", "NATIONALIST", "CONSERVATIVE", "POPULIST")):
        matches.append("right_wing_youth")
    return matches


def bulk_url(batch: datetime) -> str:
    return f"https://data.gdeltproject.org/gdeltv2/{batch:%Y%m%d%H%M%S}.gkg.csv.zip"


def split_values(value: str) -> list[str]:
    return [item for item in value.split(";") if item] if value else []


def parse_themes(value: str) -> list[str]:
    return [item.split(",", 1)[0] for item in split_values(value)]


def parse_tone(value: str) -> list[float | None]:
    result = []
    for item in value.split(","):
        try:
            result.append(float(item))
        except (ValueError, TypeError):
            result.append(None)
    return result


def parse_locations(value: str) -> list[dict]:
    locations = []
    for item in split_values(value):
        fields = item.split("#")
        if len(fields) < 3:
            continue
        locations.append({
            "type": fields[0],
            "name": fields[1],
            "fips_country": fields[2],
            "adm1": fields[3] if len(fields) > 3 else None,
            "latitude": fields[5] if len(fields) > 5 else None,
            "longitude": fields[6] if len(fields) > 6 else None,
            "feature_id": fields[7] if len(fields) > 7 else None,
        })
    return locations


def location_countries(locations: list[dict]) -> list[str]:
    return list(dict.fromkeys(
        FIPS_TO_COUNTRY[location["fips_country"]]
        for location in locations
        if location.get("fips_country") in FIPS_TO_COUNTRY
    ))


def parse_gkg_row(row: list[str], file_id: str) -> tuple[dict, list[str]] | None:
    if len(row) < 24 or not row[0] or not row[1]:
        return None
    themes = list(dict.fromkeys(parse_themes(row[7]) + parse_themes(row[8])))
    persons = split_values(row[12] or row[11])
    organizations = split_values(row[14] or row[13])
    all_names = split_values(row[23])
    locations = parse_locations(row[10] or row[9])
    countries = location_countries(locations)
    if not countries:
        return None
    names_text = "\n".join(persons + organizations + all_names).upper()
    has_youth = bool(YOUTH_PATTERN.search(names_text))
    has_action = any(any(action in theme.upper() for action in ACTION_THEMES) for theme in themes) or "PROTEST" in row[6].upper() or "PROTEST" in row[5].upper()
    matched_themes = research_themes(themes, f"{names_text} {row[4]}")
    if not (has_youth and has_action and matched_themes):
        return None
    try:
        seen_at = parse_seen_at(row[1])
    except ValueError:
        return None
    try:
        source_collection_id = int(row[2]) if row[2] else None
    except ValueError:
        source_collection_id = None
    candidate = {
        "gkg_record_id": row[0],
        "seen_at": seen_at,
        "source_collection_id": source_collection_id,
        "source_common_name": row[3] or None,
        "url": row[4] if row[4].startswith(("http://", "https://")) else None,
        "themes": themes,
        "locations": locations,
        "persons": persons,
        "organizations": organizations,
        "all_names": all_names,
        "tone": parse_tone(row[15]),
        "translation_info": row[25] if len(row) > 25 else None,
        "research_themes": matched_themes,
        "bulk_file_id": file_id,
    }
    return candidate, countries


def existing_valid_file(file: BulkFile) -> Path | None:
    if not file.local_path or not file.sha256:
        return None
    path = Path(file.local_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == file.sha256:
        return path
    return None


async def backfill_research_themes(session: AsyncSession) -> int:
    candidates = (await session.scalars(select(BulkCandidate).options(selectinload(BulkCandidate.country_links)))).all()
    changed = 0
    for candidate in candidates:
        original = f"{' '.join(candidate.persons + candidate.organizations + candidate.all_names)} {candidate.url or ''}"
        detected = research_themes(candidate.themes, original)
        if candidate.research_themes != detected:
            candidate.research_themes = detected
            analyze_bulk_candidate(candidate, list(dict.fromkeys(link.country_code for link in candidate.country_links)))
            changed += 1
    await session.commit()
    return changed


async def record_bulk_coverage(session: AsyncSession, start: datetime, end: datetime, source: str = "gdelt_gkg_2") -> dict:
    await backfill_research_themes(session)
    rows = (await session.execute(
        select(BulkCandidateCountry.country_code, BulkCandidate.id, BulkCandidate.research_themes)
        .join(BulkCandidate, BulkCandidate.id == BulkCandidateCountry.candidate_id)
        .join(BulkFile, BulkFile.id == BulkCandidate.bulk_file_id)
        .where(BulkFile.status == "complete", BulkCandidate.seen_at >= start, BulkCandidate.seen_at <= end)
    )).all()
    matches = {(country, theme) for country, _, themes in rows for theme in themes}
    counts = {key: sum(1 for country, _, themes in rows if country == key[0] and key[1] in themes) for key in matches}
    unavailable_files = await session.scalar(select(func.count(BulkFile.id)).where(BulkFile.status == "unavailable", BulkFile.batch_time >= start, BulkFile.batch_time <= end)) or 0
    created = 0
    for country in EUROPEAN_COUNTRY_CODES:
        for theme in THEME_QUERIES:
            count = counts.get((country, theme), 0)
            query = f"{FILTER_VERSION}; country={country}; theme={theme}"
            run = await session.scalar(select(CollectionRun).where(
                CollectionRun.country_code == country,
                CollectionRun.theme == theme,
                CollectionRun.window_start == start,
                CollectionRun.window_end == end,
                CollectionRun.query_text == query,
            ))
            if run is None:
                run = CollectionRun(
                    source=source, country_code=country, theme=theme,
                    window_start=start, window_end=end, query_text=query,
                    requested_at=utc_now(), new_articles=count,
                )
                session.add(run)
                created += 1
            run.status = "source_unavailable" if unavailable_files else ("complete" if count else "no_result")
            run.finished_at = utc_now()
            run.http_status = 404 if unavailable_files else 200
            run.records_returned = count
            run.error = f"该时段有{unavailable_files}个上游批次不存在（404）" if unavailable_files else None
    await session.commit()
    return {"coverage_tasks": len(EUROPEAN_COUNTRY_CODES) * len(THEME_QUERIES), "created": created}


async def prune_raw_files(session: AsyncSession, before: datetime) -> dict:
    files = (await session.scalars(select(BulkFile).where(
        BulkFile.status == "complete", BulkFile.batch_time < before, BulkFile.local_path.is_not(None)
    ))).all()
    removed = 0
    size = 0
    for file in files:
        path = existing_valid_file(file)
        if path is not None:
            size += path.stat().st_size
            path.unlink()
            removed += 1
        file.local_path = None
    await session.commit()
    return {"removed_files": removed, "released_bytes": size}


class GdeltBulkCollector:
    def __init__(self, session: AsyncSession, client: httpx.AsyncClient, use_curl: bool = False, download_concurrency: int = 1):
        self.session = session
        self.client = client
        self.use_curl = use_curl
        self.download_concurrency = download_concurrency
        self.row_parser = parse_gkg_row

    async def get_file(self, batch: datetime) -> BulkFile:
        file = await self.session.scalar(select(BulkFile).where(BulkFile.batch_time == batch))
        if file is None:
            file = BulkFile(batch_time=batch, url=bulk_url(batch))
            self.session.add(file)
            await self.session.commit()
        return file

    async def download(self, file: BulkFile) -> Path:
        existing = existing_valid_file(file)
        if existing is not None:
            return existing
        file.status = "downloading"
        file.started_at = utc_now()
        file.error = None
        await self.session.commit()
        path = Path(settings.raw_data_dir) / "gdelt_gkg" / f"{file.batch_time:%Y%m%d%H%M%S}.gkg.csv.zip"
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".zip.part")
        if self.use_curl:
            process = await asyncio.create_subprocess_exec(
                "curl", "--fail", "--silent", "--show-error", "--location",
                "--connect-timeout", "30", "--speed-time", "60", "--speed-limit", "1024",
                "--max-time", "900", "--retry", "0", "--write-out", "%{http_code}", "--output", str(temporary), file.url,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate()
            file.http_status = int(stdout.decode().strip() or 0)
            if process.returncode != 0:
                temporary.unlink(missing_ok=True)
                raise RuntimeError(f"curl下载失败：{stderr.decode(errors='replace').strip()}")
            file.http_status = 200
        else:
            async with self.client.stream("GET", file.url) as response:
                file.http_status = response.status_code
                response.raise_for_status()
                with temporary.open("wb") as output:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        output.write(chunk)
        size = temporary.stat().st_size
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        temporary.rename(path)
        with zipfile.ZipFile(path) as archive:
            damaged_member = archive.testzip()
            if damaged_member is not None:
                raise ValueError(f"ZIP校验失败：{damaged_member}")
        file.local_path = str(path.relative_to(BASE_DIR))
        file.sha256 = digest
        file.size_bytes = size
        file.status = "processing"
        await self.session.commit()
        return path

    async def store_batch(self, file: BulkFile, rows: list[tuple[dict, list[str]]]) -> None:
        if not rows:
            return
        record_ids = [item[0]["gkg_record_id"] for item in rows]
        existing = {
            candidate.gkg_record_id: candidate
            for candidate in (await self.session.scalars(select(BulkCandidate).where(BulkCandidate.gkg_record_id.in_(record_ids)))).all()
        }
        for data, countries in rows:
            candidate = existing.get(data["gkg_record_id"])
            if candidate is None:
                candidate = BulkCandidate(**data)
                self.session.add(candidate)
                await self.session.flush()
                existing[candidate.gkg_record_id] = candidate
            existing_links = set((await self.session.scalars(select(BulkCandidateCountry.country_code).where(BulkCandidateCountry.candidate_id == candidate.id))).all())
            for country in countries:
                if country not in existing_links:
                    self.session.add(BulkCandidateCountry(candidate=candidate, country_code=country))
            analyze_bulk_candidate(candidate, countries)
        await self.session.commit()

    async def process(self, file: BulkFile, path: Path) -> dict:
        file.status = "processing"
        file.error = None
        file.total_rows = 0
        file.matched_rows = 0
        candidate_ids = select(BulkCandidate.id).where(BulkCandidate.bulk_file_id == file.id)
        reviewed_events = await self.session.scalar(select(func.count(EventCandidate.id)).where(EventCandidate.bulk_candidate_id.in_(candidate_ids), EventCandidate.review_status != "unreviewed")) or 0
        if reviewed_events:
            raise ValueError("该批次包含已复核事件线索，请先保留复核结论再重采")
        await self.session.execute(delete(EventCandidate).where(EventCandidate.bulk_candidate_id.in_(candidate_ids)))
        await self.session.execute(delete(BulkCandidateCountry).where(BulkCandidateCountry.candidate_id.in_(candidate_ids)))
        await self.session.execute(delete(BulkCandidate).where(BulkCandidate.bulk_file_id == file.id))
        await self.session.commit()
        matched = []
        try:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                if not names:
                    raise ValueError("GKG ZIP没有CSV文件")
                csv.field_size_limit(10_000_000)
                with archive.open(names[0]) as raw:
                    reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", errors="replace"), delimiter="\t")
                    for row in reader:
                        file.total_rows += 1
                        parsed = self.row_parser(row, file.id)
                        if parsed:
                            matched.append(parsed)
                            file.matched_rows += 1
                        if len(matched) >= 500:
                            await self.store_batch(file, matched)
                            matched = []
                if matched:
                    await self.store_batch(file, matched)
            file.status = "complete"
            file.finished_at = utc_now()
            file.error = None
            await self.session.commit()
            return {"batch": file.batch_time.isoformat(), "rows": file.total_rows, "matched": file.matched_rows, "size": file.size_bytes}
        except Exception as error:
            await self.session.rollback()
            file.status = "error"
            file.error = str(error)
            await self.session.commit()
            raise

    async def download_one(self, batch: datetime, reprocess: bool, semaphore: asyncio.Semaphore) -> dict:
        async with semaphore, SessionLocal() as session:
            collector = type(self)(session, self.client, use_curl=self.use_curl)
            collector.row_parser = self.row_parser
            file = await collector.get_file(batch)
            if file.status == "unavailable" and not reprocess:
                return {"batch": batch, "path": None, "status": "unavailable"}
            if file.status == "complete" and not reprocess:
                if file.local_path is None:
                    return {"batch": batch, "path": None, "status": "already_complete"}
                if existing_valid_file(file) is not None:
                    return {"batch": batch, "path": existing_valid_file(file), "status": "already_complete"}
            if file.status == "complete":
                file.status = "pending"
                file.error = "本地原始文件缺失或哈希变化，需要重新下载"
                await session.commit()
            for attempt in range(2):
                try:
                    async with asyncio.timeout(960):
                        path = await collector.download(file)
                    return {"batch": batch, "path": path, "status": "downloaded"}
                except Exception as error:
                    http_status = file.http_status
                    await session.rollback()
                    if http_status == 404:
                        file.status = "unavailable"
                        file.http_status = http_status
                        file.error = "GDELT官方服务器不存在该批次文件（404）"
                        file.finished_at = utc_now()
                        file.local_path = None
                        await session.commit()
                        return {"batch": batch, "path": None, "status": "unavailable"}
                    file.status = "error"
                    file.error = f"第{attempt + 1}次尝试：{str(error) or type(error).__name__}"
                    await session.commit()
                    if attempt == 1:
                        return {"batch": batch, "path": None, "error": file.error}
            raise RuntimeError("下载任务未完成")

    async def collect(self, batches: list[datetime], reprocess: bool = False) -> dict:
        semaphore = asyncio.Semaphore(self.download_concurrency)
        downloads = await asyncio.gather(*(self.download_one(batch, reprocess, semaphore) for batch in batches))
        results = []
        failures = []
        for download in downloads:
            batch = download["batch"]
            file = await self.get_file(batch)
            if download.get("status") == "already_complete":
                results.append({"batch": batch.isoformat(), "status": "already_complete"})
                continue
            if download.get("status") == "unavailable":
                results.append({"batch": batch.isoformat(), "status": "unavailable"})
                continue
            if download.get("error"):
                failures.append(batch.isoformat())
                continue
            for attempt in range(2):
                try:
                    result = await self.process(file, download["path"])
                    results.append(result)
                    print(json.dumps(result, ensure_ascii=False), flush=True)
                    break
                except Exception as error:
                    await self.session.rollback()
                    file.status = "error"
                    file.error = f"解析第{attempt + 1}次尝试：{str(error) or type(error).__name__}"
                    await self.session.commit()
                    if attempt == 1:
                        failures.append(batch.isoformat())
        coverage = None
        if not failures and batches:
            coverage = await record_bulk_coverage(self.session, min(batches), max(batches) + timedelta(minutes=14, seconds=59))
        return {"files": len(results), "failures": failures, "coverage": coverage, "results": results}


def parse_batch(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)


async def main() -> None:
    parser = argparse.ArgumentParser(description="GDELT GKG官方批量文件采集")
    parser.add_argument("--date", default="2019-09-20")
    parser.add_argument("--end-date")
    parser.add_argument("--batch")
    parser.add_argument("--max-files", type=int, default=96)
    parser.add_argument("--reprocess", action="store_true")
    parser.add_argument("--download-concurrency", type=int, default=4, choices=range(1, 5))
    parser.add_argument("--retain-raw-days", type=int, default=0, help="保留最近N天原始ZIP；0表示全部保留")
    args = parser.parse_args()
    if args.batch:
        batches = [parse_batch(args.batch)]
    else:
        start = datetime.strptime(args.date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        end = datetime.strptime(args.end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc) if args.end_date else start
        if end < start:
            raise ValueError("结束日期不能早于开始日期")
        days = (end - start).days + 1
        batches = [start + timedelta(minutes=15 * index) for index in range(days * min(args.max_files, 96))]
    with collector_lock():
        async with SessionLocal() as session:
            await seed_countries(session)
            async with httpx.AsyncClient(timeout=httpx.Timeout(120), follow_redirects=True, headers={"User-Agent": "YouthPoliticsAtlas/0.1 academic-research; GDELT GKG bulk"}) as client:
                collector = GdeltBulkCollector(session, client, use_curl=True, download_concurrency=args.download_concurrency)
                group_size = min(args.max_files, 96)
                total_files = 0
                failures = []
                for offset in range(0, len(batches), group_size):
                    group = batches[offset:offset + group_size]
                    result = await collector.collect(group, reprocess=args.reprocess)
                    total_files += result["files"]
                    failures.extend(result["failures"])
                    if args.retain_raw_days:
                        pruned = await prune_raw_files(session, group[-1] - timedelta(days=args.retain_raw_days))
                        print(json.dumps({"raw_retention": pruned}, ensure_ascii=False), flush=True)
                    print(json.dumps({"batch_start": group[0].date().isoformat(), "files": result["files"], "failures": result["failures"], "coverage": result["coverage"]}, ensure_ascii=False), flush=True)
                if failures:
                    raise RuntimeError("部分批量文件失败，可重运行续采")


if __name__ == "__main__":
    asyncio.run(main())

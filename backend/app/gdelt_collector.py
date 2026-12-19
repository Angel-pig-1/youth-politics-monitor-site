import argparse
import asyncio
import fcntl
import gzip
import hashlib
import json
import time
from datetime import datetime, time as datetime_time, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import BASE_DIR, settings
from .content_analysis import analyze_media_article
from .countries import COUNTRY_DATA, EUROPEAN_COUNTRY_CODES, seed_countries
from .database import SessionLocal, commit_with_retry
from .models import CollectionRun, Country, MediaArticle, MediaArticleContext, utc_now


GDELT_DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
THEME_QUERIES = {
    "climate": '(climate OR "global warming")',
    "campus_gaza": '(Gaza OR Palestinian OR Palestine) (campus OR university OR college)',
    "antiracism": '("Black Lives Matter" OR racism OR "police brutality")',
    "cost_of_living": '("cost of living" OR housing OR rent OR wages OR unemployment)',
    "right_wing_youth": '("far right" OR nationalist OR conservative)',
}
COUNTRY_NAMES = {item[0]: (item[3], item[4]) for item in COUNTRY_DATA}


class RateLimitExceeded(RuntimeError):
    pass


class RequestBudgetExceeded(RuntimeError):
    pass


def collector_lock():
    path = BASE_DIR / "data" / "gdelt_collector.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("w")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise RuntimeError("另一个GDELT采集进程正在使用此数据库，本次未启动")
    return handle


def build_query(country_code: str, theme: str) -> str:
    name, capital = COUNTRY_NAMES[country_code]
    return f'("{name}" OR "{capital}") (youth OR student OR students OR teenager OR teenagers) (protest OR protesters OR demonstration OR rally OR strike OR activism) {THEME_QUERIES[theme]}'


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, urlencode(query), ""))


def parse_seen_at(value: str) -> datetime:
    for pattern in ("%Y%m%dT%H%M%SZ", "%Y%m%d%H%M%S", "%Y%m%dT%H%M%S"):
        try:
            return datetime.strptime(value, pattern).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


class GdeltCollector:
    def __init__(self, session: AsyncSession, client: httpx.AsyncClient, rate_seconds: float = 5.2, max_requests: int = 5000):
        self.session = session
        self.client = client
        self.rate_seconds = rate_seconds
        self.max_requests = max_requests
        self.request_count = 0
        self.last_request = 0.0

    async def throttle(self) -> None:
        elapsed = time.monotonic() - self.last_request
        if elapsed < self.rate_seconds:
            await asyncio.sleep(self.rate_seconds - elapsed)

    def save_response(self, run: CollectionRun, content: bytes) -> None:
        digest = hashlib.sha256(content).hexdigest()
        raw_dir = Path(settings.raw_data_dir) / "gdelt" / run.theme
        raw_dir.mkdir(parents=True, exist_ok=True)
        path = raw_dir / f"{run.country_code}_{run.window_start:%Y%m%d%H%M%S}_{run.id}_{digest[:12]}.json.gz"
        path.write_bytes(gzip.compress(content))
        try:
            run.raw_path = str(path.relative_to(BASE_DIR))
        except ValueError:
            run.raw_path = str(path)
        run.sha256 = digest

    async def get_run(self, country: str, theme: str, start: datetime, end: datetime) -> CollectionRun:
        query = build_query(country, theme)
        run = await self.session.scalar(select(CollectionRun).where(
            CollectionRun.country_code == country,
            CollectionRun.theme == theme,
            CollectionRun.window_start == start,
            CollectionRun.window_end == end,
            CollectionRun.query_text == query,
        ))
        if run is None:
            run = CollectionRun(country_code=country, theme=theme, window_start=start, window_end=end, query_text=query)
            self.session.add(run)
            await commit_with_retry(self.session)
        return run

    async def request(self, run: CollectionRun) -> dict:
        params = {
            "QUERY": run.query_text,
            "MODE": "artlist",
            "MAXRECORDS": "250",
            "FORMAT": "json",
            "SORT": "datedesc",
            "STARTDATETIME": run.window_start.strftime("%Y%m%d%H%M%S"),
            "ENDDATETIME": run.window_end.strftime("%Y%m%d%H%M%S"),
        }
        for attempt in range(5):
            if self.request_count >= self.max_requests:
                raise RequestBudgetExceeded("达到本次请求上限；重新运行可从已完成窗口继续")
            await self.throttle()
            started = time.monotonic()
            run.status = "running"
            run.requested_at = utc_now()
            run.error = None
            await commit_with_retry(self.session)
            try:
                response = await self.client.get(GDELT_DOC_URL, params=params)
                self.request_count += 1
                self.last_request = time.monotonic()
                run.http_status = response.status_code
                run.duration_ms = int((time.monotonic() - started) * 1000)
                self.save_response(run, response.content)
                if response.status_code == 429:
                    run.status = "rate_limited"
                    run.error = "GDELT 429，按Retry-After或指数退避"
                    await commit_with_retry(self.session)
                    if attempt == 4:
                        raise RateLimitExceeded("GDELT持续限流，本次任务安全停止")
                    retry_after = response.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after and retry_after.isdigit() else 30 * (2 ** attempt)
                    await asyncio.sleep(delay)
                    continue
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("articles", []), list):
                    raise ValueError("GDELT响应缺少articles数组")
                return payload
            except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError, ValueError) as error:
                self.request_count += 1
                self.last_request = time.monotonic()
                run.status = "error"
                run.error = str(error)
                await commit_with_retry(self.session)
                if attempt == 4:
                    raise
                await asyncio.sleep(2 ** attempt)
        raise RuntimeError("采集请求未完成")

    async def store_articles(self, run: CollectionRun, articles: list[dict]) -> int:
        now = utc_now()
        prepared = {}
        window_start = run.window_start.replace(tzinfo=timezone.utc) if run.window_start.tzinfo is None else run.window_start
        window_end = run.window_end.replace(tzinfo=timezone.utc) if run.window_end.tzinfo is None else run.window_end
        filtered_out = 0
        for item in articles:
            if not item.get("url") or not item.get("seendate"):
                filtered_out += 1
                continue
            seen_at = parse_seen_at(item["seendate"])
            if seen_at < window_start or seen_at > window_end:
                filtered_out += 1
                continue
            url = canonical_url(item["url"])
            prepared[url] = {**item, "_parsed_seen_at": seen_at}
        run.filtered_out = filtered_out
        if articles and not prepared:
            run.status = "error"
            run.error = f"全部{len(articles)}条返回记录超出采集窗口，已拒绝入库"
            await commit_with_retry(self.session)
            raise ValueError(run.error)
        existing_articles = {}
        urls = list(prepared)
        for offset in range(0, len(urls), 500):
            batch = urls[offset:offset + 500]
            rows = (await self.session.scalars(select(MediaArticle).where(MediaArticle.url.in_(batch)))).all()
            existing_articles.update({article.url: article for article in rows})
        new_count = 0
        for url, item in prepared.items():
            article = existing_articles.get(url)
            if article is None:
                article = MediaArticle(
                    url=url,
                    title=item.get("title") or "标题未提供",
                    seen_at=item["_parsed_seen_at"],
                    domain=item.get("domain") or urlsplit(url).netloc,
                    language=item.get("language"),
                    source_country=item.get("sourcecountry"),
                    social_image=item.get("socialimage"),
                )
                self.session.add(article)
                existing_articles[url] = article
                new_count += 1
            else:
                article.last_collected_at = now
                article.title = item.get("title") or article.title
                article.language = item.get("language") or article.language
                article.source_country = item.get("sourcecountry") or article.source_country
        await self.session.flush()
        existing_contexts = set((await session_execute_context_keys(self.session, run.id)).all())
        for url in prepared:
            article = existing_articles[url]
            key = (article.id, run.country_code, run.theme, run.window_start, run.window_end)
            if key in existing_contexts:
                continue
            self.session.add(MediaArticleContext(
                article=article,
                country_code=run.country_code,
                theme=run.theme,
                window_start=run.window_start,
                window_end=run.window_end,
                run_id=run.id,
            ))
        for url in prepared:
            article = existing_articles[url]
            if article.analyzed_at is None:
                analyze_media_article(article, [run.country_code], [run.theme])
        run.records_returned = len(articles)
        run.new_articles = new_count
        run.finished_at = now
        run.status = "saturated" if len(articles) == 250 else "complete"
        run.error = None
        await commit_with_retry(self.session)
        return new_count

    async def collect_window(self, country: str, theme: str, start: datetime, end: datetime, depth: int = 0) -> None:
        run = await self.get_run(country, theme, start, end)
        if run.status in {"truncated", "no_result"} or (run.status == "complete" and run.records_returned < 250):
            return
        if run.status not in {"split", "saturated"}:
            payload = await self.request(run)
            await self.store_articles(run, payload.get("articles", []))
        if run.records_returned < 250:
            return
        duration = end - start
        if duration <= timedelta(days=1) or depth >= 12:
            run.status = "truncated"
            run.error = "该窗口达到250条上限；已保留记录，需更小时间片或另一来源补全"
            await commit_with_retry(self.session)
            return
        run.status = "split"
        await commit_with_retry(self.session)
        midpoint = start + duration / 2
        await self.collect_window(country, theme, start, midpoint, depth + 1)
        await self.collect_window(country, theme, midpoint + timedelta(seconds=1), end, depth + 1)

    async def collect(self, countries: list[str], theme: str, start: datetime, end: datetime) -> dict:
        failures = []
        for index, country in enumerate(countries, 1):
            try:
                await self.collect_window(country, theme, start, end)
                print(json.dumps({"progress": f"{index}/{len(countries)}", "country": country, "requests": self.request_count}, ensure_ascii=False), flush=True)
            except RateLimitExceeded as error:
                await self.session.rollback()
                failures.append(country)
                print(json.dumps({"country": country, "error": str(error) or type(error).__name__}, ensure_ascii=False), flush=True)
            except RequestBudgetExceeded:
                await self.session.rollback()
                raise
            except Exception as error:
                await self.session.rollback()
                failures.append(country)
                print(json.dumps({"country": country, "error": str(error) or type(error).__name__}, ensure_ascii=False), flush=True)
                try:
                    run = await self.get_run(country, theme, start, end)
                    run.status = "error"
                    run.error = str(error)
                    await commit_with_retry(self.session)
                except Exception:
                    await self.session.rollback()
        return {"requests": self.request_count, "failed_countries": failures}


async def session_execute_context_keys(session: AsyncSession, run_id: str):
    return await session.execute(select(
        MediaArticleContext.article_id,
        MediaArticleContext.country_code,
        MediaArticleContext.theme,
        MediaArticleContext.window_start,
        MediaArticleContext.window_end,
    ).where(MediaArticleContext.run_id == run_id))


def parse_date(value: str, end: bool = False) -> datetime:
    parsed = datetime.strptime(value, "%Y-%m-%d")
    return datetime.combine(parsed.date(), datetime_time.max if end else datetime_time.min, tzinfo=timezone.utc)


async def main() -> None:
    parser = argparse.ArgumentParser(description="GDELT欧洲青年政治运动候选语料采集")
    parser.add_argument("--theme", choices=sorted(THEME_QUERIES), default="climate")
    parser.add_argument("--start", default="2019-09-01")
    parser.add_argument("--end", default="2019-10-01")
    parser.add_argument("--countries", default="all")
    parser.add_argument("--max-requests", type=int, default=5000)
    args = parser.parse_args()
    countries = list(EUROPEAN_COUNTRY_CODES) if args.countries == "all" else [code.strip().upper() for code in args.countries.split(",")]
    unknown = set(countries) - set(EUROPEAN_COUNTRY_CODES)
    if unknown:
        raise ValueError(f"未知国家代码：{', '.join(sorted(unknown))}")
    with collector_lock():
        async with SessionLocal() as session:
            await seed_countries(session)
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(90),
                follow_redirects=True,
                headers={"User-Agent": "YouthPoliticsAtlas/0.1 academic-research; GDELT DOC 2.0"},
            ) as client:
                collector = GdeltCollector(session, client, rate_seconds=5.2, max_requests=args.max_requests)
                result = await collector.collect(countries, args.theme, parse_date(args.start), parse_date(args.end, True))
                print(json.dumps(result, ensure_ascii=False), flush=True)
                if result["failed_countries"]:
                    raise RuntimeError("部分国家采集失败；重新运行可续采")


if __name__ == "__main__":
    asyncio.run(main())

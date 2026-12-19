import asyncio
import gzip
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select

from app.database import SessionLocal
from app.gdelt_collector import GdeltCollector, build_query, canonical_url, parse_seen_at
from app.models import CollectionRun, Event, MediaArticle, MediaArticleContext


@pytest_asyncio.fixture(autouse=True)
async def clean_collection(client):
    yield
    async with SessionLocal() as session:
        await session.execute(delete(MediaArticleContext))
        await session.execute(delete(CollectionRun))
        await session.execute(delete(MediaArticle))
        await session.commit()


def test_query_url_and_date_normalization():
    query = build_query("DE", "climate")
    assert "Germany" in query and "Berlin" in query and "climate" in query
    assert canonical_url("HTTPS://Example.COM/story?utm_source=x&id=1#top") == "https://example.com/story?id=1"
    assert parse_seen_at("20190920T120000Z").tzinfo == timezone.utc


@pytest.mark.asyncio
async def test_collect_deduplicates_and_resumes(client):
    calls = 0
    payload = {"articles": [
        {"url": "https://example.org/story?utm_source=feed", "title": "Climate strike", "seendate": "20190920T120000Z", "domain": "example.org", "language": "English", "sourcecountry": "Germany"},
        {"url": "https://example.org/story", "title": "Climate strike", "seendate": "20190920T120000Z", "domain": "example.org", "language": "English", "sourcecountry": "Germany"},
    ]}
    def handler(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=payload)
    async with SessionLocal() as session:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
            collector = GdeltCollector(session, http_client, rate_seconds=0, max_requests=5)
            start = datetime(2019, 9, 1, tzinfo=timezone.utc)
            end = datetime(2019, 10, 1, tzinfo=timezone.utc)
            await collector.collect(["DE"], "climate", start, end)
            assert await session.scalar(select(func.count(MediaArticle.id))) == 1
            assert await session.scalar(select(func.count(MediaArticleContext.id))) == 1
            run = await session.scalar(select(CollectionRun))
            assert run.status == "complete" and run.records_returned == 2
            status = await client.get("/api/v1/collection/status")
            assert status.json()["article_count"] == 1
            assert status.json()["context_count"] == 1
            assert status.json()["candidate_count"] == 1
            assert status.json()["unreviewed_count"] == 1
            assert status.json()["country_count"] == 1
            articles = await client.get("/api/v1/media/articles", params={"country": "DE"})
            assert articles.json()["total"] == 1
            assert articles.json()["items"][0]["source_country"] == "Germany"
            assert "青年气候" in articles.json()["items"][0]["title_zh"]
            assert articles.json()["items"][0]["summary_zh"]
            assert (await client.get("/api/v1/media/articles", params={"country": "FR"})).json()["total"] == 0
            path = Path(run.raw_path)
            if not path.is_absolute():
                path = Path.cwd() / path
            assert hashlib.sha256(gzip.decompress(path.read_bytes())).hexdigest() == run.sha256
            await collector.collect(["DE"], "climate", start, end)
            assert calls == 1
            assert await session.scalar(select(func.count(Event.id))) == 5


@pytest.mark.asyncio
async def test_no_result_window_is_not_requested_again(client):
    async with SessionLocal() as session:
        run = CollectionRun(
            country_code="DE", theme="climate", window_start=datetime(2020, 1, 1, tzinfo=timezone.utc),
            window_end=datetime(2020, 1, 2, tzinfo=timezone.utc), query_text=build_query("DE", "climate"), status="no_result", records_returned=0,
        )
        session.add(run)
        await session.commit()
        calls = 0
        def handler(_request):
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={"articles": []})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
            collector = GdeltCollector(session, http_client, rate_seconds=0, max_requests=5)
            await collector.collect(["DE"], "climate", run.window_start, run.window_end)
        assert calls == 0


@pytest.mark.asyncio
async def test_new_context_does_not_overwrite_generated_media_content(client):
    async with SessionLocal() as session:
        article = MediaArticle(
            url="https://example.org/generated", title="Original", domain="example.org", seen_at=datetime.now(timezone.utc),
            title_zh="真实中文标题", summary_zh="真实中文概要", analysis_text="青年行动", analyzed_at=datetime.now(timezone.utc),
        )
        run = CollectionRun(
            country_code="DE", theme="climate", window_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
            window_end=datetime(2024, 1, 2, tzinfo=timezone.utc), query_text="test",
        )
        session.add_all([article, run])
        await session.commit()
        collector = GdeltCollector(session, httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200))))
        await collector.store_articles(run, [{"url": article.url, "title": "Original", "seendate": "20240101T120000Z"}])
        await session.refresh(article)
        assert article.title_zh == "真实中文标题"
        assert article.summary_zh == "真实中文概要"
        assert article.analysis_text == "青年行动"


@pytest.mark.asyncio
async def test_rate_limit_retries_and_daily_saturated_window_is_flagged(client):
    async def fast_sleep(_seconds):
        return None
    import app.gdelt_collector as module
    original_sleep = module.asyncio.sleep
    module.asyncio.sleep = fast_sleep
    try:
        calls = 0
        def handler(_request):
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(429, headers={"Retry-After": "0"}, text="limited")
            return httpx.Response(200, json={"articles": []})
        async with SessionLocal() as session:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
                collector = GdeltCollector(session, http_client, rate_seconds=0, max_requests=5)
                await collector.collect(["DE"], "climate", datetime(2019, 9, 1, tzinfo=timezone.utc), datetime(2019, 9, 2, tzinfo=timezone.utc))
                assert calls == 2
                run = await session.scalar(select(CollectionRun))
                assert run.status == "complete"
    finally:
        module.asyncio.sleep = original_sleep


@pytest.mark.asyncio
async def test_persistent_rate_limit_does_not_block_other_countries(client):
    import app.gdelt_collector as module

    calls = 0
    delays = []

    def handler(request):
        nonlocal calls
        calls += 1
        if "Andorra" in request.url.params["QUERY"]:
            return httpx.Response(429, text="limited")
        return httpx.Response(200, json={"articles": []})

    async def fast_sleep(seconds):
        delays.append(seconds)

    original_sleep = module.asyncio.sleep
    module.asyncio.sleep = fast_sleep
    try:
        async with SessionLocal() as session:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
                collector = GdeltCollector(session, http_client, rate_seconds=0, max_requests=20)
                result = await collector.collect(["AD", "AZ"], "climate", datetime(2024, 1, 1, tzinfo=timezone.utc), datetime(2024, 1, 2, tzinfo=timezone.utc))
                assert result["failed_countries"] == ["AD"]
                assert calls == 6
                assert delays == [30, 60, 120, 240]
                az_run = await session.scalar(select(CollectionRun).where(CollectionRun.country_code == "AZ"))
                assert az_run.status == "complete"
    finally:
        module.asyncio.sleep = original_sleep


@pytest.mark.asyncio
async def test_out_of_window_response_is_rejected(client):
    payload = {"articles": [{"url": "https://example.org/late", "title": "Outside window", "seendate": "20191002T060000Z", "domain": "example.org"}]}
    def handler(_request):
        return httpx.Response(200, json=payload)
    async with SessionLocal() as session:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
            collector = GdeltCollector(session, http_client, rate_seconds=0, max_requests=2)
            with pytest.raises(ValueError, match="超出采集窗口"):
                await collector.collect_window("AL", "climate", datetime(2019, 9, 1, tzinfo=timezone.utc), datetime(2019, 9, 30, tzinfo=timezone.utc))
            assert await session.scalar(select(func.count(MediaArticle.id))) == 0
            run = await session.scalar(select(CollectionRun))
            assert run.status == "error"
            assert run.filtered_out == 1


@pytest.mark.asyncio
async def test_split_parent_resumes_missing_children(client):
    calls = []
    def handler(request):
        calls.append(request.url.params["STARTDATETIME"])
        return httpx.Response(200, json={"articles": []})
    async with SessionLocal() as session:
        collector = GdeltCollector(session, httpx.AsyncClient(transport=httpx.MockTransport(handler)), rate_seconds=0, max_requests=5)
        start = datetime(2019, 9, 1, tzinfo=timezone.utc)
        end = datetime(2019, 10, 1, tzinfo=timezone.utc)
        midpoint = start + (end - start) / 2
        parent = await collector.get_run("AL", "climate", start, end)
        parent.status = "split"
        parent.records_returned = 250
        left = await collector.get_run("AL", "climate", start, midpoint)
        left.status = "rate_limited"
        await session.commit()
        await collector.collect_window("AL", "climate", start, end)
        assert len(calls) == 2
        assert calls[0] == start.strftime("%Y%m%d%H%M%S")
        assert calls[1] == (midpoint + timedelta(seconds=1)).strftime("%Y%m%d%H%M%S")
        assert await session.scalar(select(func.count(CollectionRun.id))) == 3
        children = (await session.scalars(select(CollectionRun).where(CollectionRun.id != parent.id))).all()
        assert all(run.status == "complete" for run in children)
        await collector.client.aclose()


@pytest.mark.asyncio
async def test_database_failure_rolls_back_before_next_country(client):
    payload = {"articles": [{"url": "https://example.org/valid", "title": "Valid", "seendate": "20190920T120000Z", "domain": "example.org"}]}
    def handler(_request):
        return httpx.Response(200, json=payload)
    async with SessionLocal() as session:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
            collector = GdeltCollector(session, http_client, rate_seconds=0, max_requests=5)
            original_store = collector.store_articles
            async def failing_store(run, articles):
                if run.country_code == "AL":
                    await session.exec_driver_sql("INSERT INTO missing_table VALUES (1)")
                return await original_store(run, articles)
            collector.store_articles = failing_store
            result = await collector.collect(["AL", "DE"], "climate", datetime(2019, 9, 1, tzinfo=timezone.utc), datetime(2019, 10, 1, tzinfo=timezone.utc))
            assert result["failed_countries"] == ["AL"]
            germany = await session.scalar(select(CollectionRun).where(CollectionRun.country_code == "DE"))
            assert germany.status == "complete"
            assert await session.scalar(select(func.count(MediaArticle.id))) == 1

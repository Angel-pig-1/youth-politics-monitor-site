import pytest

from app.article_enrichment import extract_article, parse_generated_json


def test_extract_article_uses_meta_and_body_without_scripts():
    html = '''<html><head><title>Original title</title><meta property="og:title" content="Students protest in Paris"><meta name="description" content="Students called for climate action."></head><body><script>ignored()</script><p>Students from several universities joined a climate demonstration in central Paris on Friday.</p><p>Organizers presented demands for stronger climate policy and public investment.</p></body></html>'''
    result = extract_article(html)
    assert result["title"] == "Students protest in Paris"
    assert "Paris" in result["text"]
    assert "ignored" not in result["text"]


def test_parse_generated_json_accepts_code_fence():
    result = parse_generated_json('```json\n{"title_zh":"青年气候行动","summary_zh":"学生发起气候行动。","analysis":"属于青年行动资料。"}\n```')
    assert result["title_zh"] == "青年气候行动"


def test_parse_generated_json_ignores_trailing_text():
    result = parse_generated_json('{"title_zh":"标题","summary_zh":"概要","analysis":"分析"}\n补充说明')
    assert result["summary_zh"] == "概要"


def test_parse_generated_json_preserves_actual_location():
    result = parse_generated_json('{"title_zh":"学生行动","summary_zh":"学生提出诉求。","location_zh":"乌干达坎帕拉","analysis":"青年行动"}')
    assert result["location_zh"] == "乌干达坎帕拉"


def test_parse_generated_batch_validates_ids_and_content():
    from app.article_enrichment import parse_generated_batch

    value = '[{"id":"a","title_zh":"标题甲","summary_zh":"概要甲","analysis":"分析甲"},{"id":"b","title_zh":"标题乙","summary_zh":"概要乙","analysis":"分析乙"}]'
    result = parse_generated_batch(value, {"a", "b"})
    assert result["a"]["summary_zh"] == "概要甲"
    assert result["b"]["title_zh"] == "标题乙"


def test_parse_generated_batch_rejects_missing_article():
    import pytest
    from app.article_enrichment import IncompleteBatchError, parse_generated_batch

    value = '[{"id":"a","title_zh":"标题甲","summary_zh":"概要甲","analysis":"分析甲"}]'
    with pytest.raises(IncompleteBatchError, match="缺少1条") as caught:
        parse_generated_batch(value, {"a", "b"})
    assert caught.value.generated["a"]["summary_zh"] == "概要甲"
    assert caught.value.missing == {"b"}


@pytest.mark.asyncio
async def test_identical_article_reuses_generated_content(client):
    from datetime import datetime, timezone

    import httpx
    from sqlalchemy import delete, select

    from app.article_enrichment import enrich_one
    from app.database import SessionLocal
    from app.event_candidates import create_event_candidates
    from app.models import ArticleContent, BulkCandidate, BulkCandidateCountry, BulkFile, EventCandidate

    async def run_test():
        html = '<html><head><title>Shared student report</title></head><body><p>Students organized a detailed political action on campus and presented their demands to university administrators during a public meeting.</p><p>Participants explained their organizing plans, discussed youth participation and described the next steps for their campaign in the coming weeks.</p></body></html>'
        extracted = extract_article(html)
        generated = {"title_zh": "学生向校方提出行动诉求", "summary_zh": "学生在校园会议提出诉求。", "analysis": "属于青年校园行动资料。"}
        async with SessionLocal() as session:
            file = BulkFile(batch_time=datetime(2020, 1, 1, tzinfo=timezone.utc), url="https://example.org/reuse-test.gkg.zip")
            first = BulkCandidate(gkg_record_id="reuse-first", seen_at=datetime.now(timezone.utc), url="https://one.example/report", bulk_file=file)
            second = BulkCandidate(gkg_record_id="reuse-second", seen_at=datetime.now(timezone.utc), url="https://two.example/report", bulk_file=file)
            session.add_all([first, second])
            await session.flush()
            session.add(BulkCandidateCountry(candidate=second, country_code="AL"))
            session.add(ArticleContent(candidate_id=first.id, url=first.url, title_original=extracted["title"], content_text=extracted["text"], content_status="ready", generated_json=generated))
            await session.commit()
            await create_event_candidates(session)
            second_id = second.id
        try:
            transport = httpx.MockTransport(lambda request: httpx.Response(200, content=html.encode()))
            async with httpx.AsyncClient(transport=transport) as article_client:
                async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: (_ for _ in ()).throw(AssertionError("不应重复调用模型")))) as ollama:
                    result = await enrich_one(second_id, article_client, ollama, "test", defer_generation=True)
            assert result["status"] == "ready"
            assert result["reused"] is True
            async with SessionLocal() as session:
                record = await session.scalar(select(ArticleContent).where(ArticleContent.candidate_id == second_id))
                event = await session.scalar(select(EventCandidate).where(EventCandidate.bulk_candidate_id == second_id))
                assert record.generated_json == generated
                assert event.title_zh == generated["title_zh"]
        finally:
            async with SessionLocal() as session:
                await session.execute(delete(EventCandidate))
                await session.execute(delete(ArticleContent))
                await session.execute(delete(BulkCandidateCountry))
                await session.execute(delete(BulkCandidate))
                await session.execute(delete(BulkFile))
                await session.commit()

    await run_test()


@pytest.mark.asyncio
async def test_request_generation_uses_structured_schema():
    import json
    import httpx
    from app.article_enrichment import request_generation

    captured = {}

    def handler(request):
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"response": "[]"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        result = await request_generation(client, "test-model", "prompt", 100, schema={"type": "array"})
    assert result == "[]"
    assert captured["format"] == {"type": "array"}
    assert captured["options"]["temperature"] == 0.1


@pytest.mark.asyncio
async def test_generate_chinese_requires_structured_fields(monkeypatch):
    from app.article_enrichment import generate_chinese

    captured = {}
    response = '{"title_zh":"学生行动","summary_zh":"学生提出诉求。","location_zh":"法国巴黎","analysis":"青年行动"}'

    async def fake_request(client, model, prompt, num_predict, schema=None):
        captured["schema"] = schema
        return response

    monkeypatch.setattr("app.article_enrichment.request_generation", fake_request)
    result = await generate_chinese(None, "test-model", "Student protest", "Students marched in Paris.")
    assert result["location_zh"] == "法国巴黎"
    assert captured["schema"]["type"] == "object"
    assert set(captured["schema"]["required"]) == {"title_zh", "summary_zh", "location_zh", "analysis"}


@pytest.mark.asyncio
async def test_fetch_url_retries_transient_server_errors(monkeypatch):
    import httpx
    from app.article_enrichment import fetch_url

    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(500) if calls == 1 else httpx.Response(200, content=b"article")

    async def no_sleep(delay):
        pass

    monkeypatch.setattr("app.article_enrichment.asyncio.sleep", no_sleep)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_url(client, "https://example.org/report")
    assert result["raw"] == b"article"
    assert calls == 2


@pytest.mark.asyncio
async def test_fetch_url_does_not_retry_permanent_not_found():
    import httpx
    from app.article_enrichment import fetch_url

    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await fetch_url(client, "https://example.org/missing")
    assert calls == 1

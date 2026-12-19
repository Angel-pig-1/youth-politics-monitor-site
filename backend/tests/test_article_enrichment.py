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


def test_youth_classification_requires_youth_and_action_evidence():
    from app.article_enrichment import validate_youth_classification

    generated = {"title_zh": "政府宣布停火", "summary_zh": "政府宣布停火。", "analysis": "青年行动"}
    result = validate_youth_classification(generated, "Government announces ceasefire", "The government announced a ceasefire after international talks.")
    assert result["analysis"].startswith("非青年政治行动")


def test_youth_classification_preserves_supported_student_action():
    from app.article_enrichment import validate_youth_classification

    generated = {"title_zh": "学生举行集会", "summary_zh": "学生举行集会。", "analysis": "青年行动"}
    result = validate_youth_classification(generated, "Students hold rally", "Students organized a rally on campus.")
    assert result["analysis"] == "青年行动"


def test_youth_issue_is_not_mislabelled_as_non_youth():
    from app.article_enrichment import validate_youth_classification

    generated = {"title_zh": "学生领奖", "summary_zh": "学生获得工程奖。", "analysis": "青年行动"}
    result = validate_youth_classification(generated, "Student receives award", "A student received an engineering award.")
    assert result["analysis"].startswith("青年议题")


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
        generated = {"title_zh": "学生向校方提出行动诉求", "summary_zh": "学生在校园会议提出诉求。", "analysis": "青年行动。学生在校园会议向校方提出具体诉求。"}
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
            assert result["status"] == "ready", result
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
async def test_stored_error_article_generates_without_refetch(monkeypatch):
    import uuid
    from datetime import datetime, timezone

    from sqlalchemy import delete

    from app.article_enrichment import enrich_stored
    from app.database import SessionLocal
    from app.models import ArticleContent, BulkCandidate, BulkFile

    candidate_id = str(uuid.uuid4())
    async with SessionLocal() as session:
        file = BulkFile(batch_time=datetime.now(timezone.utc), url=f"https://example.org/{candidate_id}.zip")
        candidate = BulkCandidate(id=candidate_id, gkg_record_id=candidate_id, seen_at=datetime.now(timezone.utc), url="https://example.org/stored", bulk_file=file)
        session.add(candidate)
        await session.flush()
        session.add(ArticleContent(candidate_id=candidate_id, url=candidate.url, content_status="error", title_original="Students hold rally", content_text="Students organized a rally on campus and presented demands to university administrators."))
        await session.commit()
    generated = {"title_zh": "学生举行集会", "summary_zh": "学生在校园集会并提出诉求。", "analysis": "青年行动"}
    saved = []

    async def fake_generate(client, model, title, text):
        assert "Students organized a rally" in text
        return generated

    async def fake_save(received_id, result):
        saved.append((received_id, result))

    monkeypatch.setattr("app.article_enrichment.generate_chinese", fake_generate)
    monkeypatch.setattr("app.article_enrichment.save_generated", fake_save)
    try:
        result = await enrich_stored(candidate_id, None, "test")
        assert result["status"] == "ready"
        assert result["stored"] is True
        assert saved == [(candidate_id, generated)]
    finally:
        async with SessionLocal() as session:
            await session.execute(delete(ArticleContent).where(ArticleContent.candidate_id == candidate_id))
            await session.execute(delete(BulkCandidate).where(BulkCandidate.id == candidate_id))
            await session.execute(delete(BulkFile).where(BulkFile.url == f"https://example.org/{candidate_id}.zip"))
            await session.commit()


@pytest.mark.asyncio
async def test_stored_duplicate_reuses_chinese_without_model(monkeypatch):
    import uuid
    from datetime import datetime, timezone

    from sqlalchemy import delete, select

    from app.article_enrichment import enrich_stored
    from app.database import SessionLocal
    from app.models import ArticleContent, BulkCandidate, BulkFile

    first_id = str(uuid.uuid4())
    second_id = str(uuid.uuid4())
    file_url = f"https://example.org/{first_id}.zip"
    generated = {"title_zh": "学生举行集会", "summary_zh": "学生在校园集会并提出诉求。", "analysis": "青年行动。学生在校园集会并向校方提出诉求。"}
    async with SessionLocal() as session:
        file = BulkFile(batch_time=datetime.now(timezone.utc), url=file_url)
        first = BulkCandidate(id=first_id, gkg_record_id=first_id, seen_at=datetime.now(timezone.utc), url="https://example.org/first", bulk_file=file)
        second = BulkCandidate(id=second_id, gkg_record_id=second_id, seen_at=datetime.now(timezone.utc), url="https://example.org/second", bulk_file=file)
        session.add_all([first, second])
        await session.flush()
        session.add_all([
            ArticleContent(candidate_id=first_id, url=first.url, content_status="ready", title_original="Shared student rally", content_text="Students organized a rally on campus and presented demands to university administrators.", generated_json=generated),
            ArticleContent(candidate_id=second_id, url=second.url, content_status="fetched", title_original="Shared student rally", content_text="Students organized a rally on campus and presented demands to university administrators."),
        ])
        await session.commit()

    async def unexpected_generation(*args):
        raise AssertionError("同文资料不应重复调用模型")

    monkeypatch.setattr("app.article_enrichment.generate_chinese", unexpected_generation)
    try:
        result = await enrich_stored(second_id, None, "test")
        assert result["status"] == "ready"
        assert result["reused"] is True
        async with SessionLocal() as session:
            record = await session.scalar(select(ArticleContent).where(ArticleContent.candidate_id == second_id))
            assert record.generated_json == generated
    finally:
        async with SessionLocal() as session:
            await session.execute(delete(ArticleContent).where(ArticleContent.candidate_id.in_([first_id, second_id])))
            await session.execute(delete(BulkCandidate).where(BulkCandidate.id.in_([first_id, second_id])))
            await session.execute(delete(BulkFile).where(BulkFile.url == file_url))
            await session.commit()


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
    response = '{"title_zh":"学生行动","summary_zh":"学生提出诉求。","location_zh":"法国巴黎","analysis":"青年行动。学生在巴黎游行并要求校方回应诉求。"}'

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


def test_analysis_detail_rejects_category_only():
    from app.article_enrichment import validate_analysis_detail

    with pytest.raises(ValueError, match="研判过于笼统"):
        validate_analysis_detail({"analysis": "青年行动"})
    generated = {"analysis": "青年行动。学生在巴黎集会并要求校方回应诉求。"}
    assert validate_analysis_detail(generated) == generated


@pytest.mark.asyncio
async def test_generate_chinese_rejects_category_only_analysis(monkeypatch):
    from app.article_enrichment import generate_chinese

    async def fake_request(client, model, prompt, num_predict, schema=None):
        return '{"title_zh":"学生行动","summary_zh":"学生提出诉求。","location_zh":"法国巴黎","analysis":"青年行动"}'

    monkeypatch.setattr("app.article_enrichment.request_generation", fake_request)
    with pytest.raises(ValueError, match="研判过于笼统"):
        await generate_chinese(None, "test-model", "Student protest", "Students marched in Paris.")


@pytest.mark.asyncio
async def test_ready_short_analysis_can_be_regenerated(monkeypatch):
    import uuid
    from datetime import datetime, timezone

    from sqlalchemy import delete

    from app.article_enrichment import enrich_stored
    from app.database import SessionLocal
    from app.models import ArticleContent, BulkCandidate, BulkFile

    candidate_id = str(uuid.uuid4())
    file_url = f"https://example.org/{candidate_id}.zip"
    short = {"title_zh": "学生集会", "summary_zh": "学生在校园集会。", "analysis": "青年行动"}
    improved = {"title_zh": "学生集会", "summary_zh": "学生在校园集会。", "analysis": "青年行动。学生在校园集会并要求增加教育经费。"}
    async with SessionLocal() as session:
        file = BulkFile(batch_time=datetime.now(timezone.utc), url=file_url)
        candidate = BulkCandidate(id=candidate_id, gkg_record_id=candidate_id, seen_at=datetime.now(timezone.utc), url="https://example.org/stored-ready", bulk_file=file)
        session.add(candidate)
        await session.flush()
        session.add(ArticleContent(candidate_id=candidate_id, url=candidate.url, content_status="ready", title_original="Students hold rally", content_text="Students organized a rally on campus and presented demands to university administrators.", generated_json=short))
        await session.commit()

    async def fake_generate(client, model, title, text):
        return improved

    async def fake_save(received_id, result):
        assert received_id == candidate_id
        assert result == improved

    monkeypatch.setattr("app.article_enrichment.generate_chinese", fake_generate)
    monkeypatch.setattr("app.article_enrichment.save_generated", fake_save)
    try:
        assert (await enrich_stored(candidate_id, None, "test"))["status"] == "not_stored"
        assert (await enrich_stored(candidate_id, None, "test", regenerate=True))["status"] == "ready"
    finally:
        async with SessionLocal() as session:
            await session.execute(delete(ArticleContent).where(ArticleContent.candidate_id == candidate_id))
            await session.execute(delete(BulkCandidate).where(BulkCandidate.id == candidate_id))
            await session.execute(delete(BulkFile).where(BulkFile.url == file_url))
            await session.commit()


@pytest.mark.asyncio
async def test_generate_chinese_retries_with_analysis_feedback(monkeypatch):
    from app.article_enrichment import generate_chinese

    responses = iter([
        '{"title_zh":"学生行动","summary_zh":"学生提出诉求。","location_zh":"法国巴黎","analysis":"青年行动"}',
        '{"title_zh":"学生行动","summary_zh":"学生提出诉求。","location_zh":"法国巴黎","analysis":"青年行动。巴黎学生举行集会并要求校方增加教育经费。"}',
    ])
    prompts = []

    async def fake_request(client, model, prompt, num_predict, schema=None):
        prompts.append(prompt)
        return next(responses)

    monkeypatch.setattr("app.article_enrichment.request_generation", fake_request)
    result = await generate_chinese(None, "test-model", "Student protest", "Students marched in Paris.")
    assert result["analysis"].startswith("青年行动。巴黎学生")
    assert len(prompts) == 2
    assert "上一次研判过于笼统" in prompts[1]


@pytest.mark.asyncio
async def test_short_batch_generates_and_saves_each_record(monkeypatch):
    from app.article_enrichment import generate_short_batch

    articles = [
        {"id": "a", "title": "Students rally in Paris", "text": "Students rallied in Paris for education funding."},
        {"id": "b", "title": "Students rally in Berlin", "text": "Students rallied in Berlin for education funding."},
    ]
    generated = {
        "a": {"title_zh": "巴黎学生集会", "summary_zh": "巴黎学生要求增加教育经费。", "analysis": "青年行动。巴黎学生集会并要求增加教育经费。"},
        "b": {"title_zh": "柏林学生集会", "summary_zh": "柏林学生要求增加教育经费。", "analysis": "青年行动。柏林学生集会并要求增加教育经费。"},
    }
    saved = []

    async def fake_batch(client, model, items):
        assert items == articles
        return generated

    async def fake_save(candidate_id, content):
        saved.append((candidate_id, content))

    monkeypatch.setattr("app.article_enrichment.generate_chinese_batch", fake_batch)
    monkeypatch.setattr("app.article_enrichment.save_generated", fake_save)
    results = await generate_short_batch(articles, None, "test")
    assert [item["status"] for item in results] == ["ready", "ready"]
    assert saved == [("a", generated["a"]), ("b", generated["b"])]


@pytest.mark.asyncio
async def test_short_batch_falls_back_to_individual_generation(monkeypatch):
    from app.article_enrichment import generate_short_batch

    articles = [{"id": "a", "title": "Students rally in Paris", "text": "Students rallied in Paris for education funding."}]

    async def fake_batch(client, model, items):
        raise ValueError("batch failed")

    async def fake_single(client, model, title, text):
        return {"title_zh": "巴黎学生集会", "summary_zh": "巴黎学生要求增加教育经费。", "analysis": "青年行动。巴黎学生集会并要求增加教育经费。"}

    async def fake_save(candidate_id, content):
        assert candidate_id == "a"

    monkeypatch.setattr("app.article_enrichment.generate_chinese_batch", fake_batch)
    monkeypatch.setattr("app.article_enrichment.generate_chinese", fake_single)
    monkeypatch.setattr("app.article_enrichment.save_generated", fake_save)
    results = await generate_short_batch(articles, None, "test")
    assert results[0]["status"] == "ready"


@pytest.mark.asyncio
async def test_generate_chinese_retries_incomplete_json(monkeypatch):
    from app.article_enrichment import generate_chinese

    responses = iter([
        '{"title_zh":"学生行动","summary_zh":"学生提出诉求。","location_zh":"法国巴黎","analysis":"青年行动。巴黎学生',
        '{"title_zh":"学生行动","summary_zh":"学生提出诉求。","location_zh":"法国巴黎","analysis":"青年行动。巴黎学生集会并要求校方回应诉求。"}',
    ])
    prompts = []

    async def fake_request(client, model, prompt, num_predict, schema=None):
        prompts.append(prompt)
        return next(responses)

    monkeypatch.setattr("app.article_enrichment.request_generation", fake_request)
    result = await generate_chinese(None, "test-model", "Student protest", "Students marched in Paris.")
    assert result["analysis"].startswith("青年行动。巴黎学生")
    assert len(prompts) == 2
    assert "上一次JSON不完整" in prompts[1]

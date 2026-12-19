import argparse
import asyncio
import gzip
import hashlib
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import httpx
from sqlalchemy import func, select

from .config import BASE_DIR, settings
from .database import SessionLocal, commit_with_retry, database_write_lock
from .models import ArticleContent, BulkCandidate, EventCandidate, utc_now


MANUAL_REVIEW = "人工复核"


class ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = []
        self.meta = {}
        self.paragraphs = []
        self.current = None
        self.in_title = False
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in {"script", "style", "noscript", "svg", "nav", "footer", "form", "button"}:
            self.skip_depth += 1
        if tag == "title":
            self.in_title = True
        if tag == "p" and not self.skip_depth:
            self.current = []
        if tag == "meta":
            key = values.get("property") or values.get("name")
            if key and values.get("content"):
                self.meta[key.lower()] = values["content"].strip()

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg", "nav", "footer", "form", "button"} and self.skip_depth:
            self.skip_depth -= 1
        if tag == "title":
            self.in_title = False
        if tag == "p" and self.current is not None:
            text = " ".join("".join(self.current).split())
            if len(text) >= 40:
                self.paragraphs.append(text)
            self.current = None

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.current is not None and not self.skip_depth:
            self.current.append(data)


def extract_article(content: str) -> dict:
    parser = ArticleParser()
    parser.feed(content)
    title = parser.meta.get("og:title") or " ".join("".join(parser.title).split())
    paragraphs = list(dict.fromkeys(parser.paragraphs))
    description = parser.meta.get("description") or parser.meta.get("og:description") or ""
    text = "\n".join(paragraphs)
    if len(text) < 200 and description:
        text = description + "\n" + text
    return {"title": title, "text": text[:20000], "description": description}


async def fetch_url(client: httpx.AsyncClient, url: str) -> dict:
    for attempt in range(2):
        try:
            async with asyncio.timeout(30):
                async with client.stream("GET", url) as response:
                    response.raise_for_status()
                    chunks = bytearray()
                    async for chunk in response.aiter_bytes(1024 * 256):
                        chunks.extend(chunk)
                        if len(chunks) > 3_000_000:
                            break
                    return {
                        "raw": bytes(chunks),
                        "encoding": response.encoding or "utf-8",
                        "status": response.status_code,
                        "final_url": str(response.url),
                    }
        except (httpx.TransportError, httpx.HTTPStatusError, TimeoutError) as error:
            retryable = not isinstance(error, httpx.HTTPStatusError) or error.response.status_code == 429 or error.response.status_code >= 500
            if not retryable or attempt == 1:
                raise
            await asyncio.sleep(2 ** attempt)
    raise RuntimeError("原文请求未完成")


def validate_generated(result: dict) -> dict:
    for key in ("title_zh", "summary_zh", "analysis"):
        if not isinstance(result.get(key), str) or not result[key].strip():
            raise ValueError(f"模型缺少{key}")
    validated = {key: result[key].strip() for key in ("title_zh", "summary_zh", "analysis")}
    if "location_zh" in result:
        if not isinstance(result["location_zh"], str) or not result["location_zh"].strip():
            raise ValueError("模型缺少location_zh")
        validated["location_zh"] = result["location_zh"].strip()
    return validated


def parse_generated_json(value: str) -> dict:
    text = value.strip().removeprefix("```json").removesuffix("```").strip()
    start = text.find("{")
    if start < 0:
        raise ValueError("模型未返回JSON")
    result, _ = json.JSONDecoder().raw_decode(text[start:])
    return validate_generated(result)


class IncompleteBatchError(ValueError):
    def __init__(self, missing: set[str], generated: dict[str, dict]):
        super().__init__(f"模型缺少{len(missing)}条资料")
        self.missing = missing
        self.generated = generated


def parse_generated_batch(value: str, expected_ids: set[str]) -> dict[str, dict]:
    text = value.strip().removeprefix("```json").removesuffix("```").strip()
    start = text.find("[")
    if start < 0:
        raise ValueError("模型未返回JSON数组")
    results, _ = json.JSONDecoder().raw_decode(text[start:])
    if not isinstance(results, list):
        raise ValueError("模型未返回资料数组")
    generated = {}
    for item in results:
        if isinstance(item, dict) and item.get("id") in expected_ids:
            generated[item["id"]] = validate_generated(item)
    missing = expected_ids - generated.keys()
    if missing:
        raise IncompleteBatchError(missing, generated)
    return generated


async def request_generation(ollama: httpx.AsyncClient, model: str, prompt: str, num_predict: int, schema: dict | None = None) -> str:
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.1, "num_predict": num_predict, "num_ctx": 16384},
    }
    if schema is not None:
        payload["format"] = schema
    response = await ollama.post("/api/generate", json=payload)
    if response.is_error:
        raise ValueError(f"模型请求失败 {response.status_code}: {response.text[:500]}")
    return response.json()["response"]


YOUTH_EVIDENCE = re.compile(
    r"\b(youth|young people|students?|teenagers?|schoolchildren|pupils?|étudiants?|étudiantes?|"
    r"estudiantes?|studenten|studierende|studenti|studentessa|studentes[sa]?|ungdom|unge|"
    r"giovani|jóvenes|tineri|nuoret|opiskelij\w*|öğrenci\w*|学生|青年)\b",
    re.IGNORECASE,
)
ACTION_EVIDENCE = re.compile(
    r"\b(protests?|protesting|strikes?|rall(?:y|ies)|demonstrations?|walkouts?|occup(?:y|ied|ation)|"
    r"encampments?|activism|marches?|bloc(?:k|ked|kade)|sit-?ins?|grèves?|manifestations?|"
    r"huelgas?|manifestaciones|proteste|scioper\w*|protest\w*|manifestaç\w*|抗议|罢课|集会|占领)\b",
    re.IGNORECASE,
)


def validate_youth_classification(generated: dict, title: str, text: str) -> dict:
    evidence = f"{title}\n{text}"
    if generated["analysis"].lstrip().startswith(("青年行动", "属于青年行动")):
        has_youth = bool(YOUTH_EVIDENCE.search(evidence))
        has_action = bool(ACTION_EVIDENCE.search(evidence))
        if has_youth and not has_action:
            generated["analysis"] = "青年议题。原文涉及青年或学生，但未提供其发起抗议、集会、占领等行动的充分证据。"
        elif not has_youth:
            generated["analysis"] = "非青年政治行动或背景资料。原文未提供青年参与行动的充分证据，概要仅保留报道事实。"
    return generated


def validate_analysis_detail(generated: dict) -> dict:
    if len(generated["analysis"]) < 18:
        raise ValueError("中文研判过于笼统，需要说明具体行动或议题")
    if re.search(r"(?:报道)?日期：|时间戳：", generated["analysis"]):
        raise ValueError("中文研判不得添加报道日期或时间戳")
    return generated


async def generate_chinese(client: httpx.AsyncClient, model: str, title: str, text: str) -> dict:
    prompt = f"""你是政治监测资料编辑。根据原始报道生成准确、具体、可读的中文内容。只输出JSON，不要添加原文没有的事实。
字段要求：
- title_zh：准确中文标题，不超过35字。
- 对新闻汇编，标题与概要优先概括其中实际发生的青年行动，不采用与青年无关的栏目标题。
- summary_zh：60—100字，只写实际人物、青年组织、行动、地点和诉求，删除空泛评述，不超过120字。若为讣告、历史回顾、商业报道或无关内容，必须明确说明。
- 人名使用通行中文译名，机构使用中文全称或通行简称。职务须有原文依据，严格区分国家元首、政府首脑和政党负责人。pro-Palestinian等立场表述不得误作国籍或族裔身份。
- location_zh：依据正文填写实际行动或报道地点，使用中文国家及城市名；无法确定时填写“地点不明”，不得使用检索关联国替代。
- analysis：30—60字，直接标明属于青年行动、青年议题、背景资料或非青年政治行动；学生或青年组织实际参与抗议、集会、占领等活动时，必须归为青年行动。证据不足时不得推测关联，不能把历史回顾当作报道日期的新事件。研判中不添加报道日期或时间戳。
原始标题：{title}
原始正文：{text[:12000]}
"""
    schema = {
        "type": "object",
        "properties": {key: {"type": "string"} for key in ("title_zh", "summary_zh", "location_zh", "analysis")},
        "required": ["title_zh", "summary_zh", "location_zh", "analysis"],
        "additionalProperties": False,
    }
    try:
        generated = parse_generated_json(await request_generation(client, model, prompt, 600, schema=schema))
    except json.JSONDecodeError:
        generated = parse_generated_json(await request_generation(client, model, prompt + "\n上一次JSON不完整。请重新输出完整合法JSON，所有字符串和括号必须闭合，不要输出JSON以外内容。\n", 600, schema=schema))
    try:
        return validate_analysis_detail(validate_youth_classification(generated, title, text))
    except ValueError as error:
        if not any(message in str(error) for message in ("研判过于笼统", "不得添加报道日期")):
            raise
    corrective_prompt = prompt + """
上一次研判不合格。请重新生成完整JSON，analysis必须写30—60字，说明具体人物或组织、实际行动或议题、地点、诉求；若证据不足，写明为何只能归为青年议题、背景资料或非青年政治行动。禁止只写“青年行动”“青年议题”“背景资料”，禁止添加报道日期或时间戳。
"""
    generated = parse_generated_json(await request_generation(client, model, corrective_prompt, 600, schema=schema))
    return validate_analysis_detail(validate_youth_classification(generated, title, text))


async def generate_chinese_batch(client: httpx.AsyncClient, model: str, articles: list[dict]) -> dict[str, dict]:
    prompt = """你是政治监测资料编辑。逐篇根据原始报道生成准确、具体、可读的中文内容，不得在不同资料间混用事实。
只输出JSON数组，每篇一项，包含id、title_zh、summary_zh、location_zh、analysis五个字段，不要输出其他文字。
- title_zh：准确中文标题，不超过35字。
- 对新闻汇编，标题与概要优先概括其中实际发生的青年行动，不采用与青年无关的栏目标题。
- summary_zh：60—100字，只写该篇实际人物、青年组织、行动、地点和诉求，删除空泛评述，不超过120字；不同资料须分别概括。若为讣告、历史回顾、商业报道或无关内容，明确说明。
- 人名使用通行中文译名，机构使用中文全称或通行简称。职务须有原文依据，严格区分国家元首、政府首脑和政党负责人。pro-Palestinian等立场表述不得误作国籍或族裔身份。
- location_zh：依据正文填写实际行动或报道地点，使用中文国家及城市名；无法确定时填写“地点不明”，不得使用检索关联国替代。
- analysis：30—60字，直接标明属于青年行动、青年议题、背景资料或非青年政治行动；学生或青年组织实际参与抗议、集会、占领等活动时，必须归为青年行动。证据不足时不得推测关联，不能把历史回顾当作报道日期的新事件。研判中不添加报道日期或时间戳。
资料如下：
"""
    for article in articles:
        prompt += f"\nID：{article['id']}\n原始标题：{article['title']}\n原始正文：{article['text'][:3200]}\n"
    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {key: {"type": "string"} for key in ("id", "title_zh", "summary_zh", "location_zh", "analysis")},
            "required": ["id", "title_zh", "summary_zh", "location_zh", "analysis"],
            "additionalProperties": False,
        },
    }
    value = await request_generation(client, model, prompt, max(1200, len(articles) * 400), schema=schema)
    generated = parse_generated_batch(value, {article["id"] for article in articles})
    return {
        article["id"]: validate_analysis_detail(validate_youth_classification(generated[article["id"]], article["title"], article["text"]))
        for article in articles
    }


async def apply_generated(session, candidate: BulkCandidate, record: ArticleContent, generated: dict) -> None:
    if candidate.relevance_level == MANUAL_REVIEW:
        raise ValueError("人工复核档案不覆盖")
    record.generated_json = generated
    record.content_status = "ready"
    candidate.title_zh = generated["title_zh"]
    candidate.summary_zh = generated["summary_zh"]
    candidate.analysis_text = generated["analysis"]
    candidate.analyzed_at = datetime.now(timezone.utc)
    event = await session.scalar(select(EventCandidate).where(EventCandidate.bulk_candidate_id == candidate.id))
    if event:
        event.title_zh = generated["title_zh"]
        event.summary_zh = generated["summary_zh"]
        event.analysis_text = generated["analysis"]


async def save_generated(candidate_id: str, generated: dict) -> None:
    async with database_write_lock():
        async with SessionLocal() as session:
            candidate = await session.get(BulkCandidate, candidate_id)
            record = await session.scalar(select(ArticleContent).where(ArticleContent.candidate_id == candidate_id))
            if not candidate or not record:
                raise ValueError("资料记录不存在")
            await apply_generated(session, candidate, record, generated)
            record.fetched_at = utc_now()
            await session.commit()


async def enrich_stored(candidate_id: str, ollama: httpx.AsyncClient, model: str, regenerate: bool = False) -> dict:
    async with SessionLocal() as session:
        record = await session.scalar(select(ArticleContent).where(ArticleContent.candidate_id == candidate_id))
        allowed_statuses = {"fetched", "error", "ready"} if regenerate else {"fetched", "error"}
        if not record or record.content_status not in allowed_statuses or not record.content_text:
            return {"id": candidate_id, "status": "not_stored"}
        title = record.title_original or record.url or candidate_id
        text = record.content_text
        duplicate = await session.scalar(select(ArticleContent).where(
            ArticleContent.candidate_id != candidate_id,
            ArticleContent.content_status == "ready",
            ArticleContent.title_original == record.title_original,
            ArticleContent.content_text == record.content_text,
            ArticleContent.generated_json.is_not(None),
        ).limit(1))
        duplicate_generated = dict(duplicate.generated_json) if duplicate else None
        if duplicate_generated:
            try:
                validate_analysis_detail(duplicate_generated)
            except ValueError:
                duplicate_generated = None
    try:
        if duplicate_generated:
            generated = duplicate_generated
        else:
            async with asyncio.timeout(600):
                generated = await generate_chinese(ollama, model, title, text)
        await save_generated(candidate_id, generated)
        result = {"id": candidate_id, "status": "ready", "title": generated["title_zh"], "stored": True}
        if duplicate_generated:
            result["reused"] = True
        return result
    except Exception as error:
        return {"id": candidate_id, "status": "error", "error": str(error) or type(error).__name__}


async def enrich_one(candidate_id: str, client: httpx.AsyncClient, ollama: httpx.AsyncClient, model: str, defer_generation: bool = False) -> dict:
    async with SessionLocal() as session:
        candidate = await session.get(BulkCandidate, candidate_id)
        if not candidate or not candidate.url:
            return {"id": candidate_id, "status": "no_url"}
        candidate_url = candidate.url
        record = await session.scalar(select(ArticleContent).where(ArticleContent.candidate_id == candidate.id))
        if record is None:
            record = ArticleContent(candidate_id=candidate.id, url=candidate_url)
        record.url = candidate_url
        record.content_status = "fetching"
        record.error = None
        session.add(record)
        try:
            await commit_with_retry(session)
            fetched = await fetch_url(client, candidate_url)
            record.http_status = fetched["status"]
            raw = fetched["raw"]
            text_content = raw.decode(fetched["encoding"], errors="replace")
            record.final_url = fetched["final_url"]
            digest = hashlib.sha256(raw).hexdigest()
            path = Path(settings.raw_data_dir) / "articles" / f"{candidate.id}.html.gz"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(gzip.compress(raw, mtime=0))
            record.raw_path = str(path.relative_to(BASE_DIR))
            record.sha256 = digest
            extracted = extract_article(text_content)
            record.title_original = extracted["title"] or None
            record.content_text = extracted["text"] or None
            duplicate = None
            if len(extracted["text"]) >= 200:
                with session.no_autoflush:
                    duplicate = await session.scalar(select(ArticleContent).where(
                        ArticleContent.candidate_id != candidate.id,
                        ArticleContent.content_status == "ready",
                        ArticleContent.title_original == record.title_original,
                        ArticleContent.content_text == record.content_text,
                        ArticleContent.generated_json.is_not(None),
                    ).limit(1))
                await session.commit()
            if duplicate:
                try:
                    validate_analysis_detail(duplicate.generated_json)
                except ValueError:
                    duplicate = None
            if duplicate:
                await apply_generated(session, candidate, record, duplicate.generated_json)
            elif len(extracted["text"]) < 200:
                record.content_status = "insufficient_content"
                record.error = "可提取正文不足200字"
                candidate.analysis_text = "原文已保存，但可提取正文不足，暂未生成中文简述。"
            elif defer_generation:
                record.content_status = "fetched"
            else:
                async with asyncio.timeout(600):
                    generated = await generate_chinese(ollama, model, extracted["title"] or candidate.url, extracted["text"])
                await apply_generated(session, candidate, record, generated)
            record.fetched_at = utc_now()
            await commit_with_retry(session)
            result = {"id": candidate_id, "status": record.content_status, "title": candidate.title_zh}
            if duplicate:
                result["reused"] = True
            if defer_generation and record.content_status == "fetched":
                result.update({"title": extracted["title"] or candidate.url, "text": extracted["text"]})
            return result
        except Exception as error:
            await session.rollback()
            existing = await session.scalar(select(ArticleContent).where(ArticleContent.candidate_id == candidate_id))
            if existing is None:
                existing = ArticleContent(candidate_id=candidate_id, url=candidate_url, content_status="error")
                session.add(existing)
            existing.content_status = "error"
            existing.error = str(error) or type(error).__name__
            existing.fetched_at = utc_now()
            await commit_with_retry(session)
            return {"id": candidate_id, "status": "error", "error": existing.error}


async def generate_short_batch(articles: list[dict], ollama: httpx.AsyncClient, model: str) -> list[dict]:
    if not articles:
        return []
    print(json.dumps({"ids": [article["id"] for article in articles], "status": "batch_started", "count": len(articles)}, ensure_ascii=False), flush=True)
    generated = {}
    partial = {}
    try:
        async with asyncio.timeout(840):
            generated = await generate_chinese_batch(ollama, model, articles)
    except Exception as error:
        print(json.dumps({"ids": [article["id"] for article in articles], "status": "batch_error", "error": str(error) or type(error).__name__}, ensure_ascii=False), flush=True)
        partial = error.generated if isinstance(error, IncompleteBatchError) else {}
    results = []
    for article in articles:
        try:
            if article["id"] in generated:
                content = generated[article["id"]]
            elif article["id"] in partial:
                content = validate_analysis_detail(validate_youth_classification(partial[article["id"]], article["title"], article["text"]))
            else:
                async with asyncio.timeout(600):
                    content = await generate_chinese(ollama, model, article["title"], article["text"])
            await save_generated(article["id"], content)
            result = {"id": article["id"], "status": "ready", "title": content["title_zh"]}
        except Exception as error:
            result = {"id": article["id"], "status": "error", "error": str(error) or type(error).__name__}
        print(json.dumps(result, ensure_ascii=False), flush=True)
        results.append(result)
    return results


async def main() -> None:
    parser = argparse.ArgumentParser(description="原文提取与中文简述生成")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=2, choices=range(1, 5))
    parser.add_argument("--model", default="gemma3:12b")
    parser.add_argument("--retry-failed", action="store_true")
    parser.add_argument("--stored-only", action="store_true")
    parser.add_argument("--retry-short-analysis", action="store_true")
    parser.add_argument("--batch-size", type=int, default=1, choices=range(1, 9))
    parser.add_argument("--region", choices=("all", "europe"), default="all")
    parser.add_argument("--country", help="按事件国家代码处理，例如 FR")
    args = parser.parse_args()
    if args.stored_only and args.batch_size != 1:
        parser.error("--stored-only使用逐篇生成，请保持--batch-size 1")
    if args.retry_short_analysis and (args.stored_only or args.retry_failed):
        parser.error("--retry-short-analysis不能与其他重试模式同时使用")
    async with SessionLocal() as session:
        statement = select(BulkCandidate.id).where(BulkCandidate.url.is_not(None)).order_by(BulkCandidate.seen_at.desc(), BulkCandidate.id)
        if args.region == "europe" or args.country:
            statement = statement.join(EventCandidate, EventCandidate.bulk_candidate_id == BulkCandidate.id)
            if args.region == "europe":
                statement = statement.where(EventCandidate.country_code != "US")
            if args.country:
                statement = statement.where(EventCandidate.country_code == args.country.upper())
        if args.retry_short_analysis:
            statement = statement.join(ArticleContent, ArticleContent.candidate_id == BulkCandidate.id).where(
                ArticleContent.content_status == "ready",
                ArticleContent.generated_json.is_not(None),
                ArticleContent.content_text.is_not(None),
                func.length(func.json_extract(ArticleContent.generated_json, "$.analysis")) < 18,
                (BulkCandidate.relevance_level.is_(None)) | (BulkCandidate.relevance_level != MANUAL_REVIEW),
            ).order_by(ArticleContent.fetched_at, BulkCandidate.id)
        elif args.stored_only:
            statement = statement.join(ArticleContent, ArticleContent.candidate_id == BulkCandidate.id).where(
                ArticleContent.content_status.in_(["fetched", "error"]),
                ArticleContent.generated_json.is_(None),
                ArticleContent.content_text.is_not(None),
            )
        elif args.retry_failed:
            statement = statement.outerjoin(ArticleContent, ArticleContent.candidate_id == BulkCandidate.id).where(ArticleContent.generated_json.is_(None)).order_by((ArticleContent.content_status == "fetched").desc(), BulkCandidate.seen_at.desc(), BulkCandidate.id)
        else:
            statement = statement.where(~BulkCandidate.id.in_(select(ArticleContent.candidate_id)))
        ids = (await session.scalars(statement.limit(args.limit))).all()
    semaphore = asyncio.Semaphore(args.concurrency)
    async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(60), headers={"User-Agent": "Mozilla/5.0 YouthPoliticsMonitor/1.0"}) as client:
        async with httpx.AsyncClient(base_url="http://127.0.0.1:11434", timeout=httpx.Timeout(900)) as ollama:
            async def run_one(candidate_id):
                async with semaphore:
                    if args.retry_short_analysis:
                        result = await enrich_stored(candidate_id, ollama, args.model, regenerate=True)
                    elif args.stored_only:
                        result = await enrich_stored(candidate_id, ollama, args.model)
                    else:
                        result = await enrich_one(candidate_id, client, ollama, args.model)
                    print(json.dumps(result, ensure_ascii=False), flush=True)
                    return result

            async def run_batch(candidate_ids):
                async with semaphore:
                    if args.retry_short_analysis:
                        async with SessionLocal() as session:
                            records = (await session.scalars(select(ArticleContent).where(ArticleContent.candidate_id.in_(candidate_ids)))).all()
                        articles = [{"id": record.candidate_id, "title": record.title_original or record.url, "text": record.content_text} for record in records if record.content_text]
                        return await generate_short_batch(articles, ollama, args.model)
                    fetched = await asyncio.gather(*(enrich_one(item, client, ollama, args.model, defer_generation=True) for item in candidate_ids))
                    for item in fetched:
                        print(json.dumps({key: value for key, value in item.items() if key != "text"}, ensure_ascii=False), flush=True)
                    articles = [item for item in fetched if item["status"] == "fetched"]
                    if not articles:
                        return fetched
                    try:
                        async with asyncio.timeout(840):
                            generated = await generate_chinese_batch(ollama, args.model, articles)
                        for article in articles:
                            await save_generated(article["id"], generated[article["id"]])
                            article["status"] = "ready"
                            result = {"id": article["id"], "status": "ready", "title": generated[article["id"]]["title_zh"]}
                            print(json.dumps(result, ensure_ascii=False), flush=True)
                        return fetched
                    except Exception as error:
                        print(json.dumps({"ids": [item["id"] for item in articles], "status": "batch_error", "error": str(error) or type(error).__name__}, ensure_ascii=False), flush=True)
                        partial = error.generated if isinstance(error, IncompleteBatchError) else {}
                        for article in articles:
                            try:
                                if article["id"] in partial:
                                    generated = partial[article["id"]]
                                else:
                                    async with asyncio.timeout(600):
                                        generated = await generate_chinese(ollama, args.model, article["title"], article["text"])
                                await save_generated(article["id"], generated)
                                article["status"] = "ready"
                                result = {"id": article["id"], "status": "ready", "title": generated["title_zh"]}
                            except Exception as fallback_error:
                                article["status"] = "error"
                                result = {"id": article["id"], "status": "error", "error": str(fallback_error) or type(fallback_error).__name__}
                            print(json.dumps(result, ensure_ascii=False), flush=True)
                        return fetched

            if args.batch_size == 1:
                results = await asyncio.gather(*(run_one(candidate_id) for candidate_id in ids))
            else:
                batches = [ids[offset:offset + args.batch_size] for offset in range(0, len(ids), args.batch_size)]
                nested = await asyncio.gather(*(run_batch(batch) for batch in batches))
                results = [item for batch in nested for item in batch]
    print(json.dumps({"processed": len(results), "ready": sum(item["status"] == "ready" for item in results)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())

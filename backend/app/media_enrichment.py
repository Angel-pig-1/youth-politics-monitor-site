import argparse
import asyncio
import gzip
import json
from collections import Counter
from pathlib import Path

import httpx
from sqlalchemy import case, func, select

from .article_enrichment import MANUAL_REVIEW, extract_article, fetch_url, generate_chinese
from .config import settings
from .database import SessionLocal, commit_with_retry, database_write_lock
from .models import MediaArticle, MediaArticleContext, utc_now


def apply_media_generated(article: MediaArticle, generated: dict) -> None:
    if article.relevance_level == MANUAL_REVIEW:
        raise ValueError("人工复核档案不覆盖")
    article.title_zh = generated["title_zh"]
    article.summary_zh = generated["summary_zh"]
    article.analysis_text = generated["analysis"]
    article.analyzed_at = utc_now()


async def save_media_generated(article_id: str, generated: dict) -> None:
    async with database_write_lock():
        async with SessionLocal() as session:
            article = await session.get(MediaArticle, article_id)
            if not article:
                raise ValueError("新闻记录不存在")
            apply_media_generated(article, generated)
            await session.commit()


def apply_media_unavailable(article: MediaArticle) -> None:
    if article.relevance_level == MANUAL_REVIEW:
        return
    article.relevance_level = "source_unavailable"
    if article.analysis_text is None or len(article.analysis_text) < 18:
        article.analysis_text = "原始页面可提取正文不足，暂未形成有效中文研判。"


async def mark_media_unavailable(article_id: str) -> None:
    async with SessionLocal() as session:
        article = await session.get(MediaArticle, article_id)
        if article:
            apply_media_unavailable(article)
            await commit_with_retry(session)


async def fetch_media(article_id: str, client: httpx.AsyncClient) -> dict:
    async with SessionLocal() as session:
        article = await session.get(MediaArticle, article_id)
        if not article:
            return {"id": article_id, "status": "error", "error": "新闻记录不存在"}
        if article.relevance_level == MANUAL_REVIEW:
            return {"id": article_id, "status": "reviewed", "title": article.title_zh}
        url = article.url
        title = article.title
    try:
        fetched = await fetch_url(client, url)
        raw = fetched["raw"]
        path = Path(settings.raw_data_dir) / "media" / f"{article_id}.html.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(raw, mtime=0))
        extracted = extract_article(raw.decode(fetched["encoding"], errors="replace"))
        if len(extracted["text"]) < 200:
            await mark_media_unavailable(article_id)
            return {"id": article_id, "status": "insufficient_content", "title": title}
        return {
            "id": article_id,
            "status": "fetched",
            "title": extracted["title"] or title,
            "text": extracted["text"],
        }
    except Exception as error:
        await mark_media_unavailable(article_id)
        return {"id": article_id, "status": "error", "error": str(error) or type(error).__name__}


async def main() -> None:
    parser = argparse.ArgumentParser(description="DOC新闻原文提取与真实中文简述生成")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--country", help="按新闻关联国家代码处理，例如 AD")
    parser.add_argument("--model", default="gemma3:12b")
    parser.add_argument("--batch-size", type=int, default=8, choices=range(1, 9))
    parser.add_argument("--concurrency", type=int, default=4, choices=range(1, 5))
    parser.add_argument("--model-concurrency", type=int, default=2, choices=range(1, 5))
    parser.add_argument("--retry-all", action="store_true")
    parser.add_argument("--retry-unavailable", action="store_true")
    parser.add_argument("--retry-short-analysis", action="store_true")
    parser.add_argument("--relevant-only", action="store_true")
    args = parser.parse_args()
    async with SessionLocal() as session:
        statement = select(MediaArticle.id).where(
            (MediaArticle.relevance_level.is_(None)) | (MediaArticle.relevance_level != MANUAL_REVIEW)
        ).order_by(
            case((MediaArticle.relevance_level.in_(["高", "中"]), 0), else_=1),
            MediaArticle.seen_at.desc(), MediaArticle.id,
        )
        if args.country:
            statement = statement.join(MediaArticleContext, MediaArticleContext.article_id == MediaArticle.id).where(MediaArticleContext.country_code == args.country.upper())
        if args.retry_short_analysis:
            statement = statement.where(
                MediaArticle.analysis_text.is_not(None),
                MediaArticle.analysis_text.not_like("%原文：%"),
                func.length(MediaArticle.analysis_text) < 18,
                (MediaArticle.relevance_level.is_(None)) | (MediaArticle.relevance_level != "source_unavailable"),
            )
        elif args.retry_unavailable and not args.retry_all:
            statement = statement.where(MediaArticle.summary_zh.like("%原文：%"))
        elif not args.retry_all:
            statement = statement.where(
                MediaArticle.summary_zh.like("%原文：%"),
                (MediaArticle.relevance_level.is_(None)) | (MediaArticle.relevance_level != "source_unavailable"),
            )
        if args.relevant_only:
            statement = statement.where(MediaArticle.relevance_level.in_(["高", "中"]))
        ids = list(dict.fromkeys((await session.scalars(statement.limit(args.limit))).all()))
    fetch_semaphore = asyncio.Semaphore(args.concurrency)
    generation_semaphore = asyncio.Semaphore(args.model_concurrency)
    async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(60), headers={"User-Agent": "Mozilla/5.0 YouthPoliticsMonitor/1.0"}) as client:
        async with httpx.AsyncClient(base_url="http://127.0.0.1:11434", timeout=httpx.Timeout(900)) as ollama:
            async def fetch_one(article_id):
                async with fetch_semaphore:
                    result = await fetch_media(article_id, client)
                    print(json.dumps({key: value for key, value in result.items() if key != "text"}, ensure_ascii=False), flush=True)
                    return result

            batches = [ids[offset:offset + args.batch_size] for offset in range(0, len(ids), args.batch_size)]
            results = []
            for batch in batches:
                fetched = await asyncio.gather(*(fetch_one(article_id) for article_id in batch))
                results.extend(fetched)
                articles = [item for item in fetched if item["status"] == "fetched"]
                if not articles:
                    continue
                async def generate_one(article):
                    async with generation_semaphore:
                        try:
                            async with asyncio.timeout(600):
                                generated = await generate_chinese(ollama, args.model, article["title"], article["text"])
                            await save_media_generated(article["id"], generated)
                            result = {"id": article["id"], "status": "ready", "title": generated["title_zh"]}
                        except Exception as error:
                            result = {"id": article["id"], "status": "error", "error": str(error) or type(error).__name__}
                        results.append(result)
                        print(json.dumps(result, ensure_ascii=False), flush=True)

                await asyncio.gather(*(generate_one(article) for article in articles))
    unique_results = {item["id"]: item for item in results}
    print(json.dumps({"processed": len(ids), "statuses": dict(Counter(item["status"] for item in unique_results.values()))}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
